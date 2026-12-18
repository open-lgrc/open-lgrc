"""Jurisdiction hierarchy: ISO 3166 codes, blocs (EU, EEA) and federal prefixes (US-CA -> US)."""

from __future__ import annotations

from typing import Any

EMPTY_HIERARCHY: dict[str, Any] = {"wildcard": "GLOBAL", "blocs": {}, "federal_prefixes": []}


def expand_jurisdictions(codes: list[str], hierarchy: dict[str, Any]) -> set[str]:
    """Expand codes upward to the blocs and federations that contain them.

    DE -> {DE, EU, EEA, GLOBAL}; NO -> {NO, EEA, GLOBAL}; US-CA -> {US-CA, US, GLOBAL};
    EU -> {EU, EEA, GLOBAL} because every EU member state is also an EEA state.
    """
    blocs: dict[str, list[str]] = hierarchy.get("blocs", {})
    federal_prefixes: list[str] = hierarchy.get("federal_prefixes", [])
    wildcard: str = hierarchy.get("wildcard", "GLOBAL")

    expanded: set[str] = set()
    for code in codes:
        expanded.add(code)
        if code in blocs:
            members = set(blocs[code])
            for bloc_name, bloc_members in blocs.items():
                if members.issubset(set(bloc_members)):
                    expanded.add(bloc_name)
        for bloc_name, bloc_members in blocs.items():
            if code in bloc_members:
                expanded.add(bloc_name)
        for prefix in federal_prefixes:
            if code.startswith(f"{prefix}-"):
                expanded.add(prefix)
    expanded.add(wildcard)
    return expanded


def jurisdiction_covered_by_source(target: str, source_jurisdictions: set[str], hierarchy: dict[str, Any]) -> bool:
    """True when at least one source jurisdiction covers ``target`` (directly, by bloc, or GLOBAL)."""
    wildcard = hierarchy.get("wildcard", "GLOBAL")
    if wildcard in source_jurisdictions or target in source_jurisdictions:
        return True
    return bool(expand_jurisdictions([target], hierarchy) & source_jurisdictions)


def jurisdiction_matches(rule_jurisdictions: list[str], context_jurisdictions: list[str], hierarchy: dict[str, Any]) -> bool:
    """True when a rule scoped to ``rule_jurisdictions`` applies to a context in ``context_jurisdictions``."""
    if not context_jurisdictions:
        return False
    wildcard = hierarchy.get("wildcard", "GLOBAL")
    if wildcard in rule_jurisdictions:
        return True
    expanded_ctx = expand_jurisdictions(context_jurisdictions, hierarchy)
    blocs: dict[str, list[str]] = hierarchy.get("blocs", {})
    for rule_jur in rule_jurisdictions:
        if rule_jur in expanded_ctx:
            return True
        if rule_jur in blocs and any(code in blocs[rule_jur] for code in context_jurisdictions):
            return True
    return False
