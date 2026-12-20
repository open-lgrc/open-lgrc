"""Golden scenario evaluations.

Each eval describes a realistic situation and pins the exact expected outcome: which principles
match, which are undetermined for missing metrics, which take effect later, which conflicts fire
and how they resolve, which controls are required or waived, and whether escalation is required.
Evals run on every build, so a change to the library that alters a legal outcome cannot slip
through unnoticed.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from .constants import SCHEMA_VERSION, Layout
from .engine import ContextError, Graph, evaluate
from .io import list_content_files, safe_load_document
from .placeholders import reject_placeholders
from .security import scan_content_safety, scan_raw_file_controls


def _validate(validator: Draft202012Validator, doc: Any, label: str, errors: list[str]) -> bool:
    if doc is None:
        errors.append(f"[{label}] Empty or null YAML/JSON document")
        return False
    found = sorted(validator.iter_errors(doc), key=lambda e: [str(x) for x in e.absolute_path])
    for err in found:
        location = ".".join(str(p) for p in err.absolute_path) or "<root>"
        errors.append(f"[{label}] Schema error at {location}: {err.message}")
    return not found


def _dated(pairs: set[tuple[str, str]]) -> list[str]:
    """Sorted "id from YYYY-MM-DD" labels for (id, applies_from) pairs."""
    return [f"{record_id} from {date}" for record_id, date in sorted(pairs)]


def check_assertions(eval_id: str, assertions: dict[str, Any], result: dict[str, Any], graph: Graph, errors: list[str]) -> None:
    matched = set(result["matched_principles"])
    unknown = {u["principle_id"] for u in result["unknown_threshold_principles"]}
    unknown_nexus = {u["principle_id"] for u in result["unknown_nexus_principles"]}
    conflicts = {c["conflict_id"] for c in result["matched_conflicts"]}
    modes = set(result["matched_resolution_modes"])

    expected_p = set(assertions["expected_principles"])
    expected_u = set(assertions.get("expected_unknown_threshold_principles", []))
    expected_n = set(assertions.get("expected_unknown_nexus_principles", []))
    expected_c = set(assertions.get("expected_conflicts", []))
    expected_m = set(assertions.get("expected_resolution_modes", []))

    if assertions.get("allow_additional_matches", False):
        if not expected_p <= matched:
            errors.append(f"[{eval_id}] Missing expected_principles: {sorted(expected_p - matched)}")
        if not expected_u <= unknown:
            errors.append(f"[{eval_id}] Missing expected_unknown_threshold_principles: {sorted(expected_u - unknown)}")
        if not expected_n <= unknown_nexus:
            errors.append(f"[{eval_id}] Missing expected_unknown_nexus_principles: {sorted(expected_n - unknown_nexus)}")
        if not expected_c <= conflicts:
            errors.append(f"[{eval_id}] Missing expected_conflicts: {sorted(expected_c - conflicts)}")
        if not expected_m <= modes:
            errors.append(f"[{eval_id}] Missing expected_resolution_modes: {sorted(expected_m - modes)}")
    else:
        if matched != expected_p:
            errors.append(f"[{eval_id}] Exact principle mismatch: got={sorted(matched)} expected={sorted(expected_p)}")
        if "expected_unknown_threshold_principles" in assertions and unknown != expected_u:
            errors.append(f"[{eval_id}] Exact unknown-threshold mismatch: got={sorted(unknown)} expected={sorted(expected_u)}")
        if "expected_unknown_nexus_principles" in assertions and unknown_nexus != expected_n:
            errors.append(f"[{eval_id}] Exact unknown-nexus mismatch: got={sorted(unknown_nexus)} expected={sorted(expected_n)}")
        if conflicts != expected_c:
            errors.append(f"[{eval_id}] Exact conflict mismatch: got={sorted(conflicts)} expected={sorted(expected_c)}")
        if modes != expected_m:
            errors.append(f"[{eval_id}] Exact resolution_mode mismatch: got={sorted(modes)} expected={sorted(expected_m)}")

    for key, field, label in (
        ("expected_upcoming_principles", "principle_id", "upcoming principle"),
        ("expected_upcoming_conflicts", "conflict_id", "upcoming conflict"),
    ):
        if key not in assertions:
            continue
        got = {(item[field], item["applies_from"]) for item in result[key.removeprefix("expected_")]}
        expected = {(item[field], item["applies_from"]) for item in assertions[key]}
        if assertions.get("allow_additional_matches", False):
            if not expected <= got:
                errors.append(f"[{eval_id}] Missing {key}: {_dated(expected - got)}")
        elif got != expected:
            errors.append(f"[{eval_id}] Exact {label} mismatch: got={_dated(got)} expected={_dated(expected)}")

    must = set(assertions.get("must_include_control_ids", []))
    if not must <= set(result["required_controls"]):
        errors.append(f"[{eval_id}] Missing required control_ids: {sorted(must - set(result['required_controls']))}")

    if "expected_waived_control_ids" in assertions:
        expected_w = set(assertions["expected_waived_control_ids"])
        if set(result["waived_controls"]) != expected_w:
            errors.append(f"[{eval_id}] Waived control_ids mismatch: got={result['waived_controls']} expected={sorted(expected_w)}")

    if "must_require_escalation" in assertions and result["escalation_required"] != assertions["must_require_escalation"]:
        errors.append(f"[{eval_id}] Escalation mismatch: got={result['escalation_required']} expected={assertions['must_require_escalation']}")

    if assertions["max_source_drift_allowed"] == "clean_only":
        dirty = [sid for sid in result["sources_used"] if sid in graph.sources and graph.sources[sid]["_compiled"]["drift_status"] != "clean"]
        if dirty:
            errors.append(f"[{eval_id}] Source drift violation (clean_only): {dirty}")


def run_evals(
    root: Path,
    validator: Draft202012Validator,
    graph: Graph,
    overlays: dict[str, dict[str, Any]],
    reference_date: dt.date,
    errors: list[str],
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for path in list_content_files(root / Layout.EVALS, errors, Layout.EVALS):
        label = f"evals/{path.name}"
        scan_raw_file_controls(path, label, errors)
        doc = safe_load_document(path, label, errors)
        if not _validate(validator, doc, label, errors):
            continue
        reject_placeholders(doc, label, errors)
        scan_content_safety(doc, label, errors)
        doc.setdefault("schema_version", SCHEMA_VERSION)
        eval_id = doc["id"]
        if path.stem != eval_id:
            errors.append(f"[{label}] File name must match the eval id ({eval_id}.yaml)")

        overlay = None
        if doc.get("overlay_ref"):
            overlay = overlays.get(doc["overlay_ref"])
            if overlay is None:
                errors.append(f"[{eval_id}] overlay_ref references unknown overlay file: {doc['overlay_ref']}")
                continue

        try:
            result = evaluate(
                graph,
                doc["system_context"],
                overlay=overlay,
                system_id=doc.get("system_id"),
                default_as_of=reference_date,
            )
        except ContextError as exc:
            for problem in exc.problems:
                errors.append(f"[{eval_id}] {problem}")
            continue

        check_assertions(eval_id, doc["assertions"], result, graph, errors)
        results.append(
            {
                "id": eval_id,
                "matched_principles": result["matched_principles"],
                "unknown_threshold_principles": {u["principle_id"]: u["missing_metrics"] for u in result["unknown_threshold_principles"]},
                "unknown_nexus_principles": {u["principle_id"]: u["missing_nexus"] for u in result["unknown_nexus_principles"]},
                "matched_conflicts": [c["conflict_id"] for c in result["matched_conflicts"]],
                "matched_resolution_modes": result["matched_resolution_modes"],
                "waived_controls": result["waived_controls"],
                "escalation_required": result["escalation_required"],
            }
        )
    return results
