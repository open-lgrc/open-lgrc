"""Deterministic evaluation engine.

Given a compiled graph and a description of an organization or system (jurisdictions, nexus,
roles, activities, metrics, risk appetite), the engine returns which principles apply, which are
undetermined for lack of data, which take effect later, which conflicts arise and how they
resolve, which controls are required or waived, and whether a person must decide.

The engine is pure: no clock, no network, no randomness. The same graph and context always give
the same answer, which is what lets AI agents cite it and auditors replay it.

It fails closed. When it cannot establish something (a missing metric, a missing nexus, an unknown
term, a non-finite number), it says so instead of treating the gap as "does not apply". A context
or overlay it cannot read raises :class:`ContextError` and nothing else.
"""

from __future__ import annotations

import datetime as dt
import difflib
import math
import reprlib
import sys
from dataclasses import dataclass, field
from typing import Any

from .constants import (
    ACTIVE_SOURCE_STATUSES,
    AI_RISK_TIERS,
    APPETITE_RANK,
    APPETITES,
    COUNTRY_CODE_RE,
    DOMAINS,
    ISO_DATE_RE,
    RANK_TO_APPETITE,
    SCHEMA_VERSION,
    UPCOMING_SOURCE_STATUSES,
    VOLUNTARY_AUTHORITY,
    VOLUNTARY_RELATIONS,
)
from .jurisdictions import EMPTY_HIERARCHY, expand_jurisdictions, jurisdiction_matches, normalize_alias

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

# Three-valued (Kleene) truth values for applicability. "unknown" means a metric the decision
# needs was not supplied; it is never read as "false".
TRUE, FALSE, UNKNOWN = "true", "false", "unknown"

# Values quoted in error messages are shortened, so a huge or deeply nested input cannot make the
# message itself fail or flood the caller.
_SHORT = reprlib.Repr()
_SHORT.maxstring = 80
_SHORT.maxother = 80
_SHORT.maxlong = 40
_SHORT.maxlevel = 2


def _show(value: Any) -> str:
    return _SHORT.repr(value)


def _type_name(value: Any) -> str:
    for kind, name in ((bool, "a boolean"), (int, "a number"), (float, "a number"), (str, "a string"), (list, "a list"), (dict, "a mapping")):
        if isinstance(value, kind):
            return name
    return "null" if value is None else type(value).__name__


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


