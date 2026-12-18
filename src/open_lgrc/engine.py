"""Deterministic evaluation engine.

Given a compiled graph and a description of an organization or system (jurisdictions, nexus,
roles, activities, metrics, risk appetite), the engine returns which principles apply, which are
undetermined for lack of data, which conflicts arise and how they resolve, which controls are
required or waived, and whether a person must decide.

The engine is pure: no clock, no network, no randomness. The same graph and context always give
the same answer, which is what lets AI agents cite it and auditors replay it.

It fails closed. When it cannot establish something (a missing metric, a missing nexus, an unknown
term, a non-finite number), it says so instead of treating the gap as "does not apply".
"""

from __future__ import annotations

import datetime as dt
import difflib
import math
from dataclasses import dataclass, field
from typing import Any

from .constants import (
    ACTIVE_SOURCE_STATUSES,
    AI_RISK_TIERS,
    APPETITE_RANK,
    APPETITES,
    COUNTRY_CODE_RE,
    DOMAINS,
    RANK_TO_APPETITE,
    SCHEMA_VERSION,
)
from .jurisdictions import EMPTY_HIERARCHY, expand_jurisdictions, jurisdiction_matches

THRESHOLD_OPS = {
    "gt": lambda a, b: a > b,
    "gte": lambda a, b: a >= b,
    "lt": lambda a, b: a < b,
    "lte": lambda a, b: a <= b,
    "eq": lambda a, b: a == b,
}

NEXUS_KINDS = ("corporate_establishment", "customer_markets", "compute_regions")

# Appetite used when neither the context nor the overlay states one: the most protective.
DEFAULT_APPETITE = "conservative"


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
    actor_roles: set[str] = field(default_factory=set)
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
            actor_roles=set(taxonomy.get("actor_roles", [])),
            digest=digest,
        )

    def scoped_jurisdictions(self) -> set[str]:
        """Every jurisdiction the library scopes a principle or a conflict path to, except the wildcard."""
        wildcard = self.hierarchy.get("wildcard", "GLOBAL")
        scoped: set[str] = set()
        for principle in self.principles.values():
            scoped.update(principle["applicability"]["jurisdictions"])
        for conflict in self.conflicts.values():
            for path in conflict.get("resolution_paths", []):
                scoped.update(path.get("applies_to_jurisdictions", []))
        scoped.discard(wildcard)
        return scoped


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


def _alias_map(hierarchy: dict[str, Any]) -> dict[str, str]:
    return dict(hierarchy.get("aliases", {}) or {})


def _normalize_code(code: Any, aliases: dict[str, str], where: str, problems: list[str], notices: list[str]) -> str | None:
    if not isinstance(code, str) or not COUNTRY_CODE_RE.fullmatch(code):
        problems.append(f"{where}: {code!r} is not an ISO 3166 code such as 'DE', 'GB' or 'US-CA'")
        return None
    if code in aliases:
        notices.append(f"{where}: {code!r} was read as {aliases[code]!r} (ISO 3166-1)")
        return aliases[code]
    return code


