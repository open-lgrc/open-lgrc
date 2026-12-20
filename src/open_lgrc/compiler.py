"""Fail-closed validator and compiler.

``compile_workspace`` reads a workspace (schemas, taxonomies, library, overlays, evals, hooks),
validates everything, and returns the compiled knowledge graph plus a list of errors. Any error
means the graph must not be published. Nothing is skipped silently: unreadable files, unknown
vocabulary, dangling references and unsupported file types are all reported.
"""

from __future__ import annotations

import datetime as dt
import hashlib
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from .constants import (
    ACTIVE_SOURCE_STATUSES,
    COUNTRY_CODE_RE,
    CURRENT_STATUS_SOURCE_TYPES,
    ENGINE_EXTENSIONS,
    JURISDICTION_GROUNDING_AUTHORITY,
    SCHEMA_VERSION,
    VOLATILITY_DAYS,
    Layout,
)
from .engine import THRESHOLD_OPS, Graph, conflict_safeguard_ids, is_finite_number, principle_controls
from .evals import run_evals
from .identity import canonicalize_conflict, canonicalize_principle, compute_uuidv5
from .io import list_content_files, load_json, safe_load_document
from .jurisdictions import EMPTY_HIERARCHY, expand_jurisdictions, jurisdiction_covered_by_source, normalize_alias
from .placeholders import reject_placeholders
from .security import check_no_symlinks, load_opa_capabilities, scan_content_safety, scan_opa_rule, scan_raw_file_controls, scan_semgrep_rule

SCHEMA_FILES = (
    "taxonomy.schema.json",
    "source.schema.json",
    "principle.schema.json",
    "conflict.schema.json",
    "overlay.schema.json",
    "eval.schema.json",
    "mcp-query.schema.json",
    "decision-record.schema.json",
)


def make_validator(schemas_dir: Path, schema_name: str) -> Draft202012Validator:
    schema = load_json(schemas_dir / schema_name)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=FormatChecker())


def validate_schema(validator: Draft202012Validator, doc: Any, label: str, errors: list[str]) -> bool:
    if doc is None:
        errors.append(f"[{label}] Empty or null YAML/JSON document")
        return False
    found = sorted(validator.iter_errors(doc), key=lambda e: [str(x) for x in e.absolute_path])
    for err in found:
        location = ".".join(str(p) for p in err.absolute_path) or "<root>"
        errors.append(f"[{label}] Schema error at {location}: {err.message}")
    return not found


def parse_iso_date(value: Any, ctx: str, errors: list[str]) -> dt.date | None:
    if not isinstance(value, str):
        errors.append(f"[{ctx}] Expected ISO date string 'YYYY-MM-DD', got: {value!r}")
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        errors.append(f"[{ctx}] Invalid ISO calendar date: {value!r}")
        return None


def check_scope_codes(codes: list[str], hierarchy: dict[str, Any], label: str, errors: list[str], *, countries_only: bool = False) -> None:
    """Reject codes that are malformed, unknown blocs, or aliases (records must use the ISO 3166-1 code).

    An alias is refused on its own (UK) and as the country part of a subdivision (UK-SCT; use GB-SCT).
    """
    aliases = hierarchy.get("aliases", {}) or {}
    blocs = hierarchy.get("blocs", {}) or {}
    wildcard = hierarchy.get("wildcard", "GLOBAL")
    for code in codes:
        if not isinstance(code, str):
            errors.append(f"[{label}] Jurisdiction code {code!r} must be a string")
        elif normalize_alias(code, aliases) != code:
            standard = "ISO 3166-1" if code in aliases else "ISO 3166-2"
            errors.append(f"[{label}] Jurisdiction code {code!r} is an alias; use the {standard} code {normalize_alias(code, aliases)!r}")
        elif COUNTRY_CODE_RE.fullmatch(code):
            continue
        elif countries_only:
            errors.append(f"[{label}] {code!r} is not an ISO 3166 country or subdivision code")
        elif code != wildcard and code not in blocs:
            errors.append(f"[{label}] {code!r} is neither an ISO 3166 code, a bloc defined in taxonomy/jurisdictions.yaml, nor {wildcard}")