def is_finite_number(value: Any) -> bool:
    """True for an int or float (never a bool) that is finite and within the float range."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if isinstance(value, float):
        return math.isfinite(value)
    return abs(value) <= sys.float_info.max


def parse_iso_date(value: Any) -> dt.date | None:
    """A ``YYYY-MM-DD`` string as a date, or None. The same strings are accepted on every supported Python."""
    if not isinstance(value, str) or not ISO_DATE_RE.fullmatch(value):
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        return None


# Applicability logic ------------------------------------------------------------------------------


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


def kleene_and(parts: list[tuple[str, list[str]]]) -> tuple[str, list[str]]:
    """False if any part is false, else unknown if any part is unknown, else true.

    An unknown result lists the missing metrics of its unknown parts only, sorted.
    """
    if any(state == FALSE for state, _ in parts):
        return FALSE, []
    if any(state == UNKNOWN for state, _ in parts):
        return UNKNOWN, sorted({metric for state, missing in parts if state == UNKNOWN for metric in missing})
    return TRUE, []


def kleene_or(parts: list[tuple[str, list[str]]]) -> tuple[str, list[str]]:
    """True if any part is true, else unknown if any part is unknown, else false (also for no parts).

    An unknown result lists the missing metrics of its unknown parts only, sorted.
    """
    if any(state == TRUE for state, _ in parts):
        return TRUE, []
    if any(state == UNKNOWN for state, _ in parts):
        return UNKNOWN, sorted({metric for state, missing in parts if state == UNKNOWN for metric in missing})
    return FALSE, []


def eval_thresholds_tristate(thresholds: list[dict[str, Any]], metrics: dict[str, float]) -> tuple[str, list[str]]:
    """Evaluate numeric thresholds without failing open.

    Returns ("true", []) when every predicate holds, ("false", []) when a supplied metric fails its
    predicate, and ("unknown", [missing...]) when nothing failed but a required metric was not supplied.
    A missing metric never silently removes an obligation. A rule whose value is not a finite number
    (which the compiler refuses) or whose operator is unknown cannot be decided either: it counts as
    unknown, never as false, and its metric is listed.
    """
    missing: list[str] = []
    for rule in thresholds:
        metric = rule["metric"]
        op = THRESHOLD_OPS.get(rule["op"]) if isinstance(rule.get("op"), str) else None
        value = rule.get("value")
        if op is None or not is_finite_number(value) or metric not in metrics:
            if metric not in missing:
                missing.append(metric)
            continue
        if not op(metrics[metric], value):
            return (FALSE, [])
    if missing:
        return (UNKNOWN, missing)
    return (TRUE, [])


def _eval_group(group: dict[str, Any], triggers: set[str], metrics: dict[str, float]) -> tuple[str, list[str]]:
    """An alternative group holds when its trigger block holds and its own thresholds hold."""
    if not eval_condition_block(group, triggers):
        return FALSE, []
    if group.get("thresholds"):
        return kleene_and([eval_thresholds_tristate(group["thresholds"], metrics)])
    return TRUE, []


def eval_applicability(app: dict[str, Any], triggers: set[str], metrics: dict[str, float]) -> tuple[str, list[str]]:
    """Three-valued applicability: conditions AND (one of any_of_groups, if any) AND thresholds.

    Returns (state, missing_metrics). The conditions are trigger lists, so they are true or false. A
    group holds when its trigger block and its own thresholds hold; at least one group must hold
    (Kleene OR). The top-level thresholds are ANDed with the rest. An unknown result lists exactly the
    metrics whose absence kept it unknown, sorted; metrics of parts that were already decided are not
    listed.
    """
    if not eval_condition_block(app["conditions"], triggers):
        return FALSE, []
    parts: list[tuple[str, list[str]]] = []
    groups = app.get("any_of_groups") or []
    if groups:
        parts.append(kleene_or([_eval_group(group, triggers, metrics) for group in groups]))
    if app.get("thresholds"):
        parts.append(eval_thresholds_tristate(app["thresholds"], metrics))
    return kleene_and(parts)


# Controls ---------------------------------------------------------------------------------------


def principle_controls(principle: dict[str, Any]) -> dict[str, dict[str, Any]]:
    controls: dict[str, dict[str, Any]] = {}
    counsel = principle.get("counsel", {})
    for bucket in ("technological", "organizational", "legal_contractual"):
        for item in counsel.get(bucket, []):
            controls[item["control_id"]] = item
    return controls


def conflict_safeguard_ids(conflict: dict[str, Any]) -> set[str]:
    return {sg["safeguard_id"] for path in conflict.get("resolution_paths", []) for sg in path.get("required_safeguards", [])}


# Input checks -----------------------------------------------------------------------------------


def _alias_map(hierarchy: dict[str, Any]) -> dict[str, str]:
    return dict(hierarchy.get("aliases", {}) or {})


def _alias_notice(code: str, normalized: str, where: str) -> str:
    standard = "ISO 3166-1" if normalized == normalized.split("-", 1)[0] else "ISO 3166-2"
    return f"{where}: {code!r} was read as {normalized!r} ({standard})"


def _normalize_code(code: Any, aliases: dict[str, str], where: str, problems: list[str], notices: list[str]) -> str | None:
    if not isinstance(code, str) or not COUNTRY_CODE_RE.fullmatch(code):
        problems.append(f"{where}: {_show(code)} is not an ISO 3166 code such as 'DE', 'GB' or 'US-CA'")
        return None
    normalized = normalize_alias(code, aliases)
    if normalized != code:
        notices.append(_alias_notice(code, normalized, where))
    return normalized


def _alias_codes(codes: list[str], aliases: dict[str, str], where: str, notices: list[str]) -> list[str]:
    """Map alias codes (for example UK or UK-SCT) to ISO 3166 (GB, GB-SCT) in data that was already checked."""
    out: list[str] = []
    for code in codes:
        normalized = normalize_alias(code, aliases)
        if normalized != code:
            notices.append(_alias_notice(code, normalized, where))
        if normalized not in out:
            out.append(normalized)
    return out


def _string_list(value: Any, where: str, problems: list[str]) -> list[str]:
    """The strings of an optional list field (absent or null gives an empty list)."""
    if value is None:
        return []
    if not isinstance(value, list):
        problems.append(f"{where} must be a list of strings, not {_type_name(value)}")
        return []
    out: list[str] = []
    for idx, item in enumerate(value):
        if not isinstance(item, str):
            problems.append(f"{where}[{idx}]: {_show(item)} is not a string")
        elif item not in out:
            out.append(item)
    return out


def _check_vocabulary(values: list[str], known: set[str], what: str, where: str, problems: list[str]) -> None:
    for value in sorted(set(values) - known):
        hint = difflib.get_close_matches(value, sorted(known), n=3)
        problems.append(f"Unknown {what} in {where}: {_show(value)} (closest: {hint})")


def _check_overrides(value: Any, where: str, problems: list[str]) -> None:
    """A mapping of domain to risk appetite (absent or null is allowed)."""
    if value is None:
        return
    if not isinstance(value, dict):
        problems.append(f"{where} must be a mapping of domain to risk appetite, not {_type_name(value)}")
        return
    for domain, appetite in value.items():
        if domain not in DOMAINS:
            problems.append(f"{where}: unknown domain {_show(domain)}; expected one of {list(DOMAINS)}")
        if appetite not in APPETITES:
            label = domain if domain in DOMAINS else _show(domain)
            problems.append(f"{where}.{label}: unknown appetite {_show(appetite)}")


def _check_nexus(value: Any, aliases: dict[str, str], where: str, problems: list[str], notices: list[str]) -> dict[str, list[str]] | None:
    """A mapping of nexus kind to a list of codes; None when absent or null."""
    if value is None:
        return None
    nexus: dict[str, list[str]] = {}
    if not isinstance(value, dict):
        problems.append(f"{where} must be a mapping of nexus kind to codes, not {_type_name(value)}")
        return nexus
    for kind, codes in value.items():
        if kind not in NEXUS_KINDS:
            problems.append(f"{where}: unknown nexus kind {_show(kind)}; expected one of {list(NEXUS_KINDS)}")
            continue
        if not isinstance(codes, list):
            problems.append(f"{where}.{kind} must be a list of ISO 3166 codes, not {_type_name(codes)}")
            continue
        normalized: list[str] = []
        for code in codes:
            norm = _normalize_code(code, aliases, f"{where}.{kind}", problems, notices)
            if norm and norm not in normalized:
                normalized.append(norm)
        nexus[kind] = normalized
    return nexus


def _check_flows(value: Any, aliases: dict[str, str], where: str, problems: list[str], notices: list[str]) -> list[dict[str, str]]:
    """A list of {from, to} data flows (absent or null gives an empty list)."""
    flows: list[dict[str, str]] = []
    if value is None:
        return flows
    if not isinstance(value, list):
        problems.append(f"{where} must be a list of mappings with 'from' and 'to', not {_type_name(value)}")
        return flows
    for idx, flow in enumerate(value):
        if not isinstance(flow, dict):
            problems.append(f"{where}[{idx}] must be a mapping with 'from' and 'to'")
            continue
        src = _normalize_code(flow.get("from"), aliases, f"{where}[{idx}].from", problems, notices)
        dst = _normalize_code(flow.get("to"), aliases, f"{where}[{idx}].to", problems, notices)
        if src and dst:
            flows.append({"from": src, "to": dst})
    return flows


def _check_context(graph: Graph, context: Any) -> tuple[list[str], list[str], dict[str, Any]]:
    """Validate vocabulary, types and values; return (problems, notices, normalized context fields).

    An optional field given as null counts as not given. Any other value of the wrong type is a problem.
    """
    problems: list[str] = []
    notices: list[str] = []
    normalized: dict[str, Any] = {
        "jurisdictions": [],
        "nexus": None,
        "data_flows": [],
        "metrics": {},
        "triggers": [],
        "actor_roles": [],
        "ai_risk_tier": None,
        "as_of": None,
    }
    if not isinstance(context, dict):
        problems.append(f"context must be a mapping, not {_type_name(context)}")
        return problems, notices, normalized
    aliases = _alias_map(graph.hierarchy)

    raw_jurisdictions = context.get("jurisdictions")
    if not isinstance(raw_jurisdictions, list) or not raw_jurisdictions:
        problems.append("context.jurisdictions must list at least one ISO 3166 code")
    else:
        for code in raw_jurisdictions:
            norm = _normalize_code(code, aliases, "context.jurisdictions", problems, notices)
            if norm and norm not in normalized["jurisdictions"]:
                normalized["jurisdictions"].append(norm)

    normalized["nexus"] = _check_nexus(context.get("jurisdiction_nexus"), aliases, "context.jurisdiction_nexus", problems, notices)
    normalized["data_flows"] = _check_flows(context.get("data_flows"), aliases, "context.data_flows", problems, notices)

    normalized["triggers"] = _string_list(context.get("triggers"), "context.triggers", problems)
    _check_vocabulary(normalized["triggers"], graph.triggers, "trigger", "context.triggers", problems)
    normalized["actor_roles"] = _string_list(context.get("actor_roles"), "context.actor_roles", problems)
    if graph.actor_roles:
        _check_vocabulary(normalized["actor_roles"], graph.actor_roles, "actor role", "context.actor_roles", problems)

    raw_metrics = context.get("metrics")
    if raw_metrics is not None and not isinstance(raw_metrics, dict):
        problems.append(f"context.metrics must be a mapping of metric id to number, not {_type_name(raw_metrics)}")
    for metric, value in (raw_metrics if isinstance(raw_metrics, dict) else {}).items():
        if not isinstance(metric, str):
            problems.append(f"context.metrics: the key {_show(metric)} is not a metric id")
        elif metric not in graph.metrics:
            hint = difflib.get_close_matches(metric, sorted(graph.metrics), n=3)
            problems.append(f"Unknown metric in context.metrics: {_show(metric)} (closest: {hint})")
        elif not is_finite_number(value):
            problems.append(f"context.metrics.{metric}: {_show(value)} is not a finite number; omit the metric if it is unknown")
        elif graph.metrics[metric].get("minimum") is not None and value < graph.metrics[metric]["minimum"]:
            problems.append(f"context.metrics.{metric}: {value!r} is below the minimum {graph.metrics[metric]['minimum']}")
        else:
            normalized["metrics"][metric] = value

    appetite = context.get("risk_appetite")
    if appetite is not None and appetite not in APPETITES:
        problems.append(f"Unknown risk_appetite {_show(appetite)}; expected one of {list(APPETITES)}")
    _check_overrides(context.get("domain_overrides"), "context.domain_overrides", problems)

    tier = context.get("ai_risk_tier")
    if tier is not None and tier not in AI_RISK_TIERS:
        problems.append(f"Unknown ai_risk_tier {_show(tier)}; expected one of {list(AI_RISK_TIERS)}")
    normalized["ai_risk_tier"] = tier

    raw_date = context.get("as_of_date")
    if raw_date is not None:
        normalized["as_of"] = parse_iso_date(raw_date)
        if normalized["as_of"] is None:
            problems.append(f"Invalid as_of_date {_show(raw_date)}; expected a string YYYY-MM-DD")

    return problems, notices, normalized


def _mappings(value: Any, where: str, problems: list[str]) -> list[dict[str, Any]]:
    """The mapping items of an optional list field (absent or null gives an empty list)."""
    if value is None:
        return []
    if not isinstance(value, list):
        problems.append(f"{where} must be a list, not {_type_name(value)}")
        return []
    items: list[dict[str, Any]] = []
    for idx, item in enumerate(value):
        if isinstance(item, dict):
            items.append(item)
        else:
            problems.append(f"{where}[{idx}] must be a mapping, not {_type_name(item)}")
    return items


def _check_overlay(graph: Graph, overlay: Any, problems: list[str]) -> None:
    """Type checks for every overlay field the engine reads (the overlay schema checks the rest)."""
    if overlay is None:
        return
    if not isinstance(overlay, dict):
        problems.append(f"overlay must be a mapping (an organization overlay), not {_type_name(overlay)}")
        return
    appetite = overlay.get("default_risk_appetite")
    if appetite is not None and appetite not in APPETITES:
        problems.append(f"overlay.default_risk_appetite: unknown appetite {_show(appetite)}; expected one of {list(APPETITES)}")
    _check_overrides(overlay.get("domain_overrides"), "overlay.domain_overrides", problems)
    ignored: list[str] = []  # alias notices are added where the overlay's codes are used
    for idx, system in enumerate(_mappings(overlay.get("systems"), "overlay.systems", problems)):
        where = f"overlay.systems[{idx}]"
        if not isinstance(system.get("system_id"), str):
            problems.append(f"{where}.system_id must be a string")
        roles = system.get("actor_roles")
        if not isinstance(roles, list) or not all(isinstance(role, str) for role in roles):
            problems.append(f"{where}.actor_roles must be a list of actor roles")
        elif graph.actor_roles:
            _check_vocabulary(roles, graph.actor_roles, "actor role", f"{where}.actor_roles", problems)
        _check_nexus(system.get("jurisdiction_nexus"), {}, f"{where}.jurisdiction_nexus", problems, ignored)
        tier = system.get("ai_risk_tier")
        if tier is not None and tier not in AI_RISK_TIERS:
            problems.append(f"{where}.ai_risk_tier: unknown AI risk tier {_show(tier)}; expected one of {list(AI_RISK_TIERS)}")
    for idx, flow in enumerate(_mappings(overlay.get("data_flows"), "overlay.data_flows", problems)):
        for key in ("from", "to"):
            _normalize_code(flow.get(key), {}, f"overlay.data_flows[{idx}].{key}", problems, ignored)
    for idx, exc in enumerate(_mappings(overlay.get("approved_exceptions"), "overlay.approved_exceptions", problems)):
        where = f"overlay.approved_exceptions[{idx}]"
        for key in ("principle_id", "control_id", "approved_for_uuid"):
            if not isinstance(exc.get(key), str):
                problems.append(f"{where}.{key} must be a string")
        if parse_iso_date(exc.get("expires_on")) is None:
            problems.append(f"{where}.expires_on must be a date YYYY-MM-DD, not {_show(exc.get('expires_on'))}")


def context_problems(graph: Graph, context: Any) -> list[str]:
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


# Grounding and dates ------------------------------------------------------------------------------


def _relevant_grounding(principle: dict[str, Any], matched_codes: list[str], graph: Graph) -> tuple[list[dict[str, Any]], bool]:
    """The grounding entries relevant to the codes that matched the principle, and whether none was.

    An entry is relevant when its source's jurisdiction is the wildcard, or is in the upward expansion
    of one of the matched codes, or when it implements or recommends a voluntary framework (authority
    `standard` or `best_practice`), whatever its country. When no entry is relevant, every entry is
    returned and the second value is True.
    """
    wildcard = graph.hierarchy.get("wildcard", "GLOBAL")
    scope = expand_jurisdictions(matched_codes, graph.hierarchy)
    relevant: list[dict[str, Any]] = []
    for entry in principle["grounded_in"]:
        source = graph.sources.get(entry["source_id"])
        if source is None:
            continue
        jurisdiction = source.get("jurisdiction")
        voluntary = entry["relation"] in VOLUNTARY_RELATIONS and source.get("authority_level") in VOLUNTARY_AUTHORITY
        if jurisdiction == wildcard or jurisdiction in scope or voluntary:
            relevant.append(entry)
    if relevant:
        return relevant, False
    return list(principle["grounded_in"]), True


def _in_force_entries(relevant: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The entries the in-force check uses: the mandating ones if any, else all of them."""
    mandates = [entry for entry in relevant if entry["relation"] == "mandates"]
    return mandates or relevant


