"""Jurisdiction hierarchy: ISO 3166 codes, subdivisions (DE-BY -> DE), blocs (EU, EEA) and aliases (UK -> GB)."""

from __future__ import annotations

from typing import Any

from .constants import SUBDIVISION_CODE_RE

# ``federal_prefixes`` is still part of the taxonomy format, but matching no longer needs it: every
# ISO 3166-2 subdivision rolls up to its country.
EMPTY_HIERARCHY: dict[str, Any] = {"wildcard": "GLOBAL", "blocs": {}, "federal_prefixes": []}


def parent_country(code: str) -> str | None:
    """The country an ISO 3166-2 subdivision code belongs to (DE-BY -> DE), or None for any other code."""
    match = SUBDIVISION_CODE_RE.fullmatch(code) if isinstance(code, str) else None
    return match.group(1) if match else None


def normalize_alias(code: str, aliases: dict[str, str]) -> str:
    """Map an alias to its ISO 3166-1 code: UK -> GB, EL -> GR, and UK-SCT -> GB-SCT for a subdivision."""
    if code in aliases:
        return aliases[code]
    country = parent_country(code)
    if country is not None and country in aliases:
        return f"{aliases[country]}{code[len(country) :]}"
    return code


def expand_jurisdictions(codes: list[str], hierarchy: dict[str, Any]) -> set[str]:
    """Expand codes upward to the countries, blocs and wildcard that contain them.

    DE -> {DE, EU, EEA, GLOBAL}; NO -> {NO, EEA, GLOBAL}; EU -> {EU, EEA, GLOBAL} because every EU
    member state is also an EEA state. An ISO 3166-2 subdivision rolls up to its country and from
    there to the country's blocs, for every country: DE-BY -> {DE-BY, DE, EU, EEA, GLOBAL};
    US-CA -> {US-CA, US, GLOBAL}. Nothing expands downward: US does not include US-CA.
    """
    blocs: dict[str, list[str]] = hierarchy.get("blocs", {}) or {}
    wildcard: str = hierarchy.get("wildcard", "GLOBAL")

    expanded: set[str] = set()
    for code in codes:
        for level in (code, parent_country(code)):
            if level is None:
                continue
            expanded.add(level)
            if level in blocs:
                members = set(blocs[level])
                for bloc_name, bloc_members in blocs.items():
                    if members.issubset(set(bloc_members)):
                        expanded.add(bloc_name)
            for bloc_name, bloc_members in blocs.items():
                if level in bloc_members:
                    expanded.add(bloc_name)
    expanded.add(wildcard)
    return expanded


def jurisdiction_covered_by_source(target: str, source_jurisdictions: set[str], hierarchy: dict[str, Any]) -> bool:
    """True when at least one source jurisdiction covers ``target`` (directly, by country, by bloc, or GLOBAL)."""
    wildcard = hierarchy.get("wildcard", "GLOBAL")
    if wildcard in source_jurisdictions or target in source_jurisdictions:
        return True
    return bool(expand_jurisdictions([target], hierarchy) & source_jurisdictions)


def jurisdiction_matches(rule_jurisdictions: list[str], context_jurisdictions: list[str], hierarchy: dict[str, Any]) -> bool:
    """True when a rule scoped to ``rule_jurisdictions`` applies to a context in ``context_jurisdictions``.

    A context code matches a rule scoped to the code itself, to its country (for a subdivision), to a
    bloc that contains either, or to the wildcard. A country code does not match a rule scoped only to
    one of its subdivisions.
    """
    if not context_jurisdictions:
        return False
    wildcard = hierarchy.get("wildcard", "GLOBAL")
    if wildcard in rule_jurisdictions:
        return True
    expanded_ctx = expand_jurisdictions(context_jurisdictions, hierarchy)
    blocs: dict[str, list[str]] = hierarchy.get("blocs", {}) or {}
    for rule_jur in rule_jurisdictions:
        if rule_jur in expanded_ctx:
            return True
        if rule_jur in blocs and any(code in blocs[rule_jur] for code in context_jurisdictions):
            return True
    return False