def check_thresholds(thresholds: list[dict[str, Any]], where: str, pid: str, valid_metrics: dict[str, dict[str, Any]], errors: list[str]) -> None:
    """Every threshold names a metric of taxonomy/metrics.yaml, a known operator, and a finite value at or above the metric's minimum.

    Used for the top-level thresholds and for the thresholds of each alternative group alike.
    """
    for index, threshold in enumerate(thresholds):
        metric, op, value = threshold["metric"], threshold["op"], threshold["value"]
        label = f"[{pid}] {where}[{index}]"
        if op not in THRESHOLD_OPS:
            errors.append(f"{label}: unknown threshold operator {op!r}; expected one of {sorted(THRESHOLD_OPS)}")
        finite = is_finite_number(value)
        if not finite:
            errors.append(f"{label}: threshold value {value!r} for {metric!r} is not a finite number")
        if metric not in valid_metrics:
            errors.append(f"{label}: Unknown threshold metric {metric!r} (not in taxonomy/metrics.yaml)")
            continue
        minimum = valid_metrics[metric].get("minimum")
        if finite and is_finite_number(minimum) and value < minimum:
            errors.append(f"{label}: Threshold value {value} < metric minimum {minimum} for {metric!r}")


def _review_due(lifecycle: dict[str, Any], label: str, errors: list[str]) -> dt.date | None:
    """Return next_review_due, filling it in from last_verified + volatility when omitted."""
    last = parse_iso_date(lifecycle["last_verified"], f"{label}.lifecycle.last_verified", errors)
    if lifecycle.get("next_review_due"):
        return parse_iso_date(lifecycle["next_review_due"], f"{label}.lifecycle.next_review_due", errors)
    if last:
        due = last + dt.timedelta(days=VOLATILITY_DAYS[lifecycle["volatility"]])
        lifecycle["next_review_due"] = due.isoformat()
        return due
    return None


def check_dag_acyclic(principles: dict[str, dict[str, Any]], errors: list[str]) -> None:
    adjacency: dict[str, list[str]] = {pid: [] for pid in principles}
    for pid, principle in principles.items():
        rels = principle.get("relationships", {})
        for dep in rels.get("depends_on", []):
            if dep not in principles:
                errors.append(f"[{pid}] relationships.depends_on references unknown principle: {dep}")
            else:
                adjacency[pid].append(dep)
        for enabled in rels.get("enables", []):
            if enabled not in principles:
                errors.append(f"[{pid}] relationships.enables references unknown principle: {enabled}")
            else:
                adjacency[enabled].append(pid)

    color = {pid: 0 for pid in principles}

    def dfs(node: str, stack: list[str]) -> None:
        color[node] = 1
        for nxt in adjacency[node]:
            if color[nxt] == 1:
                cycle = " -> ".join(stack[stack.index(nxt) :] + [nxt])
                errors.append(f"[DAG] Cyclic principle dependency detected: {cycle}")
            elif color[nxt] == 0:
                dfs(nxt, stack + [nxt])
        color[node] = 2

    for pid in sorted(principles):
        if color[pid] == 0:
            dfs(pid, [pid])