def _entry_effective_date(entry: dict[str, Any], source: dict[str, Any]) -> dt.date:
    """The later of the source's effective_from and the effective_date of every anchor the entry cites.

    An anchor without an effective_date (or missing from the source) uses the source's effective_from.
    """
    effective_from = dt.date.fromisoformat(source["effective_from"])
    anchors = {anchor["anchor_id"]: anchor for anchor in source.get("anchors", [])}
    dates = [effective_from]
    for anchor_id in entry.get("anchor_ids", []):
        anchor_date = anchors.get(anchor_id, {}).get("effective_date")
        dates.append(dt.date.fromisoformat(anchor_date) if anchor_date else effective_from)
    return max(dates)


def _entry_in_force(entry: dict[str, Any], sources: dict[str, dict[str, Any]], as_of: dt.date) -> bool:
    """In force on ``as_of``: an active source status, on or after the entry's effective date, not after the sunset date."""
    source = sources.get(entry["source_id"])
    if not source or source.get("status") not in ACTIVE_SOURCE_STATUSES:
        return False
    if as_of < _entry_effective_date(entry, source):
        return False
    sunset = source.get("sunset_date")
    return not (sunset and as_of > dt.date.fromisoformat(sunset))


def _applies_from(entries: list[dict[str, Any]], sources: dict[str, dict[str, Any]], as_of: dt.date) -> dt.date | None:
    """The earliest date after ``as_of`` on which one of ``entries`` takes effect, or None.

    Only sources that are in force, amended, current or enacted count, and an entry whose source's
    sunset_date falls before the entry's own effective date never takes effect.
    """
    earliest: dt.date | None = None
    for entry in entries:
        source = sources.get(entry["source_id"])
        if not source or source.get("status") not in UPCOMING_SOURCE_STATUSES:
            continue
        entry_date = _entry_effective_date(entry, source)
        sunset = source.get("sunset_date")
        if sunset and dt.date.fromisoformat(sunset) < entry_date:
            continue
        if entry_date > as_of and (earliest is None or entry_date < earliest):
            earliest = entry_date
    return earliest


