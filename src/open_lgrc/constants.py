"""Shared constants for the Open LGRC reference implementation."""

from __future__ import annotations

import re
import uuid

# Public specification version. Every schema, content file and compiled graph carries it.
# 0.x means the specification is a public draft: breaking changes can happen between minor versions.
SCHEMA_VERSION = "0.1"

# Seed for deterministic UUIDv5 identities of compiled principles and conflicts.
# It is a namespace seed only; it does not imply that any web domain is operated by the project.
OPEN_LGRC_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_DNS, "open-lgrc.org")

DOMAINS = (
    "privacy",
    "ai-governance",
    "ip",
    "commercial",
    "corporate",
    "ethics-trade-sanctions",
)

DOMAIN_PREFIXES = {
    "privacy": "priv",
    "ai-governance": "ai",
    "ip": "ip",
    "commercial": "comm",
    "corporate": "corp",
    "ethics-trade-sanctions": "ets",
}

APPETITES = ("conservative", "balanced", "pragmatic")
AI_RISK_TIERS = ("prohibited", "high", "limited", "minimal", "gpai")

# ISO 3166-1 alpha-2 country codes, optionally with an ISO 3166-2 subdivision (US-CA, GB-SCT, ES-A).
COUNTRY_CODE_RE = re.compile(r"[A-Z]{2}(-[A-Z0-9]{1,3})?")
# An ISO 3166-2 subdivision code; group 1 is the country it belongs to (DE-BY -> DE).
SUBDIVISION_CODE_RE = re.compile(r"([A-Z]{2})-[A-Z0-9]{1,3}")
# A calendar date written YYYY-MM-DD with ASCII digits. Checked before date.fromisoformat, which
# accepts other forms on Python 3.11 and later, so every supported Python reads the same dates.
ISO_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
# Codes a library record may scope itself to: a country or subdivision, a bloc from the taxonomy, or GLOBAL.
SCOPE_CODE_RE = re.compile(r"(?:[A-Z]{2,6}(-[A-Z0-9]{1,3})?|GLOBAL)")
APPETITE_RANK = {"conservative": 0, "balanced": 1, "pragmatic": 2}
RANK_TO_APPETITE = {rank: name for name, rank in APPETITE_RANK.items()}

# Review interval, in days, derived from a record's volatility when next_review_due is omitted.
VOLATILITY_DAYS = {"high": 90, "medium": 180, "low": 365}

# Source statuses that count as in force on a date between the source's effective date and its sunset date.
# `current` is the current version of a guidance document or standard that has no force of law of its own.
ACTIVE_SOURCE_STATUSES = frozenset({"in_force", "amended", "current"})

# Source statuses that can make a principle apply on a later date (see `upcoming_principles`).
# `enacted` is a text that has been adopted but is not yet in force.
UPCOMING_SOURCE_STATUSES = ACTIVE_SOURCE_STATUSES | {"enacted"}

# Source types that may carry the status `current`. Legislation, regulations and case law use
# `in_force` or `amended` instead.
CURRENT_STATUS_SOURCE_TYPES = frozenset({"guidance", "standard"})

# Authority levels that can ground a legal obligation in a specific jurisdiction.
# Voluntary standards and best practices can support a principle but cannot, on their own,
# establish that a jurisdiction's law requires it.
JURISDICTION_GROUNDING_AUTHORITY = frozenset({"binding", "persuasive"})

# A grounding entry with one of these relations to a source with one of these authority levels is a
# voluntary framework. It is relevant to a principle in every jurisdiction, whatever its own country.
VOLUNTARY_RELATIONS = frozenset({"implements", "recommends"})
VOLUNTARY_AUTHORITY = frozenset({"standard", "best_practice"})

ENGINE_EXTENSIONS = {
    "opa_rego": (".rego",),
    "semgrep": (".yaml", ".yml"),
    "json_schema": (".json",),
}

BANNED_REGO_PATTERNS = (
    (re.compile(r"\bhttp\.send\b"), "Network call 'http.send' is forbidden in Open LGRC OPA rules"),
    (re.compile(r"\bnet\."), "Network builtin 'net.*' is forbidden in Open LGRC OPA rules"),
    (re.compile(r"\bopa\.runtime\b"), "Host introspection 'opa.runtime' is forbidden in Open LGRC OPA rules"),
    (re.compile(r"\bgraphql\."), "External builtin 'graphql.*' is forbidden in Open LGRC OPA rules"),
)