def _load_taxonomies(
    root: Path, v_tax: Draft202012Validator, errors: list[str]
) -> tuple[dict[str, Any], set[str], dict[str, Any], dict[str, dict[str, Any]], dict[str, Any]]:
    tax_dir = root / Layout.TAXONOMY

    scan_raw_file_controls(tax_dir / "triggers.yaml", "taxonomy/triggers.yaml", errors)
    triggers_doc = safe_load_document(tax_dir / "triggers.yaml", "taxonomy/triggers.yaml", errors)
    valid_triggers: set[str] = set()
    if validate_schema(v_tax, triggers_doc, "taxonomy/triggers.yaml", errors):
        scan_content_safety(triggers_doc, "taxonomy/triggers.yaml", errors)
        for trigger in triggers_doc["triggers"]:
            if trigger["id"] in valid_triggers:
                errors.append(f"[taxonomy/triggers.yaml] Duplicate trigger id: {trigger['id']}")
            valid_triggers.add(trigger["id"])

    scan_raw_file_controls(tax_dir / "jurisdictions.yaml", "taxonomy/jurisdictions.yaml", errors)
    hierarchy = safe_load_document(tax_dir / "jurisdictions.yaml", "taxonomy/jurisdictions.yaml", errors)
    if not validate_schema(v_tax, hierarchy, "taxonomy/jurisdictions.yaml", errors):
        hierarchy = dict(EMPTY_HIERARCHY)
    else:
        scan_content_safety(hierarchy, "taxonomy/jurisdictions.yaml", errors)

    scan_raw_file_controls(tax_dir / "metrics.yaml", "taxonomy/metrics.yaml", errors)
    metrics_doc = safe_load_document(tax_dir / "metrics.yaml", "taxonomy/metrics.yaml", errors)
    valid_metrics: dict[str, dict[str, Any]] = {}
    if validate_schema(v_tax, metrics_doc, "taxonomy/metrics.yaml", errors):
        scan_content_safety(metrics_doc, "taxonomy/metrics.yaml", errors)
        for metric in metrics_doc["metrics"]:
            if metric["id"] in valid_metrics:
                errors.append(f"[taxonomy/metrics.yaml] Duplicate metric id: {metric['id']}")
            if metric.get("minimum") is not None and not is_finite_number(metric["minimum"]):
                errors.append(f"[taxonomy/metrics.yaml] Metric {metric['id']!r}: minimum {metric['minimum']!r} is not a finite number")
            valid_metrics[metric["id"]] = metric

    return (
        triggers_doc if isinstance(triggers_doc, dict) else {},
        valid_triggers,
        hierarchy,
        valid_metrics,
        (metrics_doc if isinstance(metrics_doc, dict) else {}),
    )


def _compile_sources(
    root: Path, v_src: Draft202012Validator, hierarchy: dict[str, Any], reference_date: dt.date, errors: list[str]
) -> dict[str, dict[str, Any]]:
    sources: dict[str, dict[str, Any]] = {}
    for path in list_content_files(root / Layout.SOURCES, errors, Layout.SOURCES):
        label = f"sources/{path.name}"
        scan_raw_file_controls(path, label, errors)
        doc = safe_load_document(path, label, errors)
        if not validate_schema(v_src, doc, label, errors):
            continue
        reject_placeholders(doc, label, errors)
        scan_content_safety(doc, label, errors)
        doc.setdefault("schema_version", SCHEMA_VERSION)
        sid = doc["id"]
        if sid in sources:
            errors.append(f"[{label}] Duplicate source id: {sid}")
            continue
        if path.stem != sid:
            errors.append(f"[{label}] File name must match the source id ({sid}.yaml)")
        check_scope_codes([doc["jurisdiction"]], hierarchy, label, errors)
        if doc["status"] == "current" and doc["type"] not in CURRENT_STATUS_SOURCE_TYPES:
            errors.append(
                f"[{sid}] status 'current' is only for a guidance document or a standard (type 'guidance' or 'standard'), "
                f"not type {doc['type']!r}; a text with force of law uses 'in_force' or 'amended'"
            )

        parse_iso_date(doc["effective_from"], f"{sid}.effective_from", errors)
        if doc.get("sunset_date"):
            parse_iso_date(doc["sunset_date"], f"{sid}.sunset_date", errors)
        for phased in doc.get("phased_dates", []):
            parse_iso_date(phased["date"], f"{sid}.phased_dates", errors)

        languages = doc.get("languages", [])
        if doc["authority_level"] == "binding" and languages and not any(lang.get("is_authoritative") for lang in languages):
            errors.append(f"[{sid}] Binding source declares languages[] without any is_authoritative=true entry")

        seen_anchors: set[str] = set()
        selector_hashes: dict[str, str] = {}
        for anchor in doc.get("anchors", []):
            aid = anchor["anchor_id"]
            if aid in seen_anchors:
                errors.append(f"[{sid}] Duplicate anchor_id: {aid}")
            seen_anchors.add(aid)
            if anchor.get("effective_date"):
                parse_iso_date(anchor["effective_date"], f"{sid}.anchors.{aid}.effective_date", errors)
            if anchor.get("last_amended_date"):
                parse_iso_date(anchor["last_amended_date"], f"{sid}.anchors.{aid}.last_amended_date", errors)
            selector, chash = anchor.get("selector"), anchor.get("content_hash")
            if selector and chash:
                previous = selector_hashes.get(selector)
                if previous and previous != chash:
                    errors.append(f"[{sid}] Anchors share CSS selector {selector!r} with conflicting content_hash values")
                selector_hashes[selector] = chash

        parse_iso_date(doc["verification"].get("verified_at", ""), f"{sid}.verification.verified_at", errors)
        feed = doc["watch_feed"]
        last_checked = parse_iso_date(feed.get("last_checked", ""), f"{sid}.watch_feed.last_checked", errors)
        cadence = feed.get("check_cadence_days", 90)
        doc["_compiled"] = {
            "drift_status": "clean" if feed.get("watch_status", "ok") == "ok" else feed["watch_status"],
            "ttl_status": "overdue" if (last_checked and (reference_date - last_checked).days > cadence) else "fresh",
            "has_unofficial_translation": any(not lang.get("is_authoritative", True) for lang in languages),
        }
        sources[sid] = doc

    for sid, doc in sources.items():
        successor = doc.get("superseded_by")
        if successor and successor not in sources:
            errors.append(f"[{sid}] superseded_by references unknown source: {successor}")
        for predecessor in doc.get("supersedes", []):
            if predecessor not in sources:
                errors.append(f"[{sid}] supersedes references unknown source: {predecessor}")
    return sources


