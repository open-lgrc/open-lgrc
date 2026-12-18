"""MCP server exposing the Open LGRC engine to AI agents.

``lgrc mcp --graph dist/lgrc-graph.json [--overlay org-overlay.yaml]`` serves one compiled graph over
stdio. Its six tools and the ``lgrc://about`` resource are read-only and deterministic: they use only
what was loaded at start-up, never the network, and the only clock they consult supplies the
evaluation date when a context omits ``as_of_date``.

The tool logic lives in :class:`LgrcTools`, which does not depend on the MCP SDK. The core package
therefore works without the ``mcp`` extra, and the tools can be called and tested directly.
:func:`build_server` adapts them to the SDK (``mcp>=2.3,<3``), which is imported only there.
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import difflib
import hashlib
import json
import re
import sys
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Annotated, Any

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import SchemaError, ValidationError

from . import __version__
from .compiler import validate_schema
from .constants import APPETITE_RANK, APPETITES, DOMAINS, SCHEMA_VERSION, Layout
from .engine import ContextError, Graph, evaluate
from .io import DuplicateKeyError, load_json, load_yaml
from .jurisdictions import jurisdiction_matches

DISCLAIMER = "Informational only, not legal advice. Verify against the cited official texts."
ABOUT_URI = "lgrc://about"
TOOL_NAMES = (
    "lgrc_vocabulary",
    "lgrc_evaluate_context",
    "lgrc_get_principle",
    "lgrc_get_source",
    "lgrc_check_conflict",
    "lgrc_list_principles",
)
SCHEMA_NAMES = ("mcp-query.schema.json", "principle.schema.json", "overlay.schema.json")
# The appetite the engine assumes when a context gives no risk_appetite (see engine.evaluate).
DEFAULT_RISK_APPETITE = "balanced"

INSTRUCTIONS = (
    "Open LGRC serves a source-grounded knowledge graph of legal, governance, risk and compliance obligations and a "
    "deterministic evaluation engine. Workflow: (1) call lgrc_vocabulary and map the situation to exact trigger, metric, "
    "actor-role and jurisdiction ids; (2) call lgrc_evaluate_context; (3) explain the answer with lgrc_get_principle, "
    "lgrc_get_source and lgrc_check_conflict, citing the official texts. Do not invent ids or fill gaps with assumptions: "
    "report undetermined principles and missing data. When escalation_required is true, a qualified person must review the "
    "matter before anyone acts on it. Quote graph_digest so the answer can be replayed. " + DISCLAIMER
)

VOCABULARY_DESCRIPTION = (
    "List the exact ids the engine accepts: triggers (with description, synonyms, positive examples and exclusions), "
    "metrics (with unit), actor roles, jurisdiction blocs and federal prefixes, risk appetites, AI risk tiers, domains, "
    "the systems of the loaded organization overlay, and the JSON schema of the evaluation context. Call it first and map "
    "the situation to these ids: unknown ids are rejected, never guessed."
)
EVALUATE_DESCRIPTION = (
    "Evaluate a situation against the compiled graph. Returns the matched principles, principles left undetermined by a "
    "missing metric, conflicts with the resolution path the engine selected, required and waived controls, citations and "
    "escalation_required. The context must match this tool's input schema and use ids from lgrc_vocabulary; invalid input "
    "returns an error that lists every problem with suggestions, never a partial answer. Give context.as_of_date for a "
    "reproducible answer (otherwise the server's current date is used). system_id selects a system of the organization "
    "overlay loaded at start-up; that system's actor roles, jurisdiction nexus and AI risk tier replace the context's."
)
GET_PRINCIPLE_DESCRIPTION = (
    "Return one principle: the rule (deontic modality, summary, non-negotiables, interpretations by risk appetite), "
    "applicability, controls with their waivable flag, risk profile, maturity and review status, content-derived uuid, and "
    "citations resolved to the source title, reference, official URL, authority level and whether the cited text is "
    "authoritative or a translation."
)
GET_SOURCE_DESCRIPTION = (
    "Return one source card: issuer, jurisdiction, type and authority level, official URL and language versions "
    "(authoritative or translation), effective and phased dates, anchors, status, watch feed and verification method, plus "
    "the principles and conflicts that cite it."
)
CHECK_CONFLICT_DESCRIPTION = (
    "Return the recorded conflicts whose principles in tension are all in principle_ids: the tension, the precedence logic "
    "and every resolution path with its conditions, required safeguards, residual risk and fallback. It does not choose a "
    "path: that depends on the context (jurisdictions, effective risk appetite, AI risk tier, triggers), so call "
    "lgrc_evaluate_context to get the path the engine selects."
)
LIST_PRINCIPLES_DESCRIPTION = (
    "List principles (id, title, domain, jurisdictions, deontic modality, maturity, status), optionally filtered by domain "
    "and jurisdiction. The jurisdiction filter matches like the engine: DE also lists principles scoped to EU, EEA or "
    "GLOBAL, and US-CA also lists principles scoped to US."
)
PATH_SELECTION_NOTE = (
    "This tool does not select a resolution path. Path selection depends on the context: the jurisdictions, the effective "
    "risk appetite (the most conservative appetite among the domains in tension), the AI risk tier and the active "
    "triggers. With evaluation_strategy first_match the engine takes the first matching path in ascending priority; with "
    "all_matching it takes every matching path. Call lgrc_evaluate_context to get the selected path."
)


class ToolInputError(Exception):
    """An anticipated tool failure that the caller can correct: invalid input or an unknown id.

    ``problems`` lists every problem found in the request, each with a suggestion where one exists.
    """

    def __init__(self, code: str, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.code = code
        self.problems = list(problems)


class ServerSetupError(ValueError):
    """Raised when the server cannot start safely: unreadable graph, missing schemas or an invalid overlay."""


def _server_today() -> dt.date:
    """Today's date as the CLI computes it; ``SOURCE_DATE_EPOCH`` wins, for reproducible runs."""
    from .cli import _today  # imported here because the CLI imports this module while building its parser

    return _today()