def _alias_codes(codes: list[str], aliases: dict[str, str], where: str, notices: list[str]) -> list[str]:
    """Map alias codes (for example UK) to ISO 3166-1 (GB) in data that was already schema-validated."""
    out: list[str] = []
    for code in codes:
        if code in aliases:
            notices.append(f"{where}: {code!r} was read as {aliases[code]!r} (ISO 3166-1)")
            code = aliases[code]
        if code not in out:
            out.append(code)
    return out


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_context(graph: Graph, context: dict[str, Any]) -> tuple[list[str], list[str], dict[str, Any]]:
    """Validate vocabulary and values; return (problems, notices, normalized context fields)."""
    problems: list[str] = []
    notices: list[str] = []
    aliases = _alias_map(graph.hierarchy)

    jurisdictions: list[str] = []
    raw_jurisdictions = context.get("jurisdictions")
    if not isinstance(raw_jurisdictions, list) or not raw_jurisdictions:
        problems.append("context.jurisdictions must list at least one ISO 3166 code")
    else:
        for code in raw_jurisdictions:
            norm = _normalize_code(code, aliases, "context.jurisdictions", problems, notices)
            if norm and norm not in jurisdictions:
                jurisdictions.append(norm)

    nexus: dict[str, list[str]] | None = None
    raw_nexus = context.get("jurisdiction_nexus")
    if raw_nexus is not None:
        nexus = {}
        if not isinstance(raw_nexus, dict):
            problems.append("context.jurisdiction_nexus must be a mapping of nexus kind to codes")
        else:
            for kind, codes in raw_nexus.items():
                if kind not in NEXUS_KINDS:
                    problems.append(f"context.jurisdiction_nexus: unknown nexus kind {kind!r}; expected one of {list(NEXUS_KINDS)}")
                    continue
                normalized = []
                for code in codes if isinstance(codes, list) else [codes]:
                    norm = _normalize_code(code, aliases, f"context.jurisdiction_nexus.{kind}", problems, notices)
                    if norm and norm not in normalized:
                        normalized.append(norm)
                nexus[kind] = normalized

    flows: list[dict[str, str]] = []
    for idx, flow in enumerate(context.get("data_flows") or []):
        if not isinstance(flow, dict):
            problems.append(f"context.data_flows[{idx}] must be a mapping with 'from' and 'to'")
            continue
        src = _normalize_code(flow.get("from"), aliases, f"context.data_flows[{idx}].from", problems, notices)
        dst = _normalize_code(flow.get("to"), aliases, f"context.data_flows[{idx}].to", problems, notices)
        if src and dst:
            flows.append({"from": src, "to": dst})

    for trigger in sorted(set(context.get("triggers", [])) - graph.triggers):
        hint = difflib.get_close_matches(trigger, sorted(graph.triggers), n=3)
        problems.append(f"Unknown trigger in context.triggers: {trigger!r} (closest: {hint})")

    if graph.actor_roles:
        for role in sorted(set(context.get("actor_roles", [])) - graph.actor_roles):
            hint = difflib.get_close_matches(role, sorted(graph.actor_roles), n=3)
            problems.append(f"Unknown actor role in context.actor_roles: {role!r} (closest: {hint})")

    metrics = context.get("metrics", {}) or {}
    if not isinstance(metrics, dict):
        problems.append("context.metrics must be a mapping of metric id to number")
        metrics = {}
    for metric, value in metrics.items():
        if metric not in graph.metrics:
            hint = difflib.get_close_matches(metric, sorted(graph.metrics), n=3)
            problems.append(f"Unknown metric in context.metrics: {metric!r} (closest: {hint})")
        elif not _is_number(value) or not math.isfinite(value):
            problems.append(f"context.metrics.{metric}: {value!r} is not a finite number; omit the metric if it is unknown")
        elif graph.metrics[metric].get("minimum") is not None and value < graph.metrics[metric]["minimum"]:
            problems.append(f"context.metrics.{metric}: {value!r} is below the minimum {graph.metrics[metric]['minimum']}")

    appetite = context.get("risk_appetite")
    if appetite is not None and appetite not in APPETITES:
        problems.append(f"Unknown risk_appetite {appetite!r}; expected one of {list(APPETITES)}")
    for domain, value in (context.get("domain_overrides") or {}).items():
        if domain not in DOMAINS:
            problems.append(f"context.domain_overrides: unknown domain {domain!r}; expected one of {list(DOMAINS)}")
        if value not in APPETITES:
            problems.append(f"context.domain_overrides.{domain}: unknown appetite {value!r}")

    tier = context.get("ai_risk_tier")
    if tier is not None and tier not in AI_RISK_TIERS:
        problems.append(f"Unknown ai_risk_tier {tier!r}; expected one of {list(AI_RISK_TIERS)}")

    normalized = {"jurisdictions": jurisdictions, "nexus": nexus, "data_flows": flows, "metrics": metrics}
    return problems, notices, normalized


def context_problems(graph: Graph, context: dict[str, Any]) -> list[str]:
    """Vocabulary and value checks for a context (empty list when the context can be evaluated)."""
    return _check_context(graph, context)[0]


def effective_appetites(context: dict[str, Any], overlay: dict[str, Any] | None) -> dict[str, str]:
    """Per-domain risk appetite.

    For each domain, the most conservative of what the context states and what the organization's
    overlay declares. A context can make an answer stricter than the organization's policy, never
    looser. With nothing stated, the default is conservative.
    """
    out: dict[str, str] = {}
    ctx_default = context.get("risk_appetite")
    ctx_overrides = context.get("domain_overrides") or {}
    ovl_default = overlay.get("default_risk_appetite") if overlay else None
    ovl_overrides = (overlay.get("domain_overrides") or {}) if overlay else {}
    for domain in DOMAINS:
        candidates = [v for v in (ctx_overrides.get(domain) or ctx_default, ovl_overrides.get(domain) or ovl_default) if v]
        out[domain] = RANK_TO_APPETITE[min(APPETITE_RANK[v] for v in candidates)] if candidates else DEFAULT_APPETITE
    return out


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
        if controls[ctrl].get("waivable") is not True:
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