# Overlay exceptions, nexus and review ------------------------------------------------------------


def _overlay_exceptions(graph: Graph, overlay: dict[str, Any] | None, as_of: dt.date) -> tuple[dict[str, set[str]], list[str]]:
    """Return the exceptions an overlay may legitimately apply, plus warnings for the ones it may not.

    An exception is void when it targets a non-waivable control, when it was approved for a
    different version of the principle (UUID drift), or when it has expired.
    """
    waived: dict[str, set[str]] = {}
    warnings: list[str] = []
    if not overlay:
        return waived, warnings
    for exc in overlay.get("approved_exceptions") or []:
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
) -> tuple[bool, list[str], list[str]]:
    """Return (candidate, missing_nexus_kinds, matched_codes).

    A principle with ``required_nexus: [any]`` is a candidate when any context code falls under its
    jurisdictions. With specific nexus kinds, only codes in those kinds establish the nexus. If they
    do not, but some required kinds were simply not supplied while the context touches the principle's
    jurisdictions, the principle is a candidate whose nexus is undetermined.

    ``matched_codes`` are the context codes that made it a candidate, in context order: the codes that
    fall under the principle's jurisdictions among all context codes (``any``), among the supplied
    codes of the required kinds, or, when the nexus is undetermined, among all context codes.
    """
    jurisdictions = app["jurisdictions"]

    def under(codes: list[str]) -> list[str]:
        return [code for code in dict.fromkeys(codes) if jurisdiction_matches(jurisdictions, [code], hierarchy)]

    required = app.get("required_nexus", ["any"])
    if "any" in required:
        matched = under(all_context_jurs)
        return bool(matched), [], matched
    supplied = nexus or {}
    matched = under([code for kind in required for code in supplied.get(kind, [])])
    if matched:
        return True, [], matched
    absent = [kind for kind in required if kind not in supplied]
    touching = under(all_context_jurs)
    if absent and touching:
        return True, absent, touching
    return False, [], []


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