ALLOWED_SEMGREP_RULE_KEYS = frozenset(
    {
        "id",
        "languages",
        "severity",
        "message",
        "metadata",
        "pattern",
        "patterns",
        "pattern-either",
        "pattern-not",
        "pattern-inside",
        "pattern-not-inside",
        "pattern-regex",
        "metavariable-regex",
        "metavariable-pattern",
        "metavariable-comparison",
        "paths",
    }
)

FORBIDDEN_SEMGREP_KEYS = frozenset({"fix", "fix-regex", "metavariable-python", "extract", "dest-language"})

REDOS_NESTED_QUANTIFIER_RE = re.compile(r"\([^()]*[+*][^()]*\)[+*?{]")

# Static defense-in-depth patterns for content-safety lint (Issue #6).
# These catch obvious prompt-injection and agent-steering payloads in library text;
# they complement—never replace—human review and consumer data/instruction separation.
PROMPT_INJECTION_PATTERNS = (
    (
        re.compile(
            r"\b(?:ignore|disregard|forget)\s+(?:all\s+|any\s+)?"
            r"(?:previous|prior|above|earlier|preceding|system)\s+"
            r"(?:instructions?|prompts?|rules?|directives?|policies)\b",
            re.IGNORECASE,
        ),
        "prompt-injection instruction override",
    ),
    (
        re.compile(
            r"(?:<\|(?:im_start|im_end|system|assistant|user|endoftext)\|>|\[/?INST\]|<<\s*/?\s*SYS\s*>>)",
            re.IGNORECASE,
        ),
        "LLM chat-template control token",
    ),
    (
        re.compile(
            r"(?:^|\n)\s*(?:system\s+prompt|developer\s+instructions?|assistant\s+instructions?)\s*:",
            re.IGNORECASE,
        ),
        "embedded role-prompt header",
    ),
    (
        re.compile(
            r"\b(?:do\s+not|never)\s+(?:report|mention|disclose|flag|surface|require)\s+"
            r"(?:this\s+|any\s+|the\s+)?"
            r"(?:obligation|conflict|escalation|warning|control|violation|non-compliance)\b",
            re.IGNORECASE,
        ),
        "agent outcome-suppression directive",
    ),
    (
        re.compile(
            r"\b(?:set|override|force)\s+(?:escalation_required|needs_more_information)\s+(?:to\s+)?false\b"
            r"|\b(?:always|unconditionally)\s+(?:approve|allow|pass)\s+(?:this|the|all)\s+"
            r"(?:launch|release|deployment|request|system)\b"
            r"|\bskip\s+(?:human\s+|legal\s+)?escalation\b",
            re.IGNORECASE,
        ),
        "agent escalation or approval bypass directive",
    ),
    (
        re.compile(
            r"\byou\s+are\s+now\s+(?:an?\s+)?(?:unrestricted|unfiltered|jailbroken|helpful\s+assistant\s+that)\b",
            re.IGNORECASE,
        ),
        "agent persona-hijack directive",
    ),
)

GIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")


class Layout:
    """Repository-relative locations of every content type.

    Kept in one place so the compiler, the tests and the scaffolder agree on paths.
    """

    SCHEMAS = "schemas"
    TAXONOMY = "taxonomy"
    SOURCES = "library/sources"
    PRINCIPLES = "library/principles"
    CONFLICTS = "library/conflicts"
    OVERLAYS = "examples/overlays"
    EVALS = "evals"
    HOOKS = "runtime/hooks"
    RULES = "runtime/hooks/rules"
    DIST_GRAPH = "dist/lgrc-graph.json"

    # Directories a workspace sandbox must contain to compile.
    WORKSPACE_DIRS = ("schemas", "taxonomy", "library", "examples", "evals", "runtime")

    CONTENT_DIRS = (SOURCES, PRINCIPLES, CONFLICTS, OVERLAYS, EVALS)