def _compile_principles(
    root: Path,
    v_pri: Draft202012Validator,
    sources: dict[str, dict[str, Any]],
    valid_triggers: set[str],
    valid_metrics: dict[str, dict[str, Any]],
    hierarchy: dict[str, Any],
    allowed_opa: set[str],
    reference_date: dt.date,
    control_owners: dict[str, str],
    errors: list[str],
) -> dict[str, dict[str, Any]]:
    principles: dict[str, dict[str, Any]] = {}
    rules_dir = (root / Layout.RULES).resolve()

    for path in list_content_files(root / Layout.PRINCIPLES, errors, Layout.PRINCIPLES):
        label = f"principles/{path.name}"
        scan_raw_file_controls(path, label, errors)
        doc = safe_load_document(path, label, errors)
        if not validate_schema(v_pri, doc, label, errors):
            continue
        reject_placeholders(doc, label, errors)
        scan_content_safety(doc, label, errors)
        doc.setdefault("schema_version", SCHEMA_VERSION)
        pid = doc["id"]
        if pid in principles:
            errors.append(f"[{label}] Duplicate principle id: {pid}")
            continue
        if path.stem != pid:
            errors.append(f"[{label}] File name must match the principle id ({pid}.yaml)")

        due = _review_due(doc["lifecycle"], pid, errors)
        ttl_status = "overdue" if (due and reference_date > due) else "fresh"

        if doc.get("maturity") == "stable" and doc.get("review", {}).get("method") != "qualified_review":
            errors.append(f"[{pid}] maturity 'stable' requires review.method 'qualified_review' (a legally qualified reviewer)")

        app = doc["applicability"]
        for block in [app["conditions"]] + app.get("any_of_groups", []):
            for key in ("all_of", "any_of", "none_of"):
                for trigger in block.get(key, []):
                    if trigger not in valid_triggers:
                        errors.append(f"[{pid}] Unknown trigger in applicability: {trigger!r}")
        check_thresholds(app.get("thresholds", []), "applicability.thresholds", pid, valid_metrics, errors)
        for index, group in enumerate(app.get("any_of_groups", [])):
            check_thresholds(group.get("thresholds", []), f"applicability.any_of_groups[{index}].thresholds", pid, valid_metrics, errors)

        mandated_anchor_hashes: dict[str, str] = {}
        grounding_jurisdictions: set[str] = set()
        any_source_jurisdictions: set[str] = set()
        for entry in doc["grounded_in"]:
            sid = entry["source_id"]
            if sid not in sources:
                errors.append(f"[{pid}] grounded_in references unknown source: {sid}")
                continue
            src = sources[sid]
            any_source_jurisdictions.add(src["jurisdiction"])
            if src["authority_level"] in JURISDICTION_GROUNDING_AUTHORITY:
                grounding_jurisdictions.add(src["jurisdiction"])
            if doc.get("status", "active") == "active" and entry["relation"] == "mandates":
                if src["status"] not in ACTIVE_SOURCE_STATUSES:
                    errors.append(f"[{pid}] Active principle mandates non-active source '{sid}' (status={src['status']!r})")
            anchors = {a["anchor_id"]: a for a in src.get("anchors", [])}
            refs: list[str] = []
            for aid in entry.get("anchor_ids", []):
                if aid not in anchors:
                    errors.append(f"[{pid}] grounded_in references unknown anchor '{aid}' in source '{sid}'")
                    continue
                refs.append(anchors[aid]["ref"])
                if entry["relation"] == "mandates":
                    mandated_anchor_hashes[f"{sid}#{aid}"] = anchors[aid].get("content_hash") or ""
            if not entry.get("ref") and refs:
                entry["ref"] = ", ".join(refs)
            if doc.get("maturity") == "stable" and not src["watch_feed"].get("content_hash"):
                errors.append(f"[{pid}] Stable principle cannot depend on unhashed source '{sid}' (watch_feed.content_hash is null)")

        check_scope_codes(app["jurisdictions"], hierarchy, label, errors)
        for jurisdiction in app["jurisdictions"]:
            if jurisdiction == hierarchy.get("wildcard", "GLOBAL"):
                covered = jurisdiction_covered_by_source(jurisdiction, any_source_jurisdictions, hierarchy)
            else:
                # A voluntary standard (e.g. a GLOBAL framework) cannot by itself ground a legal
                # obligation in a specific jurisdiction: require a binding or persuasive authority.
                covered = jurisdiction_covered_by_source(jurisdiction, grounding_jurisdictions, hierarchy)
            if not covered:
                errors.append(
                    f"[{pid}] Jurisdiction '{jurisdiction}' in applicability.jurisdictions has no covering binding or "
                    f"persuasive source in grounded_in (found: {sorted(grounding_jurisdictions)})"
                )

        for tier, citations in doc["rule"].get("interpretations_grounding", {}).items():
            for citation in citations:
                c_sid, c_aid = citation.split("#", 1)
                if c_sid not in sources:
                    errors.append(f"[{pid}] interpretations_grounding.{tier} references unknown source '{c_sid}'")
                elif c_aid not in {a["anchor_id"] for a in sources[c_sid].get("anchors", [])}:
                    errors.append(f"[{pid}] interpretations_grounding.{tier} references unknown anchor '{citation}'")

        controls = principle_controls(doc)
        total_items = sum(len(doc["counsel"].get(b, [])) for b in ("technological", "organizational", "legal_contractual"))
        if len(controls) != total_items:
            errors.append(f"[{pid}] Duplicate control_id within principle counsel blocks")
        for control_id in controls:
            if control_id in control_owners:
                errors.append(f"[{pid}] control_id '{control_id}' collides with '{control_owners[control_id]}'")
            control_owners[control_id] = pid

        rule_hashes: dict[str, str] = {}
        for check in doc.get("policy_checks", []):
            engine = check["engine"]
            rule_path = root / check["rule_path"]
            if not rule_path.is_file():
                errors.append(f"[{pid}] policy_checks rule_path does not exist: {check['rule_path']}")
                continue
            if rule_path.is_symlink() or not rule_path.resolve().is_relative_to(rules_dir):
                errors.append(f"[{pid}] Security violation: rule_path escapes runtime/hooks/rules/: {check['rule_path']}")
                continue
            if not check["rule_path"].endswith(ENGINE_EXTENSIONS[engine]):
                errors.append(f"[{pid}] policy_checks engine '{engine}' incompatible with file '{check['rule_path']}'")
                continue
            rule_label = f"{pid}:{check['rule_path']}"
            if engine == "semgrep":
                scan_semgrep_rule(rule_path, rule_label, errors)
            elif engine == "opa_rego":
                scan_opa_rule(rule_path, rule_label, allowed_opa, errors)
            elif engine == "json_schema":
                try:
                    Draft202012Validator.check_schema(load_json(rule_path))
                except Exception as exc:  # noqa: BLE001 - any failure here is a validation error
                    errors.append(f"[{rule_label}] Invalid JSON Schema hook rule: {exc}")
            rule_hashes[check["rule_path"]] = hashlib.sha256(rule_path.read_bytes()).hexdigest()

        interpretations = doc["rule"].get("interpretations")
        hydrated = capped = False
        if interpretations is None and doc["consensus"] == "settled":
            summary = doc["rule"]["summary"]
            doc["rule"]["interpretations"] = {"conservative": summary, "balanced": summary, "pragmatic": summary}
            hydrated = True
        elif isinstance(interpretations, dict) and "pragmatic" not in interpretations:
            capped = True

        computed = compute_uuidv5("principle", canonicalize_principle(doc, rule_hashes, mandated_anchor_hashes))
        if doc.get("uuid") and doc["uuid"] != computed:
            errors.append(f"[{pid}] Explicit uuid {doc['uuid']} != compiled UUIDv5 {computed}")
        doc["uuid"] = computed
        doc["_compiled"] = {
            "pragmatic_capped_at_balanced": capped,
            "settled_interpretations_hydrated": hydrated,
            "ttl_status": ttl_status,
            "policy_rule_hashes": rule_hashes,
        }
        principles[pid] = doc

    check_dag_acyclic(principles, errors)
    return principles