def review_status(principle: dict[str, Any]) -> dict[str, Any]:
    """A principle's maturity, review method and AI assistance; ``verified`` only for a stable, qualified-reviewed record."""
    review = principle.get("review") or {}
    maturity = principle.get("maturity", "community")
    return {
        "maturity": maturity,
        "review_method": review.get("method"),
        "ai_assisted": (principle.get("provenance") or {}).get("ai_assisted"),
        "verified": maturity == "stable" and review.get("method") == "qualified_review",
    }


# Kept for callers written against the earlier private name (src/open_lgrc/mcp_server.py imports it).
_review_status = review_status


# Evaluation -------------------------------------------------------------------------------------


def evaluate(
    graph: Graph,
    context: dict[str, Any],
    overlay: dict[str, Any] | None = None,
    system_id: str | None = None,
    default_as_of: dt.date | None = None,
) -> dict[str, Any]:
    """Evaluate one context against the graph.

    Raises :class:`ContextError`, and no other exception, when the context, the overlay or the
    system_id cannot be read or evaluated safely; the error lists every problem found.
    """
    problems, jurisdiction_notices, norm = _check_context(graph, context)
    _check_overlay(graph, overlay, problems)
    if system_id is not None and not isinstance(system_id, str):
        problems.append(f"system_id must be a string, not {_type_name(system_id)}")
        system_id = None
    if system_id and not overlay:
        problems.append(f"system_id {_show(system_id)} was given without an overlay to resolve it")
    as_of = norm["as_of"] or default_as_of or dt.date.today()

    roles = set(norm["actor_roles"])
    nexus = norm["nexus"]
    ai_tier = norm["ai_risk_tier"]
    if overlay and system_id and isinstance(overlay, dict):
        systems = overlay.get("systems") if isinstance(overlay.get("systems"), list) else []
        system = next((s for s in systems if isinstance(s, dict) and s.get("system_id") == system_id), None)
        if system is None:
            known = [s["system_id"] for s in systems if isinstance(s, dict) and isinstance(s.get("system_id"), str)]
            problems.append(f"system_id {_show(system_id)} not found in the overlay (known: {known})")
        elif not problems:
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
            for flow in overlay.get("data_flows") or []
        ]
    waived_by_overlay, exception_warnings = _overlay_exceptions(graph, overlay, as_of)
    triggers = set(norm["triggers"])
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
    upcoming: dict[str, dict[str, Any]] = {}
    cited: dict[str, list[dict[str, Any]]] = {}
    required: set[str] = set()
    waived: set[str] = set()
    sources_used: set[str] = set()

    for pid, principle in sorted(graph.principles.items()):
        if principle.get("status", "active") != "active":
            continue
        app = principle["applicability"]

        candidate, missing_nexus, matched_codes = _nexus_status(app, nexus, all_context_jurs, hierarchy)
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

        state, missing_metrics = eval_applicability(app, triggers, metrics)
        if state == FALSE:
            continue

        relevant, fell_back = _relevant_grounding(principle, matched_codes, graph)
        if fell_back:
            jurisdiction_notices.append(
                f"principle {pid}: none of its sources is scoped to {', '.join(matched_codes)}; "
                "its in-force check and citations use all of its sources"
            )
        check_entries = _in_force_entries(relevant)
        if not any(_entry_in_force(entry, graph.sources, as_of) for entry in check_entries):
            applies_from = _applies_from(check_entries, graph.sources, as_of)
            if applies_from is not None:
                upcoming[pid] = {
                    "principle_id": pid,
                    "applies_from": applies_from,
                    "needs_more_information": bool(missing_nexus) or state == UNKNOWN,
                }
            continue

        if missing_nexus or state == UNKNOWN:
            if missing_nexus:
                unknown_nexus[pid] = missing_nexus
            if state == UNKNOWN:
                unknown_thresholds[pid] = missing_metrics
            continue

        matched.append(pid)
        cited[pid] = relevant
        control_ids = set(principle_controls(principle))
        principle_waived = control_ids & waived_by_overlay.get(pid, set())
        waived |= principle_waived
        required |= control_ids - principle_waived
        for entry in relevant:
            sources_used.add(entry["source_id"])

    matched_set = set(matched)
    undetermined_set = set(unknown_thresholds) | set(unknown_nexus)
    upcoming_set = set(upcoming)
    conflicts_out: list[dict[str, Any]] = []
    potential_conflicts: list[str] = []
    upcoming_conflicts: list[dict[str, str]] = []
    modes: list[str] = []
    escalation_reasons: list[str] = []
    for pid in matched:
        if graph.principles[pid]["rule"].get("escalate_when_applicable") is True:
            escalation_reasons.append(f"principle {pid}: a person must decide whenever it applies")

    for cid, conflict in sorted(graph.conflicts.items()):
        tension = set(conflict["principles_in_tension"])
        if conflict.get("when_triggers") and not eval_condition_block(conflict["when_triggers"], triggers):
            continue
        if not tension <= matched_set:
            if tension <= matched_set | undetermined_set:
                potential_conflicts.append(cid)
            elif tension <= matched_set | upcoming_set:
                # Every member is matched or upcoming and at least one is upcoming: the conflict starts
                # when its last upcoming member applies. It is not resolved and never escalates.
                latest = max(upcoming[pid]["applies_from"] for pid in tension & upcoming_set)
                upcoming_conflicts.append({"conflict_id": cid, "applies_from": latest.isoformat()})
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
                escalation_reasons.append(f"conflict {cid}: path {path['path_id']} holds the activity until a person decides")
            if strategy == "first_match":
                break

        for entry in conflict.get("grounded_in", []):
            sources_used.add(entry["source_id"])

        # Fail closed: an active conflict that no resolution path handles always goes to a person,
        # and so does every active conflict under a conservative effective appetite.
        if not selected:
            escalation_reasons.append(f"conflict {cid}: no resolution path matches this context")
        elif effective == "conservative":
            escalation_reasons.append(f"conflict {cid}: the effective risk appetite is conservative")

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
        for entry in cited[pid]:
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

    reviewed_ids = sorted(matched_set | undetermined_set | upcoming_set)
    return {
        "graph_schema_version": SCHEMA_VERSION,
        "graph_digest": graph.digest,
        "evaluated_as_of_date": as_of.isoformat(),
        "matched_principles": matched,
        "principle_uuids": {pid: graph.principles[pid].get("uuid") for pid in matched},
        "principle_review": {pid: review_status(graph.principles[pid]) for pid in reviewed_ids},
        "unknown_threshold_principles": [{"principle_id": pid, "missing_metrics": missing} for pid, missing in sorted(unknown_thresholds.items())],
        "unknown_nexus_principles": [{"principle_id": pid, "missing_nexus": missing} for pid, missing in sorted(unknown_nexus.items())],
        "needs_more_information": bool(unknown_thresholds or unknown_nexus),
        "upcoming_principles": [
            {
                "principle_id": pid,
                "applies_from": upcoming[pid]["applies_from"].isoformat(),
                "needs_more_information": upcoming[pid]["needs_more_information"],
            }
            for pid in sorted(upcoming)
        ],
        "matched_conflicts": conflicts_out,
        "potential_conflicts": potential_conflicts,
        "upcoming_conflicts": upcoming_conflicts,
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
        "escalation_required": bool(escalation_reasons),
        "escalation_reasons": escalation_reasons,
    }