def _nexus_status(
    app: dict[str, Any], nexus: dict[str, list[str]] | None, all_context_jurs: list[str], hierarchy: dict[str, Any]
) -> tuple[bool, list[str]]:
    """Return (candidate, missing_nexus_kinds).

    A principle with ``required_nexus: [any]`` is a candidate when any context code falls under its
    jurisdictions. With specific nexus kinds, only codes in those kinds establish the nexus. If they
    do not, but some required kinds were simply not supplied while the context touches the principle's
    jurisdictions, the principle is a candidate whose nexus is undetermined.
    """
    required = app.get("required_nexus", ["any"])
    if "any" in required:
        return jurisdiction_matches(app["jurisdictions"], all_context_jurs, hierarchy), []
    supplied = nexus or {}
    codes = [code for kind in required for code in supplied.get(kind, [])]
    if codes and jurisdiction_matches(app["jurisdictions"], codes, hierarchy):
        return True, []
    absent = [kind for kind in required if kind not in supplied]
    if absent and jurisdiction_matches(app["jurisdictions"], all_context_jurs, hierarchy):
        return True, absent
    return False, []


def _review_warnings(graph: Graph, principle_ids: list[str], conflict_ids: list[str], source_ids: list[str], as_of: dt.date) -> list[str]:
    """Records whose scheduled review falls before the evaluation date."""
    warnings: list[str] = []
    for pid in principle_ids:
        due = graph.principles[pid].get("lifecycle", {}).get("next_review_due")
        if due and dt.date.fromisoformat(due) < as_of:
            warnings.append(f"principle {pid}: review was due on {due}; re-verify before relying on it")
    for cid in conflict_ids:
        due = graph.conflicts[cid].get("lifecycle", {}).get("next_review_due")
        if due and dt.date.fromisoformat(due) < as_of:
            warnings.append(f"conflict {cid}: review was due on {due}; re-verify before relying on it")
    for sid in source_ids:
        feed = graph.sources.get(sid, {}).get("watch_feed", {})
        if feed.get("last_checked"):
            due = dt.date.fromisoformat(feed["last_checked"]) + dt.timedelta(days=feed.get("check_cadence_days", 90))
            if due < as_of:
                warnings.append(f"source {sid}: last checked {feed['last_checked']}, check was due on {due.isoformat()}")
    return warnings


def _review_status(principle: dict[str, Any]) -> dict[str, Any]:
    review = principle.get("review") or {}
    maturity = principle.get("maturity", "community")
    return {
        "maturity": maturity,
        "review_method": review.get("method"),
        "ai_assisted": (principle.get("provenance") or {}).get("ai_assisted"),
        "verified": maturity == "stable" and review.get("method") == "qualified_review",
    }