def _compile_conflicts(
    root: Path,
    v_cnf: Draft202012Validator,
    sources: dict[str, dict[str, Any]],
    principles: dict[str, dict[str, Any]],
    valid_triggers: set[str],
    hierarchy: dict[str, Any],
    reference_date: dt.date,
    control_owners: dict[str, str],
    errors: list[str],
) -> dict[str, dict[str, Any]]:
    conflicts: dict[str, dict[str, Any]] = {}
    for path in list_content_files(root / Layout.CONFLICTS, errors, Layout.CONFLICTS):
        label = f"conflicts/{path.name}"
        scan_raw_file_controls(path, label, errors)
        doc = safe_load_document(path, label, errors)
        if not validate_schema(v_cnf, doc, label, errors):
            continue
        reject_placeholders(doc, label, errors)
        scan_content_safety(doc, label, errors)
        doc.setdefault("schema_version", SCHEMA_VERSION)
        cid = doc["id"]
        if cid in conflicts:
            errors.append(f"[{label}] Duplicate conflict id: {cid}")
            continue
        if path.stem != cid:
            errors.append(f"[{label}] File name must match the conflict id ({cid}.yaml)")

        due = _review_due(doc["lifecycle"], cid, errors)
        ttl_status = "overdue" if (due and reference_date > due) else "fresh"

        for key in ("all_of", "any_of", "none_of"):
            for trigger in (doc.get("when_triggers") or {}).get(key, []):
                if trigger not in valid_triggers:
                    errors.append(f"[{cid}] Unknown trigger in top-level when_triggers: {trigger!r}")

        for entry in doc.get("grounded_in", []):
            sid = entry["source_id"]
            if sid not in sources:
                errors.append(f"[{cid}] grounded_in references unknown source: {sid}")
                continue
            anchors = {a["anchor_id"]: a for a in sources[sid].get("anchors", [])}
            refs = []
            for aid in entry["anchor_ids"]:
                if aid not in anchors:
                    errors.append(f"[{cid}] grounded_in references unknown anchor '{aid}' in source '{sid}'")
                else:
                    refs.append(anchors[aid]["ref"])
            if not entry.get("ref") and refs:
                entry["ref"] = ", ".join(refs)

        tension = set(doc["principles_in_tension"])
        for pid in sorted(tension):
            if pid not in principles:
                errors.append(f"[{cid}] principles_in_tension references unknown principle: {pid}")

        seen_paths: set[str] = set()
        seen_priorities: set[int] = set()
        safeguard_defs: dict[str, dict[str, Any]] = {}
        for rpath in doc["resolution_paths"]:
            path_id = rpath["path_id"]
            check_scope_codes(rpath.get("applies_to_jurisdictions", []), hierarchy, f"{cid}.{path_id}", errors)
            if path_id in seen_paths:
                errors.append(f"[{cid}] Duplicate resolution_paths.path_id: {path_id}")
            seen_paths.add(path_id)
            if "priority" in rpath:
                if rpath["priority"] in seen_priorities:
                    errors.append(f"[{cid}] Duplicate resolution_paths.priority: {rpath['priority']}")
                seen_priorities.add(rpath["priority"])
            prevailing = set(rpath.get("prevailing_principles", []))
            if not prevailing.issubset(tension):
                errors.append(f"[{cid}.{path_id}] prevailing_principles {sorted(prevailing - tension)} not in principles_in_tension")
            for key in ("all_of", "any_of", "none_of"):
                for trigger in (rpath.get("when_triggers") or {}).get(key, []):
                    if trigger not in valid_triggers:
                        errors.append(f"[{cid}.{path_id}] Unknown trigger in when_triggers: {trigger!r}")
            for safeguard in rpath["required_safeguards"]:
                sgid = safeguard["safeguard_id"]
                if sgid in safeguard_defs and safeguard_defs[sgid] != safeguard:
                    errors.append(f"[{cid}.{path_id}] safeguard_id '{sgid}' is defined differently in another resolution path")
                safeguard_defs.setdefault(sgid, safeguard)
                owner = control_owners.get(sgid)
                if owner and owner != cid:
                    errors.append(f"[{cid}.{path_id}] safeguard_id '{sgid}' collides with '{owner}'")
                control_owners[sgid] = cid

        doc["uuid"] = compute_uuidv5("conflict", canonicalize_conflict(doc))
        doc["_compiled"] = {"ttl_status": ttl_status}
        conflicts[cid] = doc
    return conflicts


