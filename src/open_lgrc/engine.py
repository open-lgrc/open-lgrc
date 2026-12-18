"""Deterministic evaluation engine.

Given a compiled graph and a description of an organization or system (jurisdictions, nexus,
roles, activities, metrics, risk appetite), the engine returns which principles apply, which are
undetermined for lack of data, which conflicts arise and how they resolve, which controls are
required or waived, and whether a human must be brought in.

The engine is pure: no clock, no network, no randomness. The same graph and context always give
the same answer, which is what lets AI agents cite it and auditors replay it.
"""

from __future__ import annotations

import datetime as dt
import difflib
from dataclasses import dataclass, field
from typing import Any

from .constants import ACTIVE_SOURCE_STATUSES, APPETITE_RANK, APPETITES, RANK_TO_APPETITE, SCHEMA_VERSION
from .jurisdictions import EMPTY_HIERARCHY, jurisdiction_matches

THRESHOLD_OPS = {
    "gt": lambda a, b: a > b,
    "gte": lambda a, b: a >= b,
    "lt": lambda a, b: a < b,
    "lte": lambda a, b: a <= b,
    "eq": lambda a, b: a == b,
}


class ContextError(ValueError):
    """Raised when an evaluation context cannot be evaluated safely (unknown vocabulary, bad input)."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass
class Graph:
    """The parts of a compiled graph the engine needs."""

    sources: dict[str, dict[str, Any]]
    principles: dict[str, dict[str, Any]]
    conflicts: dict[str, dict[str, Any]]
    hierarchy: dict[str, Any] = field(default_factory=lambda: dict(EMPTY_HIERARCHY))
    triggers: set[str] = field(default_factory=set)
    metrics: dict[str, dict[str, Any]] = field(default_factory=dict)
    digest: str | None = None

    @classmethod
    def from_compiled(cls, compiled: dict[str, Any], digest: str | None = None) -> Graph:
        taxonomy = compiled.get("taxonomy", {})
        return cls(
            sources=compiled.get("sources", {}),
            principles=compiled.get("principles", {}),
            conflicts=compiled.get("conflicts", {}),
            hierarchy=taxonomy.get("jurisdictions") or dict(EMPTY_HIERARCHY),
            triggers={t["id"] for t in taxonomy.get("triggers", [])},
            metrics={m["id"]: m for m in taxonomy.get("metrics", [])},
            digest=digest,
        )


def eval_condition_block(block: dict[str, Any], active_triggers: set[str]) -> bool:
    all_of = set(block.get("all_of", []))
    any_of = set(block.get("any_of", []))
    none_of = set(block.get("none_of", []))
    if all_of and not all_of.issubset(active_triggers):
        return False
    if any_of and not (any_of & active_triggers):
        return False
    if none_of and (none_of & active_triggers):
        return False
    return True


def eval_thresholds_tristate(thresholds: list[dict[str, Any]], metrics: dict[str, float]) -> tuple[str, list[str]]:
    """Evaluate numeric thresholds without failing open.

    Returns ("true", []) when every predicate holds, ("false", []) when a supplied metric fails its
    predicate, and ("unknown", [missing...]) when nothing failed but a required metric was not supplied.
    A missing metric never silently removes an obligation.
    """
    missing: list[str] = []
    for rule in thresholds:
        metric = rule["metric"]
        if metric not in metrics:
            if metric not in missing:
                missing.append(metric)
            continue
        if not THRESHOLD_OPS[rule["op"]](metrics[metric], rule["value"]):
            return ("false", [])
    if missing:
        return ("unknown", missing)
    return ("true", [])


def principle_controls(principle: dict[str, Any]) -> dict[str, dict[str, Any]]:
    controls: dict[str, dict[str, Any]] = {}
    counsel = principle.get("counsel", {})
    for bucket in ("technological", "organizational", "legal_contractual"):
        for item in counsel.get(bucket, []):
            controls[item["control_id"]] = item
    return controls


def conflict_safeguard_ids(conflict: dict[str, Any]) -> set[str]:
    return {sg["safeguard_id"] for path in conflict.get("resolution_paths", []) for sg in path.get("required_safeguards", [])}


def context_problems(graph: Graph, context: dict[str, Any]) -> list[str]:
    """Vocabulary checks: every trigger and metric must exist in the taxonomies."""
    problems: list[str] = []
    for trigger in sorted(set(context.get("triggers", [])) - graph.triggers):
        hint = difflib.get_close_matches(trigger, sorted(graph.triggers), n=3)
        problems.append(f"Unknown trigger in context.triggers: {trigger!r} (closest: {hint})")
    for metric in context.get("metrics", {}) or {}:
        if metric not in graph.metrics:
            problems.append(f"Unknown metric in context.metrics: {metric!r}")
    if not context.get("jurisdictions"):
        problems.append("context.jurisdictions must list at least one ISO 3166 code")
    appetite = context.get("risk_appetite", "balanced")
    if appetite not in APPETITES:
        problems.append(f"Unknown risk_appetite {appetite!r}; expected one of {list(APPETITES)}")
    return problems


def _source_in_effect(principle: dict[str, Any], sources: dict[str, dict[str, Any]], as_of: dt.date) -> bool:
    """A principle applies only while at least one of its mandating sources (or any source, if none mandate) is in effect."""
    mandates = [g for g in principle["grounded_in"] if g["relation"] == "mandates"]
    entries = mandates if mandates else principle["grounded_in"]
    for entry in entries:
        src = sources.get(entry["source_id"])
        if not src or src["status"] not in ACTIVE_SOURCE_STATUSES:
            continue
        effective = dt.date.fromisoformat(src["effective_from"])
        sunset = dt.date.fromisoformat(src["sunset_date"]) if src.get("sunset_date") else None
        if as_of < effective or (sunset and as_of > sunset):
            continue
        anchor_ids = entry.get("anchor_ids", [])
        if not anchor_ids:
            return True
        anchors = {a["anchor_id"]: a for a in src.get("anchors", [])}
        if all(as_of >= dt.date.fromisoformat(anchors.get(aid, {}).get("effective_date") or src["effective_from"]) for aid in anchor_ids):
            return True
    return False


def _overlay_exceptions(graph: Graph, overlay: dict[str, Any] | None, as_of: dt.date) -> tuple[dict[str, set[str]], list[str]]:
    """Return the exceptions an overlay may legitimately apply, plus warnings for the ones it may not.

    An exception is void when it targets a non-waivable control, when it was approved for a
    different version of the principle (UUID drift), or when it has expired.
    """
    waived: dict[str, set[str]] = {}
    warnings: list[str] = []
    if not overlay:
        return waived, warnings
    for exc in overlay.get("approved_exceptions", []):
        pid, ctrl = exc["principle_id"], exc["control_id"]
        principle = graph.principles.get(pid)
        if principle is None:
            warnings.append(f"Exception ignored: unknown principle {pid!r}")
            continue
        controls = principle_controls(principle)
        if ctrl not in controls:
            warnings.append(f"Exception ignored: control {ctrl!r} is not part of {pid!r}")
            continue
        if controls[ctrl].get("waivable", True) is False:
            warnings.append(f"Exception ignored: control {ctrl!r} on {pid!r} is a non-waivable statutory floor")
            continue
        if exc["approved_for_uuid"] != principle.get("uuid"):
            warnings.append(
                f"Exception void: {pid!r}/{ctrl!r} was approved for {exc['approved_for_uuid']} but the principle is now "
                f"{principle.get('uuid')} (the rule changed; re-approve)"
            )
            continue
        if dt.date.fromisoformat(exc["expires_on"]) < as_of:
            warnings.append(f"Exception expired on {exc['expires_on']}: {pid!r}/{ctrl!r}")
            continue
        waived.setdefault(pid, set()).add(ctrl)
    return waived, warnings


def evaluate(
    graph: Graph,
    context: dict[str, Any],
    overlay: dict[str, Any] | None = None,
    system_id: str | None = None,
    default_as_of: dt.date | None = None,
) -> dict[str, Any]:
    """Evaluate one context against the graph. Raises :class:`ContextError` on unknown vocabulary."""
    problems = context_problems(graph, context)
    if system_id and not overlay:
        problems.append(f"system_id {system_id!r} was given without an overlay to resolve it")
    as_of = default_as_of or dt.date.today()
    if context.get("as_of_date"):
        try:
            as_of = dt.date.fromisoformat(context["as_of_date"])
        except (TypeError, ValueError):
            problems.append(f"Invalid as_of_date {context['as_of_date']!r}; expected YYYY-MM-DD")
    if problems:
        raise ContextError(problems)

    roles = set(context.get("actor_roles", []))
    nexus = context.get("jurisdiction_nexus")
    ai_tier = context.get("ai_risk_tier")
    appetite = context.get("risk_appetite", "balanced")
    domain_overrides = dict(context.get("domain_overrides", {}))
    data_flows = context.get("data_flows") or (overlay.get("data_flows", []) if overlay else [])

    if overlay and system_id:
        system = next((s for s in overlay.get("systems", []) if s["system_id"] == system_id), None)
        if system is None:
            raise ContextError([f"system_id {system_id!r} not found in overlay {overlay.get('org_name', '')!r}"])
        roles = set(system["actor_roles"])
        if system.get("jurisdiction_nexus"):
            nexus = system["jurisdiction_nexus"]
        if system.get("ai_risk_tier"):
            ai_tier = system["ai_risk_tier"]

    waived_by_overlay, exception_warnings = _overlay_exceptions(graph, overlay, as_of)

    triggers = set(context.get("triggers", []))
    metrics: dict[str, float] = context.get("metrics", {}) or {}
    hierarchy = graph.hierarchy

    context_jurs = list(context["jurisdictions"])
    all_context_jurs = list(context_jurs)
    if nexus:
        for codes in nexus.values():
            for code in codes:
                if code not in all_context_jurs:
                    all_context_jurs.append(code)

    matched: list[str] = []
    unknown: dict[str, list[str]] = {}
    required: set[str] = set()
    waived: set[str] = set()
    sources_used: set[str] = set()

    for pid, principle in sorted(graph.principles.items()):
        if principle.get("status", "active") != "active":
            continue
        app = principle["applicability"]

        required_nexus = app.get("required_nexus", ["any"])
        if "any" in required_nexus:
            if not jurisdiction_matches(app["jurisdictions"], all_context_jurs, hierarchy):
                continue
        else:
            # A specific nexus is required: without nexus data we cannot establish it, so we do not match.
            if not nexus:
                continue
            nexus_jurs = [code for key in required_nexus for code in nexus.get(key, [])]
            if not nexus_jurs or not jurisdiction_matches(app["jurisdictions"], nexus_jurs, hierarchy):
                continue

        if app.get("transfer_scope", "any") != "any":
            has_outbound = any(
                flow["from"] != flow["to"] and jurisdiction_matches(app["jurisdictions"], [flow["from"]], hierarchy) for flow in data_flows
            )
            if not has_outbound:
                continue

        if app.get("actor_roles") and not (set(app["actor_roles"]) & roles):
            continue
        if app.get("ai_risk_tiers") and ai_tier not in app["ai_risk_tiers"]:
            continue

        conditions_ok = eval_condition_block(app["conditions"], triggers)
        if not conditions_ok and app.get("any_of_groups"):
            conditions_ok = any(eval_condition_block(g, triggers) for g in app["any_of_groups"])
        if not conditions_ok:
            continue

        if not _source_in_effect(principle, graph.sources, as_of):
            continue

        if app.get("thresholds"):
            state, missing = eval_thresholds_tristate(app["thresholds"], metrics)
            if state == "false":
                continue
            if state == "unknown":
                unknown[pid] = missing
                continue

        matched.append(pid)
        control_ids = set(principle_controls(principle))
        principle_waived = control_ids & waived_by_overlay.get(pid, set())
        waived |= principle_waived
        required |= control_ids - principle_waived
        for entry in principle["grounded_in"]:
            sources_used.add(entry["source_id"])

    matched_set = set(matched)
    conflicts_out: list[dict[str, Any]] = []
    modes: list[str] = []
    escalation = False

    for cid, conflict in sorted(graph.conflicts.items()):
        if not set(conflict["principles_in_tension"]).issubset(matched_set):
            continue
        if conflict.get("when_triggers") and not eval_condition_block(conflict["when_triggers"], triggers):
            continue

        ranks = [
            APPETITE_RANK[domain_overrides.get(graph.principles[pid]["domain"], appetite)]
            for pid in conflict["principles_in_tension"]
            if pid in graph.principles
        ]
        effective = RANK_TO_APPETITE[min(ranks)] if ranks else appetite

        ordered = sorted(
            enumerate(conflict["resolution_paths"]),
            key=lambda item: (item[1].get("priority", 1000 + item[0]), item[0]),
        )
        strategy = conflict.get("evaluation_strategy", "first_match")
        selected: list[str] = []
        for _, path in ordered:
            if not jurisdiction_matches(path.get("applies_to_jurisdictions", ["GLOBAL"]), all_context_jurs, hierarchy):
                continue
            if effective not in path.get("risk_appetite_match", list(APPETITES)):
                continue
            if path.get("ai_risk_tiers") and ai_tier not in path["ai_risk_tiers"]:
                continue
            if path.get("when_triggers") and not eval_condition_block(path["when_triggers"], triggers):
                continue
            selected.append(path["path_id"])
            modes.append(path["resolution_mode"])
            for safeguard in path["required_safeguards"]:
                required.add(safeguard["safeguard_id"])
            if path["resolution_mode"] == "conditional_hold_with_escalation":
                escalation = True
            if strategy == "first_match":
                break

        for entry in conflict.get("grounded_in", []):
            sources_used.add(entry["source_id"])

        # Fail closed: an active conflict that no resolution path handles always goes to a human.
        if not selected:
            escalation = True
        elif conflict.get("escalation_trigger") and effective == "conservative":
            escalation = True

        conflicts_out.append({"conflict_id": cid, "effective_appetite": effective, "selected_paths": selected})

    translation_notices: list[str] = []
    drift_warnings: list[str] = []
    citations: list[dict[str, Any]] = []
    for sid in sorted(sources_used):
        src = graph.sources.get(sid)
        if not src:
            continue
        compiled = src.get("_compiled", {})
        if compiled.get("has_unofficial_translation"):
            translation_notices.append(f"{sid}: an unofficial translation is listed; only the authoritative-language text is legally binding")
        if compiled.get("drift_status", "clean") != "clean":
            drift_warnings.append(f"{sid}: source watch reported {compiled.get('drift_status')}; re-verify before relying on it")
        if compiled.get("ttl_status") == "overdue":
            drift_warnings.append(f"{sid}: source review is overdue; re-verify before relying on it")
    for pid in matched:
        for entry in graph.principles[pid]["grounded_in"]:
            src = graph.sources.get(entry["source_id"], {})
            citations.append(
                {
                    "principle_id": pid,
                    "source_id": entry["source_id"],
                    "relation": entry["relation"],
                    "ref": entry.get("ref", ""),
                    "url": src.get("canonical_url", ""),
                }
            )

    return {
        "graph_schema_version": SCHEMA_VERSION,
        "graph_digest": graph.digest,
        "evaluated_as_of_date": as_of.isoformat(),
        "matched_principles": matched,
        "principle_uuids": {pid: graph.principles[pid].get("uuid") for pid in matched},
        "unknown_threshold_principles": [{"principle_id": pid, "missing_metrics": missing} for pid, missing in sorted(unknown.items())],
        "matched_conflicts": conflicts_out,
        "matched_resolution_modes": sorted(set(modes)),
        "required_controls": sorted(required),
        "waived_controls": sorted(waived),
        "exception_warnings": exception_warnings,
        "translation_notices": translation_notices,
        "source_drift_warnings": drift_warnings,
        "sources_used": sorted(sources_used),
        "citations": citations,
        "escalation_required": escalation,
    }