def evaluate(
    graph: Graph,
    context: dict[str, Any],
    overlay: dict[str, Any] | None = None,
    system_id: str | None = None,
    default_as_of: dt.date | None = None,
) -> dict[str, Any]:
    """Evaluate one context against the graph. Raises :class:`ContextError` when it cannot do so safely."""
    if not isinstance(context, dict):
        raise ContextError(["context must be a mapping"])
    problems, jurisdiction_notices, norm = _check_context(graph, context)
    if system_id and not overlay:
        problems.append(f"system_id {system_id!r} was given without an overlay to resolve it")
    as_of = default_as_of or dt.date.today()
    if context.get("as_of_date"):
        try:
            as_of = dt.date.fromisoformat(context["as_of_date"])
        except (TypeError, ValueError):
            problems.append(f"Invalid as_of_date {context['as_of_date']!r}; expected YYYY-MM-DD")

    roles = set(context.get("actor_roles", []))
    nexus = norm["nexus"]
    ai_tier = context.get("ai_risk_tier")
    if overlay and system_id:
        system = next((s for s in overlay.get("systems", []) if s["system_id"] == system_id), None)
        if system is None:
            known = [s["system_id"] for s in overlay.get("systems", [])]
            problems.append(f"system_id {system_id!r} not found in the overlay (known: {known})")
        else:
            roles = set(system["actor_roles"])
            if system.get("jurisdiction_nexus"):
                aliases = _alias_map(graph.hierarchy)
                nexus = {
                    kind: _alias_codes(codes, aliases, f"overlay system {system_id}.jurisdiction_nexus.{kind}", jurisdiction_notices)
                    for kind, codes in system["jurisdiction_nexus"].items()
                }
            if system.get("ai_risk_tier"):
                ai_tier = system["ai_risk_tier"]
    if problems:
        raise ContextError(problems)

    appetites = effective_appetites(context, overlay)
    data_flows = norm["data_flows"]
    if not data_flows and overlay:
        aliases = _alias_map(graph.hierarchy)
        data_flows = [
            {
                "from": _alias_codes([flow["from"]], aliases, "overlay.data_flows", jurisdiction_notices)[0],
                "to": _alias_codes([flow["to"]], aliases, "overlay.data_flows", jurisdiction_notices)[0],
            }
            for flow in overlay.get("data_flows", [])
        ]
    waived_by_overlay, exception_warnings = _overlay_exceptions(graph, overlay, as_of)
    triggers = set(context.get("triggers", []))
    metrics: dict[str, float] = norm["metrics"]
    hierarchy = graph.hierarchy

    all_context_jurs = list(norm["jurisdictions"])
    for codes in (nexus or {}).values():
        for code in codes:
            if code not in all_context_jurs:
                all_context_jurs.append(code)

    scoped = graph.scoped_jurisdictions()
    wildcard = hierarchy.get("wildcard", "GLOBAL")
    uncovered = [code for code in all_context_jurs if not ((expand_jurisdictions([code], hierarchy) - {wildcard}) & scoped)]
    for code in uncovered:
        jurisdiction_notices.append(
            f"No principle in this graph is scoped to {code}; an empty result for {code} does not mean there are no obligations there"
        )

    matched: list[str] = []
    unknown_thresholds: dict[str, list[str]] = {}
    unknown_nexus: dict[str, list[str]] = {}
    required: set[str] = set()
    waived: set[str] = set()
    sources_used: set[str] = set()

    for pid, principle in sorted(graph.principles.items()):
        if principle.get("status", "active") != "active":
            continue
        app = principle["applicability"]

        candidate, missing_nexus = _nexus_status(app, nexus, all_context_jurs, hierarchy)
        if not candidate:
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

        state, missing_metrics = ("true", [])
        if app.get("thresholds"):
            state, missing_metrics = eval_thresholds_tristate(app["thresholds"], metrics)
        if state == "false":
            continue
        if missing_nexus or state == "unknown":
            if missing_nexus:
                unknown_nexus[pid] = missing_nexus
            if state == "unknown":
                unknown_thresholds[pid] = missing_metrics
            continue

        matched.append(pid)
        control_ids = set(principle_controls(principle))
        principle_waived = control_ids & waived_by_overlay.get(pid, set())
        waived |= principle_waived
        required |= control_ids - principle_waived
        for entry in principle["grounded_in"]:
            sources_used.add(entry["source_id"])

    matched_set = set(matched)
    undetermined_set = set(unknown_thresholds) | set(unknown_nexus)
    conflicts_out: list[dict[str, Any]] = []
    potential_conflicts: list[str] = []
    modes: list[str] = []
    escalation = False

    for cid, conflict in sorted(graph.conflicts.items()):
        tension = set(conflict["principles_in_tension"])
        if conflict.get("when_triggers") and not eval_condition_block(conflict["when_triggers"], triggers):
            continue
        if not tension <= matched_set:
            if tension <= matched_set | undetermined_set:
                potential_conflicts.append(cid)
            continue

        ranks = [APPETITE_RANK[appetites[graph.principles[pid]["domain"]]] for pid in tension if pid in graph.principles]
        effective = RANK_TO_APPETITE[min(ranks)] if ranks else DEFAULT_APPETITE

        ordered = sorted(enumerate(conflict["resolution_paths"]), key=lambda item: (item[1].get("priority", 1000 + item[0]), item[0]))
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

        # Fail closed: an active conflict that no resolution path handles always goes to a person,
        # and so does every active conflict under a conservative effective appetite.
        if not selected or effective == "conservative":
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
            drift_warnings.append(f"{sid}: the source watch reported {compiled.get('drift_status')}; re-verify before relying on it")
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

    reviewed_ids = sorted(matched_set | undetermined_set)
    return {
        "graph_schema_version": SCHEMA_VERSION,
        "graph_digest": graph.digest,
        "evaluated_as_of_date": as_of.isoformat(),
        "matched_principles": matched,
        "principle_uuids": {pid: graph.principles[pid].get("uuid") for pid in matched},
        "principle_review": {pid: _review_status(graph.principles[pid]) for pid in reviewed_ids},
        "unknown_threshold_principles": [{"principle_id": pid, "missing_metrics": missing} for pid, missing in sorted(unknown_thresholds.items())],
        "unknown_nexus_principles": [{"principle_id": pid, "missing_nexus": missing} for pid, missing in sorted(unknown_nexus.items())],
        "needs_more_information": bool(unknown_thresholds or unknown_nexus),
        "matched_conflicts": conflicts_out,
        "potential_conflicts": potential_conflicts,
        "matched_resolution_modes": sorted(set(modes)),
        "effective_appetites": appetites,
        "required_controls": sorted(required),
        "waived_controls": sorted(waived),
        "exception_warnings": exception_warnings,
        "jurisdiction_notices": jurisdiction_notices,
        "translation_notices": translation_notices,
        "source_drift_warnings": drift_warnings,
        "review_warnings": _review_warnings(graph, reviewed_ids, [c["conflict_id"] for c in conflicts_out], sorted(sources_used), as_of),
        "sources_used": sorted(sources_used),
        "citations": citations,
        "escalation_required": escalation,
    }