def _normalize(value: str) -> str:
    return re.sub(r"[\s\-]+", "_", value.strip().lower())


def suggest(value: str, vocabulary: Iterable[str], aliases: dict[str, list[str]] | None = None, limit: int = 3) -> list[str]:
    """Return up to ``limit`` known ids close to ``value``.

    Matching ignores case, spaces and hyphens first, then falls back to string similarity. An alias
    (for example a trigger synonym) suggests the ids it stands for, never itself.
    """
    ids = sorted(set(vocabulary))
    targets: dict[str, list[str]] = {name: [name] for name in ids}
    for alias, alias_targets in sorted((aliases or {}).items()):
        targets.setdefault(alias, sorted(alias_targets))
    pool = sorted(targets)
    key = _normalize(value)
    hits = [name for name in pool if _normalize(name) == key]
    hits += difflib.get_close_matches(value, pool, n=limit, cutoff=0.6)
    hits += difflib.get_close_matches(key, pool, n=limit, cutoff=0.6)
    found: list[str] = []
    for hit in hits:
        for target in targets[hit]:
            if target not in found:
                found.append(target)
    return found[:limit]


def _hint(value: str, vocabulary: Iterable[str], where: str, aliases: dict[str, list[str]] | None = None) -> str:
    close = suggest(value, vocabulary, aliases)
    if close:
        return "; did you mean " + " or ".join(repr(item) for item in close) + "?"
    return f"; no close match, see {where} for the full list"


def _json_path(root: str, parts: Iterable[Any]) -> str:
    path = root
    for part in parts:
        path += f"[{part}]" if isinstance(part, int) else f".{part}"
    return path


def cited_text(source: dict[str, Any]) -> dict[str, Any]:
    """Say whether the URL a source is cited by is an authoritative text, a translation or undeclared.

    ``status`` is ``authoritative`` when the cited URL is a language version marked authoritative,
    ``translation`` when it is a version marked not authoritative, and ``not_declared`` when the source
    lists no matching language version (common for voluntary standards).
    """
    url = source.get("canonical_url")
    languages = source.get("languages") or []
    cited = next((lang for lang in languages if lang.get("url") == url), None)
    if cited is None:
        status = "not_declared"
    elif cited.get("is_authoritative"):
        status = "authoritative"
    else:
        status = "translation"
    return {
        "url": url,
        "status": status,
        "language": cited.get("code") if cited else None,
        "authoritative_texts": [{"language": lang.get("code"), "url": lang.get("url")} for lang in languages if lang.get("is_authoritative")],
        "translations": [{"language": lang.get("code"), "url": lang.get("url")} for lang in languages if not lang.get("is_authoritative")],
    }


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise DuplicateKeyError(f"duplicate JSON key {key!r}")
        out[key] = value
    return out


def load_compiled_graph(path: Path) -> tuple[dict[str, Any], str]:
    """Read a compiled graph once and return it with the SHA-256 digest of the bytes read.

    The digest has the same form as :func:`open_lgrc.cli.load_graph`. A graph with duplicate keys,
    another specification version or a missing section is refused rather than served.
    """
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ServerSetupError(f"cannot read the compiled graph {path}: {exc.strerror or exc}") from exc
    try:
        compiled = json.loads(raw, object_pairs_hook=_reject_duplicate_keys)
    except ValueError as exc:  # JSONDecodeError, DuplicateKeyError and UnicodeDecodeError are all ValueErrors
        raise ServerSetupError(f"{path} is not a valid compiled graph: {exc}") from exc
    if not isinstance(compiled, dict):
        raise ServerSetupError(f"{path} is not a compiled graph: expected a JSON object")
    problems: list[str] = []
    if compiled.get("schema_version") != SCHEMA_VERSION:
        declared = compiled.get("schema_version")
        problems.append(f"it declares schema_version {declared!r} but this engine implements {SCHEMA_VERSION!r}; rebuild it with `lgrc build`")
    for section in ("taxonomy", "sources", "principles", "conflicts"):
        if not isinstance(compiled.get(section), dict):
            problems.append(f"its {section!r} section is missing or not an object")
    if problems:
        raise ServerSetupError(f"{path} cannot be served: " + "; ".join(problems))
    return compiled, f"sha256:{hashlib.sha256(raw).hexdigest()}"


def find_schemas_dir(graph_path: Path, explicit: Path | None = None) -> Path:
    """Locate the directory that holds the Open LGRC JSON schemas.

    An explicit directory wins. Otherwise the server looks in the workspace the graph belongs to
    (``<workspace>/dist/lgrc-graph.json`` gives ``<workspace>/schemas``) and then in the source checkout
    this module was loaded from. Wheels do not ship the schemas, so a graph kept outside a workspace
    needs ``--schemas``.
    """
    if explicit is not None:
        missing = [name for name in SCHEMA_NAMES if not (explicit / name).is_file()]
        if missing:
            raise ServerSetupError(f"the schemas directory {explicit} does not contain {', '.join(missing)}")
        return explicit
    candidates = list(dict.fromkeys([graph_path.resolve().parent.parent / Layout.SCHEMAS, Path(__file__).resolve().parents[2] / Layout.SCHEMAS]))
    for candidate in candidates:
        if all((candidate / name).is_file() for name in SCHEMA_NAMES):
            return candidate
    raise ServerSetupError(
        "cannot find the Open LGRC JSON schemas (looked in "
        + ", ".join(str(candidate) for candidate in candidates)
        + "); pass --schemas with the schemas/ directory of the Open LGRC release the graph was built from"
    )