def _compile_overlays(
    root: Path,
    v_ovl: Draft202012Validator,
    principles: dict[str, dict[str, Any]],
    conflicts: dict[str, dict[str, Any]],
    hierarchy: dict[str, Any],
    reference_date: dt.date,
    errors: list[str],
) -> dict[str, dict[str, Any]]:
    overlays: dict[str, dict[str, Any]] = {}
    for path in list_content_files(root / Layout.OVERLAYS, errors, Layout.OVERLAYS):
        label = f"overlays/{path.name}"
        scan_raw_file_controls(path, label, errors)
        doc = safe_load_document(path, label, errors)
        if not validate_schema(v_ovl, doc, label, errors):
            continue
        reject_placeholders(doc, label, errors)
        scan_content_safety(doc, label, errors)
        doc.setdefault("schema_version", SCHEMA_VERSION)

        overlay_codes = list(doc["active_jurisdictions"])
        for codes in doc.get("jurisdiction_nexus", {}).values():
            overlay_codes.extend(codes)
        for flow in doc.get("data_flows", []):
            overlay_codes.extend([flow["from"], flow["to"]])
        for system in doc.get("systems", []):
            for codes in system.get("jurisdiction_nexus", {}).values():
                overlay_codes.extend(codes)
        check_scope_codes(sorted(set(overlay_codes)), hierarchy, label, errors, countries_only=True)

        active = set(doc["active_jurisdictions"])
        expanded = expand_jurisdictions(doc["active_jurisdictions"], hierarchy)
        for bucket, codes in doc.get("jurisdiction_nexus", {}).items():
            for code in codes:
                # A nexus code must be an active jurisdiction, something that contains one (the EU for DE),
                # or a subdivision of one (DE-BY for DE): subdivisions roll up to their country.
                if code not in expanded and not (expand_jurisdictions([code], hierarchy) & active):
                    errors.append(f"[{label}] jurisdiction_nexus.{bucket} contains '{code}' not present in active_jurisdictions {sorted(active)}")

        seen_systems: set[str] = set()
        for system in doc.get("systems", []):
            if system["system_id"] in seen_systems:
                errors.append(f"[{label}] Duplicate systems.system_id: {system['system_id']}")
            seen_systems.add(system["system_id"])

        for mapping in doc.get("control_mappings", []):
            target, control_id = mapping["principle_or_conflict_id"], mapping["control_id"]
            if target in principles:
                if control_id not in principle_controls(principles[target]):
                    errors.append(f"[{label}] control_id '{control_id}' not owned by principle '{target}'")
            elif target in conflicts:
                if control_id not in conflict_safeguard_ids(conflicts[target]):
                    errors.append(f"[{label}] control_id '{control_id}' not owned by conflict '{target}'")
            else:
                errors.append(f"[{label}] control_mappings references unknown id: {target}")

        for exc in doc.get("approved_exceptions", []):
            pid, control_id = exc["principle_id"], exc["control_id"]
            if pid not in principles:
                errors.append(f"[{label}] approved_exception references unknown principle: {pid}")
                continue
            controls = principle_controls(principles[pid])
            if control_id not in controls:
                errors.append(f"[{label}] approved_exception control_id '{control_id}' not owned by '{pid}'")
                continue
            # No default: only an explicit `waivable: true` allows an exception (the schema requires the flag).
            waivable = controls[control_id].get("waivable")
            if waivable is not True:
                stated = "waivable=false" if waivable is False else "no waivable: true"
                errors.append(f"[{label}] Statutory floor violation: control '{control_id}' on '{pid}' has {stated} and cannot be waived")
            if exc["approved_for_uuid"] != principles[pid]["uuid"]:
                errors.append(
                    f"[{label}] UUID-Exception Drift on '{pid}/{control_id}': approved_for_uuid={exc['approved_for_uuid']} "
                    f"!= compiled uuid={principles[pid]['uuid']}"
                )
            expires = parse_iso_date(exc["expires_on"], f"{label}.expires_on", errors)
            if expires and expires < reference_date:
                errors.append(f"[{label}] approved_exception on '{pid}/{control_id}' expired on {expires} (reference_date={reference_date})")
        overlays[path.name] = doc
    return overlays


def compile_workspace(root: Path, reference_date: dt.date, deterministic: bool = False) -> tuple[dict[str, Any], list[str]]:
    """Validate and compile a workspace. Returns (compiled_graph, errors)."""
    errors: list[str] = []
    check_no_symlinks(root, errors, Layout.WORKSPACE_DIRS + ("dist",))

    schemas_dir = root / Layout.SCHEMAS
    validators = {name: make_validator(schemas_dir, name) for name in SCHEMA_FILES}
    allowed_opa = load_opa_capabilities(root / Layout.HOOKS / "opa-capabilities.json", errors)

    triggers_doc, valid_triggers, hierarchy, valid_metrics, metrics_doc = _load_taxonomies(root, validators["taxonomy.schema.json"], errors)
    sources = _compile_sources(root, validators["source.schema.json"], hierarchy, reference_date, errors)
    control_owners: dict[str, str] = {}
    principles = _compile_principles(
        root,
        validators["principle.schema.json"],
        sources,
        valid_triggers,
        valid_metrics,
        hierarchy,
        allowed_opa,
        reference_date,
        control_owners,
        errors,
    )
    conflicts = _compile_conflicts(
        root, validators["conflict.schema.json"], sources, principles, valid_triggers, hierarchy, reference_date, control_owners, errors
    )
    for record_id in sorted(set(principles) | set(conflicts)):
        if record_id in control_owners:
            errors.append(f"[{record_id}] A control or safeguard id must not reuse a principle or conflict id")
    overlays = _compile_overlays(root, validators["overlay.schema.json"], principles, conflicts, hierarchy, reference_date, errors)

    actor_roles = list(validators["principle.schema.json"].schema["$defs"]["actorRole"]["enum"])
    graph = Graph(
        sources=sources,
        principles=principles,
        conflicts=conflicts,
        hierarchy=hierarchy,
        triggers=valid_triggers,
        metrics=valid_metrics,
        actor_roles=set(actor_roles),
    )
    eval_results = run_evals(root, validators["eval.schema.json"], graph, overlays, reference_date, errors)

    compiled_at = f"{reference_date.isoformat()}T00:00:00+00:00" if deterministic else dt.datetime.now(dt.timezone.utc).isoformat()
    compiled = {
        "schema_version": SCHEMA_VERSION,
        "reference_date": reference_date.isoformat(),
        "compiled_at": compiled_at,
        "counts": {
            "sources": len(sources),
            "principles": len(principles),
            "conflicts": len(conflicts),
            "overlays": len(overlays),
            "evals": len(eval_results),
        },
        "taxonomy": {
            "actor_roles": actor_roles,
            "triggers": triggers_doc.get("triggers", []),
            "jurisdictions": hierarchy,
            "metrics": metrics_doc.get("metrics", []),
        },
        "sources": sources,
        "principles": principles,
        "conflicts": conflicts,
        "eval_results": eval_results,
    }
    return compiled, errors