def load_schema(path: Path) -> dict[str, Any]:
    """Load one Open LGRC JSON schema, check that it is valid Draft 2020-12 and of this specification version."""
    try:
        schema = load_json(path)
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise ServerSetupError(f"{path} is not a valid JSON schema: {exc.message}") from exc
    except (OSError, ValueError) as exc:
        raise ServerSetupError(f"cannot load the schema {path}: {exc}") from exc
    schema_id = schema.get("$id", "") if isinstance(schema, dict) else ""
    if not str(schema_id).endswith(f":{SCHEMA_VERSION}"):
        raise ServerSetupError(f"{path} is not an Open LGRC {SCHEMA_VERSION} schema ($id {schema_id!r})")
    return schema


def load_overlay(path: Path, overlay_schema: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Load and validate an organization overlay; return it with the SHA-256 digest of the file.

    The overlay is checked against ``overlay.schema.json`` and must not repeat a ``system_id``. An
    invalid overlay stops the server instead of being applied in part.
    """
    try:
        digest = f"sha256:{hashlib.sha256(path.read_bytes()).hexdigest()}"
        overlay = load_yaml(path)
    except OSError as exc:
        raise ServerSetupError(f"cannot read the overlay {path}: {exc.strerror or exc}") from exc
    except (ValueError, yaml.YAMLError) as exc:  # DuplicateKeyError and UnicodeDecodeError are ValueErrors
        raise ServerSetupError(f"the overlay {path} is not valid YAML: {exc}") from exc
    errors: list[str] = []
    validator = Draft202012Validator(overlay_schema, format_checker=FormatChecker())
    if validate_schema(validator, overlay, path.name, errors):
        system_ids = [system["system_id"] for system in overlay.get("systems", [])]
        for system_id in sorted({sid for sid in system_ids if system_ids.count(sid) > 1}):
            errors.append(f"[{path.name}] duplicate systems.system_id {system_id!r}")
    if errors:
        raise ServerSetupError(f"the overlay {path} is invalid:\n  - " + "\n  - ".join(errors))
    return overlay, digest


def load_tools(
    graph_path: Path,
    overlay_path: Path | None = None,
    schemas_dir: Path | None = None,
    today: Callable[[], dt.date] | None = None,
) -> LgrcTools:
    """Load the graph, the schemas and the optional overlay, and return the tools that serve them.

    Raises :class:`ServerSetupError` when anything cannot be loaded or validated.
    """
    compiled, digest = load_compiled_graph(graph_path)
    schemas = find_schemas_dir(graph_path, schemas_dir)
    mcp_query_schema = load_schema(schemas / "mcp-query.schema.json")
    principle_schema = load_schema(schemas / "principle.schema.json")
    overlay: dict[str, Any] | None = None
    overlay_digest: str | None = None
    if overlay_path is not None:
        overlay, overlay_digest = load_overlay(overlay_path, load_schema(schemas / "overlay.schema.json"))
    return LgrcTools(
        compiled,
        digest,
        mcp_query_schema,
        principle_schema,
        overlay=overlay,
        overlay_digest=overlay_digest,
        today=today or _server_today,
    )


class LgrcTools:
    """Read-only, deterministic implementations of the Open LGRC MCP tools.

    An instance serves one compiled graph and, optionally, one organization overlay. Every tool method
    returns a JSON-serializable dict that carries ``graph_digest``, ``graph_schema_version`` and the
    disclaimer, or raises :class:`ToolInputError` listing every problem in the request. Results are
    deep copies: callers cannot change the loaded graph through them.
    """

    def __init__(
        self,
        compiled: dict[str, Any],
        digest: str,
        mcp_query_schema: dict[str, Any],
        principle_schema: dict[str, Any],
        overlay: dict[str, Any] | None = None,
        overlay_digest: str | None = None,
        today: Callable[[], dt.date] = _server_today,
    ) -> None:
        self.compiled = compiled
        self.graph = Graph.from_compiled(compiled, digest=digest)
        self.overlay = overlay
        self.overlay_digest = overlay_digest
        self.schema_version = compiled.get("schema_version", SCHEMA_VERSION)
        self.reference_date = compiled.get("reference_date")
        self._today = today
        try:
            request = mcp_query_schema["properties"]["request"]["properties"]
            self.context_schema: dict[str, Any] = request["context"]
            self.system_id_schema: dict[str, Any] = request.get("system_id", {"type": "string"})
            self.response_schema: dict[str, Any] = mcp_query_schema["properties"]["response"]
            self.actor_roles: tuple[str, ...] = tuple(principle_schema["$defs"]["actorRole"]["enum"])
        except (KeyError, TypeError) as exc:
            raise ServerSetupError(f"the schemas do not have the expected structure (missing {exc})") from exc
        dialect = mcp_query_schema.get("$schema", "https://json-schema.org/draft/2020-12/schema")
        self._context_validator = Draft202012Validator({"$schema": dialect, **self.context_schema}, format_checker=FormatChecker())
        self._system_id_validator = Draft202012Validator({"$schema": dialect, **self.system_id_schema}, format_checker=FormatChecker())
        context_properties = self.context_schema.get("properties", {})
        self.ai_risk_tiers: tuple[str, ...] = tuple(context_properties.get("ai_risk_tier", {}).get("enum", ()))
        self._jurisdiction_code = re.compile(
            context_properties.get("jurisdictions", {}).get("items", {}).get("pattern", r"^[A-Z]{2}(-[A-Z0-9]{2,4})?$")
        )
        taxonomy = compiled.get("taxonomy", {})
        self._trigger_records: list[dict[str, Any]] = list(taxonomy.get("triggers", []))
        self._metric_records: list[dict[str, Any]] = list(taxonomy.get("metrics", []))
        self._trigger_synonyms: dict[str, list[str]] = {}
        for trigger in self._trigger_records:
            for synonym in trigger.get("synonyms", []):
                self._trigger_synonyms.setdefault(synonym, []).append(trigger["id"])
        self._nexus_dependent = sorted(
            pid
            for pid, principle in self.graph.principles.items()
            if principle.get("status", "active") == "active" and "any" not in principle.get("applicability", {}).get("required_nexus", ["any"])
        )

    # Shared result helpers -------------------------------------------------------------------------

    def _envelope(self, tool: str, payload: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = {
            "tool": tool,
            "graph_digest": self.graph.digest,
            "graph_schema_version": self.schema_version,
            "reference_date": self.reference_date,
            "disclaimer": DISCLAIMER,
        }
        result.update(copy.deepcopy(payload))
        return result

    def error_payload(self, tool: str, error: ToolInputError) -> dict[str, Any]:
        """The result an agent receives when a tool call is refused."""
        return self._envelope(
            tool,
            {
                "error": error.code,
                "problems": error.problems,
                "hint": "Correct every problem listed and call the tool again. No partial answer is given.",
            },
        )

    def _overlay_identity(self) -> dict[str, Any] | None:
        if self.overlay is None:
            return None
        return {
            "org_name": self.overlay.get("org_name"),
            "digest": self.overlay_digest,
            "systems": [system["system_id"] for system in self.overlay.get("systems", [])],
        }

    def _system(self, system_id: str | None) -> dict[str, Any] | None:
        if not system_id or self.overlay is None:
            return None
        return next((system for system in self.overlay.get("systems", []) if system["system_id"] == system_id), None)

    def _require(self, value: Any, table: dict[str, dict[str, Any]], field: str, kind: str, where: str) -> dict[str, Any]:
        if not isinstance(value, str):
            raise ToolInputError("invalid_argument", [f"{field} must be a string"])
        if value not in table:
            raise ToolInputError("unknown_id", [f"{field}: unknown {kind} id {value!r}{_hint(value, table, where)}"])
        return table[value]

    def _citation(self, entry: dict[str, Any]) -> dict[str, Any]:
        """Resolve one ``grounded_in`` entry to the source it cites."""
        citation: dict[str, Any] = {"source_id": entry["source_id"], "relation": entry.get("relation"), "ref": entry.get("ref", "")}
        source = self.graph.sources.get(entry["source_id"])
        if source is None:  # cannot happen in a validated graph; reported rather than hidden
            citation["source_status"] = "missing_from_graph"
            return citation
        anchors = {anchor["anchor_id"]: anchor for anchor in source.get("anchors", [])}
        compiled_status = source.get("_compiled", {})
        citation.update(
            {
                "anchors": [
                    {key: anchors[anchor_id][key] for key in ("anchor_id", "ref", "summary", "effective_date") if key in anchors[anchor_id]}
                    if anchor_id in anchors
                    else {"anchor_id": anchor_id, "status": "missing_from_source"}
                    for anchor_id in entry.get("anchor_ids", [])
                ],
                "source_title": source.get("title"),
                "issuer": source.get("issuer"),
                "jurisdiction": source.get("jurisdiction"),
                "source_type": source.get("type"),
                "authority_level": source.get("authority_level"),
                "source_status": source.get("status"),
                "url": source.get("canonical_url"),
                "cited_text": cited_text(source),
                "verification_method": (source.get("verification") or {}).get("method"),
                "drift_status": compiled_status.get("drift_status"),
                "ttl_status": compiled_status.get("ttl_status"),
            }
        )
        return citation

    # Tools -------------------------------------------------------------------------------------------

    def vocabulary(self) -> dict[str, Any]:
        """Tool ``lgrc_vocabulary``: every id an agent may use, and the context schema."""
        context_properties = self.context_schema.get("properties", {})
        hierarchy = self.graph.hierarchy
        overlay = None
        if self.overlay is not None:
            overlay = {
                "org_name": self.overlay.get("org_name"),
                "digest": self.overlay_digest,
                "systems": [
                    {key: system[key] for key in ("system_id", "name", "actor_roles", "ai_risk_tier") if key in system}
                    for system in self.overlay.get("systems", [])
                ],
                "default_risk_appetite": self.overlay.get("default_risk_appetite"),
                "domain_overrides": self.overlay.get("domain_overrides", {}),
                "note": "The engine does not apply the overlay's default_risk_appetite or domain_overrides by itself. Pass them in "
                "context.risk_appetite and context.domain_overrides when they should apply.",
            }
        return self._envelope(
            "lgrc_vocabulary",
            {
                "triggers": [
                    {key: trigger[key] for key in ("id", "domain", "description", "synonyms", "positive_examples", "excludes") if key in trigger}
                    for trigger in self._trigger_records
                ],
                "metrics": [
                    {key: metric[key] for key in ("id", "domain", "unit", "minimum", "description") if key in metric}
                    for metric in self._metric_records
                ],
                "actor_roles": list(self.actor_roles),
                "jurisdictions": {
                    "code_format": "ISO 3166-1 alpha-2 country code (DE, IL) or ISO 3166-2 subdivision (US-CA)",
                    "wildcard": hierarchy.get("wildcard", "GLOBAL"),
                    "blocs": hierarchy.get("blocs", {}),
                    "federal_prefixes": hierarchy.get("federal_prefixes", []),
                    "matching": "A context code matches principles scoped to the code itself, to a bloc that contains it, to its "
                    "federal prefix (US-CA matches US) and to the wildcard.",
                },
                "nexus_kinds": list(context_properties.get("jurisdiction_nexus", {}).get("properties", {})),
                "risk_appetites": list(APPETITES),
                "default_risk_appetite": DEFAULT_RISK_APPETITE,
                "domains": list(DOMAINS),
                "ai_risk_tiers": list(self.ai_risk_tiers),
                "company_maturity_tiers": list(context_properties.get("company_maturity_tier", {}).get("enum", [])),
                "overlay": overlay,
                "context_schema": self.context_schema,
                "notes": [
                    "Use trigger ids, not synonyms: a synonym is rejected with the id it stands for.",
                    "Unknown triggers, metrics and actor roles are rejected with suggestions; they are never ignored.",
                    "A principle whose threshold metric is missing is reported as undetermined, not as inapplicable.",
                    f"risk_appetite defaults to {DEFAULT_RISK_APPETITE!r}; domain_overrides set another appetite per domain. For a "
                    "conflict the engine uses the most conservative appetite among the domains in tension.",
                    "With system_id, the overlay system's actor roles, jurisdiction nexus and AI risk tier replace the context's.",
                    "company_maturity_tier is accepted for compatibility with eval contexts; the engine does not use it to decide "
                    "applicability. Tier-specific control guidance is in each control's tiers (lgrc_get_principle).",
                ],
            },
        )

    def context_problems(self, context: Any, system_id: Any = None) -> list[str]:
        """Every problem that stops ``context`` (and ``system_id``) from being evaluated; empty when valid."""
        if not isinstance(context, dict):
            return [f"context must be a JSON object, not {type(context).__name__}"]
        schema_errors = sorted(self._context_validator.iter_errors(context), key=lambda e: (_json_path("context", e.absolute_path), e.message))
        problems = [self._schema_problem(error) for error in schema_errors]
        problems.extend(self._vocabulary_problems(context))
        problems.extend(self._system_id_problems(system_id))
        return list(dict.fromkeys(problems))

    @staticmethod
    def _schema_problem(error: ValidationError) -> str:
        where = _json_path("context", error.absolute_path)
        if error.validator == "additionalProperties" and isinstance(error.instance, dict):
            allowed = sorted(error.schema.get("properties", {}))
            unexpected = sorted(set(error.instance) - set(allowed))
            hints = [f"{key!r}{_hint(key, allowed, 'the context schema')}" for key in unexpected]
            return f"{where}: unexpected field(s) " + ", ".join(hints) + f" (allowed: {allowed})"
        return f"{where}: {error.message}"

    def _vocabulary_problems(self, context: dict[str, Any]) -> list[str]:
        problems: list[str] = []
        triggers = context.get("triggers")
        if isinstance(triggers, list):
            for trigger in triggers:
                if not isinstance(trigger, str) or trigger in self.graph.triggers:
                    continue
                if trigger in self._trigger_synonyms:
                    ids = " or ".join(repr(tid) for tid in self._trigger_synonyms[trigger])
                    problems.append(f"context.triggers: {trigger!r} is a synonym, not a trigger id; use {ids}")
                else:
                    hint = _hint(trigger, self.graph.triggers, "lgrc_vocabulary", self._trigger_synonyms)
                    problems.append(f"context.triggers: unknown trigger {trigger!r}{hint}")
        roles = context.get("actor_roles")
        if isinstance(roles, list):
            for role in roles:
                if isinstance(role, str) and role not in self.actor_roles:
                    problems.append(f"context.actor_roles: unknown actor role {role!r}{_hint(role, self.actor_roles, 'lgrc_vocabulary')}")
        metrics = context.get("metrics")
        if isinstance(metrics, dict):
            for metric, value in metrics.items():
                record = self.graph.metrics.get(metric)
                if record is None:
                    problems.append(f"context.metrics: unknown metric {metric!r}{_hint(metric, self.graph.metrics, 'lgrc_vocabulary')}")
                    continue
                minimum = record.get("minimum")
                if minimum is not None and isinstance(value, int | float) and not isinstance(value, bool) and value < minimum:
                    problems.append(f"context.metrics.{metric}: {value} is below the minimum {minimum} ({record.get('unit', 'no unit')})")
        return problems

    def _system_id_problems(self, system_id: Any) -> list[str]:
        if system_id is None:
            return []
        problems = [f"system_id: {error.message}" for error in self._system_id_validator.iter_errors(system_id)]
        if problems or not isinstance(system_id, str):
            return problems or ["system_id must be a string"]
        if self.overlay is None:
            return [
                f"system_id {system_id!r} was given, but the server was started without --overlay, so no system can be resolved; "
                "omit system_id or restart the server with --overlay"
            ]
        known = [system["system_id"] for system in self.overlay.get("systems", [])]
        if system_id not in known:
            return [
                f"system_id: unknown system {system_id!r} in overlay {self.overlay.get('org_name')!r}{_hint(system_id, known, 'lgrc_vocabulary')}"
            ]
        return []

    def evaluate_context(self, context: Any, system_id: str | None = None) -> dict[str, Any]:
        """Tool ``lgrc_evaluate_context``: validate the context, then run the engine on it unchanged."""
        problems = self.context_problems(context, system_id)
        if problems:
            raise ToolInputError("invalid_context", problems)
        try:
            result = evaluate(self.graph, context, overlay=self.overlay, system_id=system_id, default_as_of=self._today())
        except ContextError as exc:
            raise ToolInputError("invalid_context", list(exc.problems)) from exc
        return self._envelope(
            "lgrc_evaluate_context",
            {
                "system_id": system_id,
                "overlay": self._overlay_identity(),
                "as_of_date_source": "context" if context.get("as_of_date") else "server_clock",
                "evaluation": result,
                "notes": self._evaluation_notes(context, system_id, result),
            },
        )

    def _evaluation_notes(self, context: dict[str, Any], system_id: str | None, result: dict[str, Any]) -> list[str]:
        notes: list[str] = []
        if not context.get("as_of_date"):
            notes.append(
                f"context.as_of_date was not given, so the server's current date ({result['evaluated_as_of_date']}) was used; "
                "pass as_of_date to make the answer reproducible."
            )
        system = self._system(system_id)
        if system is not None:
            supplied = ["actor_roles"] + [key for key in ("jurisdiction_nexus", "ai_risk_tier") if system.get(key)]
            notes.append(f"Overlay system {system_id!r} supplied {', '.join(supplied)}; the overlay takes precedence over the context for these.")
        has_nexus = bool(context.get("jurisdiction_nexus")) or bool(system and system.get("jurisdiction_nexus"))
        if not has_nexus and self._nexus_dependent:
            notes.append(
                "context.jurisdiction_nexus was not given, so principles that require a specific nexus (establishment, customer "
                f"markets or compute regions) could not be matched: {', '.join(self._nexus_dependent)}. Add jurisdiction_nexus "
                "for a complete answer."
            )
        if result.get("unknown_threshold_principles"):
            notes.append(
                "Some principles are undetermined because a metric is missing (see unknown_threshold_principles). Treat them as "
                "possibly applicable, supply the metrics and evaluate again."
            )
        posture = self._overlay_posture_note(context)
        if posture:
            notes.append(posture)
        if result.get("escalation_required"):
            notes.append(
                "escalation_required is true: a qualified person (for example counsel or the DPO) must review this before anyone acts on it."
            )
        return notes

    def _overlay_posture_note(self, context: dict[str, Any]) -> str | None:
        """Name the domains where the overlay declares a more conservative appetite than the context uses."""
        if self.overlay is None:
            return None
        overlay_default = self.overlay.get("default_risk_appetite", DEFAULT_RISK_APPETITE)
        overlay_overrides = self.overlay.get("domain_overrides") or {}
        context_default = context.get("risk_appetite", DEFAULT_RISK_APPETITE)
        context_overrides = context.get("domain_overrides") or {}
        stricter = []
        for domain in DOMAINS:
            declared = overlay_overrides.get(domain, overlay_default)
            used = context_overrides.get(domain, context_default)
            if declared in APPETITE_RANK and used in APPETITE_RANK and APPETITE_RANK[declared] < APPETITE_RANK[used]:
                stricter.append(f"{domain} (overlay {declared}, context {used})")
        if not stricter:
            return None
        return (
            "The overlay declares a more conservative risk appetite than this context for: "
            + ", ".join(stricter)
            + ". The engine applies only the context's appetite; pass the overlay's values in context.risk_appetite or "
            "context.domain_overrides if they should apply."
        )

    def get_principle(self, principle_id: str) -> dict[str, Any]:
        """Tool ``lgrc_get_principle``: one compiled principle with its citations resolved."""
        principle = self._require(principle_id, self.graph.principles, "principle_id", "principle", "lgrc_list_principles")
        review = principle.get("review") or {}
        maturity = principle.get("maturity", "community")
        verified = maturity == "stable" and review.get("method") == "qualified_review"
        compiled_status = principle.get("_compiled", {})
        controls = [
            {"control_id": item["control_id"], "type": bucket, "waivable": item.get("waivable", True), "control": item.get("control")}
            for bucket, items in (principle.get("counsel") or {}).items()
            if isinstance(items, list)
            for item in items
        ]
        notes = [
            "Anchor summaries are Open LGRC paraphrases, not the official text; quote the official text at each citation's url.",
            "cited_text.status: 'authoritative' is a legally authoritative language version, 'translation' is not legally binding, "
            "'not_declared' means the source lists no language versions.",
        ]
        if not verified:
            notes.append(
                f"Treat this principle as unverified: its maturity is {maturity!r} and its review method is "
                f"{review.get('method', 'not recorded')!r}. Only a stable record with a qualified review counts as verified."
            )
        if compiled_status.get("ttl_status") == "overdue":
            notes.append("This principle was overdue for review on the graph's reference date; re-verify it before relying on it.")
        return self._envelope(
            "lgrc_get_principle",
            {
                "principle": {key: value for key, value in principle.items() if key != "_compiled"},
                "compiled_status": compiled_status,
                "verification": {
                    "maturity": maturity,
                    "review_method": review.get("method"),
                    "ai_assisted": (principle.get("provenance") or {}).get("ai_assisted"),
                    "verified": verified,
                },
                "controls": controls,
                "citations": [self._citation(entry) for entry in principle.get("grounded_in", [])],
                "conflicts": sorted(
                    cid for cid, conflict in self.graph.conflicts.items() if principle_id in conflict.get("principles_in_tension", [])
                ),
                "notes": notes,
            },
        )

    def get_source(self, source_id: str) -> dict[str, Any]:
        """Tool ``lgrc_get_source``: one source card and the records that cite it."""
        source = self._require(source_id, self.graph.sources, "source_id", "source", "the citations of lgrc_get_principle")
        compiled_status = source.get("_compiled", {})
        text = cited_text(source)
        method = (source.get("verification") or {}).get("method")
        notes = []
        if method != "qualified_review":
            notes.append(f"This source card was checked by method {method!r}, not by a qualified reviewer; verify it against the official text.")
        if text["translations"]:
            notes.append("Translations are listed for convenience; only the authoritative-language text is legally binding.")
        if compiled_status.get("drift_status", "clean") != "clean":
            notes.append(f"The source watch reported {compiled_status.get('drift_status')!r}; re-verify before relying on this source.")
        if compiled_status.get("ttl_status") == "overdue":
            notes.append("This source was overdue for review on the graph's reference date; re-verify it before relying on it.")

        def cites(record: dict[str, Any]) -> bool:
            return any(entry.get("source_id") == source_id for entry in record.get("grounded_in", []))

        return self._envelope(
            "lgrc_get_source",
            {
                "source": {key: value for key, value in source.items() if key != "_compiled"},
                "compiled_status": compiled_status,
                "cited_text": text,
                "cited_by_principles": sorted(pid for pid, principle in self.graph.principles.items() if cites(principle)),
                "cited_by_conflicts": sorted(cid for cid, conflict in self.graph.conflicts.items() if cites(conflict)),
                "notes": notes,
            },
        )

    def check_conflict(self, principle_ids: list[str]) -> dict[str, Any]:
        """Tool ``lgrc_check_conflict``: recorded conflicts among the given principles, without choosing a path."""
        if not isinstance(principle_ids, list) or not principle_ids or not all(isinstance(pid, str) for pid in principle_ids):
            raise ToolInputError("invalid_argument", ["principle_ids must be a non-empty list of principle ids; see lgrc_list_principles"])
        requested = list(dict.fromkeys(principle_ids))
        unknown = [
            f"principle_ids: unknown principle id {pid!r}{_hint(pid, self.graph.principles, 'lgrc_list_principles')}"
            for pid in requested
            if pid not in self.graph.principles
        ]
        if unknown:
            raise ToolInputError("unknown_id", unknown)
        wanted = set(requested)
        conflicts = []
        for cid, conflict in sorted(self.graph.conflicts.items()):
            in_tension = conflict.get("principles_in_tension") or []
            if not in_tension or not set(in_tension) <= wanted:
                continue
            conflicts.append(
                {
                    "conflict_id": cid,
                    "uuid": conflict.get("uuid"),
                    "principles_in_tension": in_tension,
                    "active_when_triggers": conflict.get("when_triggers"),
                    "tension": conflict.get("tension"),
                    "precedence_logic": conflict.get("precedence_logic", []),
                    "evaluation_strategy": conflict.get("evaluation_strategy", "first_match"),
                    "resolution_paths": conflict.get("resolution_paths", []),
                    "escalation_trigger": conflict.get("escalation_trigger"),
                    "citations": [self._citation(entry) for entry in conflict.get("grounded_in", [])],
                    "lifecycle": conflict.get("lifecycle"),
                    "ttl_status": conflict.get("_compiled", {}).get("ttl_status"),
                }
            )
        notes = [PATH_SELECTION_NOTE]
        if not conflicts:
            notes.append(
                "No recorded conflict has all of its principles in this list. The library records no conflict among them; "
                "that does not prove they are compatible."
            )
        return self._envelope("lgrc_check_conflict", {"principle_ids": requested, "conflicts": conflicts, "notes": notes})

    def _jurisdiction_problem(self, code: Any) -> str | None:
        hierarchy = self.graph.hierarchy
        wildcard = hierarchy.get("wildcard", "GLOBAL")
        blocs = sorted(hierarchy.get("blocs", {}))
        if not isinstance(code, str):
            return "jurisdiction must be a string"
        if code == wildcard or code in blocs or self._jurisdiction_code.fullmatch(code):
            return None
        known = {wildcard, *blocs, *hierarchy.get("federal_prefixes", [])}
        for principle in self.graph.principles.values():
            known.update(principle.get("applicability", {}).get("jurisdictions", []))
        candidates = sorted(known | ({code.upper()} if self._jurisdiction_code.fullmatch(code.upper()) else set()))
        hint = _hint(code, candidates, "lgrc_vocabulary")
        return f"jurisdiction: {code!r} is not an ISO 3166 code (DE, US-CA), a bloc ({', '.join(blocs)}) or {wildcard}{hint}"

    def list_principles(self, domain: str | None = None, jurisdiction: str | None = None) -> dict[str, Any]:
        """Tool ``lgrc_list_principles``: principles, optionally filtered by domain and jurisdiction."""
        problems = []
        if domain is not None and domain not in DOMAINS:
            problems.append(f"domain: unknown domain {domain!r}{_hint(str(domain), DOMAINS, 'lgrc_vocabulary')}")
        if jurisdiction is not None:
            problem = self._jurisdiction_problem(jurisdiction)
            if problem:
                problems.append(problem)
        if problems:
            raise ToolInputError("invalid_argument", problems)
        rows = []
        for pid, principle in sorted(self.graph.principles.items()):
            jurisdictions = principle.get("applicability", {}).get("jurisdictions", [])
            if domain is not None and principle.get("domain") != domain:
                continue
            if jurisdiction is not None and not jurisdiction_matches(jurisdictions, [jurisdiction], self.graph.hierarchy):
                continue
            rows.append(
                {
                    "id": pid,
                    "title": principle.get("title"),
                    "domain": principle.get("domain"),
                    "jurisdictions": jurisdictions,
                    "deontic": (principle.get("rule") or {}).get("deontic"),
                    "maturity": principle.get("maturity", "community"),
                    "status": principle.get("status", "active"),
                }
            )
        return self._envelope(
            "lgrc_list_principles",
            {"filters": {"domain": domain, "jurisdiction": jurisdiction}, "count": len(rows), "principles": rows},
        )

    def about(self) -> dict[str, Any]:
        """Content of the ``lgrc://about`` resource: what this server serves and how to cite it."""
        return {
            "name": "Open LGRC",
            "package_version": __version__,
            "graph_digest": self.graph.digest,
            "graph_schema_version": self.schema_version,
            "reference_date": self.reference_date,
            "compiled_at": self.compiled.get("compiled_at"),
            "counts": {
                "sources": len(self.graph.sources),
                "principles": len(self.graph.principles),
                "conflicts": len(self.graph.conflicts),
                "triggers": len(self.graph.triggers),
                "metrics": len(self.graph.metrics),
            },
            "overlay": self._overlay_identity(),
            "tools": list(TOOL_NAMES),
            "determinism": "An answer depends only on the graph (graph_digest), the overlay (overlay digest) and the context. With "
            "context.as_of_date set, the same inputs always give the same answer.",
            "disclaimer": DISCLAIMER,
        }


def _nullable(schema: dict[str, Any], description: str) -> dict[str, Any]:
    return {"anyOf": [schema, {"type": "null"}], "default": None, "description": description}


def build_server(tools: LgrcTools) -> Any:
    """Wrap ``tools`` in an MCP server (MCP Python SDK 2.x) with six read-only tools and ``lgrc://about``.

    Tool parameters carry documentation-only JSON schemas: the published context schema is shown to
    the agent, and all validation happens in :class:`LgrcTools` so that every problem is reported
    together, with suggestions. Raises :class:`ServerSetupError` when the ``mcp`` extra is missing.
    """
    try:
        from mcp.server.mcpserver import MCPServer
        from mcp.types import CallToolResult, TextContent, ToolAnnotations
        from pydantic import WithJsonSchema
    except ImportError as exc:
        raise ServerSetupError("`lgrc mcp` needs the MCP Python SDK 2.x; install it with: pip install 'open-lgrc[mcp]'") from exc

    server = MCPServer("open-lgrc", title="Open LGRC", instructions=INSTRUCTIONS, version=__version__, log_level="WARNING")

    def respond(tool: str, method: Callable[..., dict[str, Any]], *args: Any) -> Any:
        try:
            return method(*args)
        except ToolInputError as exc:
            payload = tools.error_payload(tool, exc)
            text = json.dumps(payload, indent=2, ensure_ascii=False)
            return CallToolResult(content=[TextContent(type="text", text=text)], structured_content=payload, is_error=True)

    def lgrc_vocabulary() -> dict[str, Any]:
        return respond("lgrc_vocabulary", tools.vocabulary)

    def lgrc_evaluate_context(context: dict[str, Any], system_id: str | None = None) -> dict[str, Any]:
        return respond("lgrc_evaluate_context", tools.evaluate_context, context, system_id)

    def lgrc_get_principle(principle_id: str) -> dict[str, Any]:
        return respond("lgrc_get_principle", tools.get_principle, principle_id)

    def lgrc_get_source(source_id: str) -> dict[str, Any]:
        return respond("lgrc_get_source", tools.get_source, source_id)

    def lgrc_check_conflict(principle_ids: list[str]) -> dict[str, Any]:
        return respond("lgrc_check_conflict", tools.check_conflict, principle_ids)

    def lgrc_list_principles(domain: str | None = None, jurisdiction: str | None = None) -> dict[str, Any]:
        return respond("lgrc_list_principles", tools.list_principles, domain, jurisdiction)

    # Documentation-only parameter schemas. The SDK validates only the Python types; LgrcTools validates the rest.
    context_doc = {**tools.context_schema, "description": "The situation to evaluate. Use ids from lgrc_vocabulary."}
    lgrc_evaluate_context.__annotations__.update(
        context=Annotated[dict[str, Any], WithJsonSchema(context_doc)],
        system_id=Annotated[
            str | None,
            WithJsonSchema(_nullable(tools.system_id_schema, "Optional system id from the organization overlay (see lgrc_vocabulary)")),
        ],
    )
    lgrc_get_principle.__annotations__["principle_id"] = Annotated[
        str, WithJsonSchema({"type": "string", "description": "Principle id, for example priv.data-minimization (see lgrc_list_principles)"})
    ]
    lgrc_get_source.__annotations__["source_id"] = Annotated[
        str, WithJsonSchema({"type": "string", "description": "Source id, for example eu.gdpr.2016 (see citations in other tools)"})
    ]
    lgrc_check_conflict.__annotations__["principle_ids"] = Annotated[
        list[str],
        WithJsonSchema(
            {"type": "array", "minItems": 1, "items": {"type": "string"}, "description": "Principle ids, for example the matched principles"}
        ),
    ]
    lgrc_list_principles.__annotations__.update(
        domain=Annotated[str | None, WithJsonSchema(_nullable({"type": "string", "enum": list(DOMAINS)}, "Optional domain filter"))],
        jurisdiction=Annotated[
            str | None,
            WithJsonSchema(_nullable({"type": "string"}, "Optional jurisdiction filter: ISO 3166 code (DE, US-CA), bloc (EU, EEA) or GLOBAL")),
        ],
    )

    read_only = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
    registrations = (
        (lgrc_vocabulary, "Open LGRC vocabulary", VOCABULARY_DESCRIPTION),
        (lgrc_evaluate_context, "Evaluate a context", EVALUATE_DESCRIPTION),
        (lgrc_get_principle, "Get a principle", GET_PRINCIPLE_DESCRIPTION),
        (lgrc_get_source, "Get a source card", GET_SOURCE_DESCRIPTION),
        (lgrc_check_conflict, "Check conflicts between principles", CHECK_CONFLICT_DESCRIPTION),
        (lgrc_list_principles, "List principles", LIST_PRINCIPLES_DESCRIPTION),
    )
    for function, title, description in registrations:
        server.add_tool(function, name=function.__name__, title=title, description=description, annotations=read_only, structured_output=True)

    def about() -> str:
        return json.dumps(tools.about(), indent=2, ensure_ascii=False)

    server.resource(
        ABOUT_URI,
        name="about",
        title="About this Open LGRC graph",
        description="Counts, reference date, graph digest and disclaimer of the graph this server serves.",
        mime_type="application/json",
    )(about)
    return server


def register_cli(sub: argparse._SubParsersAction) -> None:
    """Add ``lgrc mcp`` to the CLI. The MCP SDK is imported only when the command runs."""
    p = sub.add_parser(
        "mcp",
        help="serve the compiled graph to AI agents over MCP (stdio)",
        description="Serve one compiled Open LGRC graph to AI agents over the Model Context Protocol on stdio. "
        "The tools are read-only and deterministic. Needs the extra: pip install 'open-lgrc[mcp]'.",
    )
    p.add_argument("--graph", default=Layout.DIST_GRAPH, help=f"compiled graph (default: {Layout.DIST_GRAPH})")
    p.add_argument("--overlay", help="organization overlay YAML; enables system_id and the overlay's approved exceptions")
    p.add_argument(
        "--schemas",
        help="directory holding the Open LGRC JSON schemas (default: the workspace the graph belongs to, then this package's checkout)",
    )
    p.set_defaults(func=cmd_mcp)


def cmd_mcp(args: argparse.Namespace) -> int:
    """Run the stdio MCP server until the client disconnects. Setup problems exit with code 2."""
    try:
        tools = load_tools(
            Path(args.graph),
            overlay_path=Path(args.overlay) if args.overlay else None,
            schemas_dir=Path(args.schemas) if args.schemas else None,
        )
        server = build_server(tools)
    except ServerSetupError as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 2
    overlay = f", overlay {tools.overlay_digest}" if tools.overlay is not None else ""
    # stdout carries the MCP protocol; human-readable status goes to stderr.
    print(f"open-lgrc MCP server: graph {tools.graph.digest} (reference date {tools.reference_date}){overlay}; serving on stdio", file=sys.stderr)
    try:
        server.run("stdio")
    except KeyboardInterrupt:
        return 130
    return 0
