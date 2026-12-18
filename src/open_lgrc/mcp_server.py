"""MCP server exposing the Open LGRC engine to AI agents.

``lgrc mcp --graph dist/lgrc-graph.json [--overlay org-overlay.yaml]`` serves one compiled graph over
stdio. Its six tools and the ``lgrc://about`` resource are read-only and deterministic: they use only
what was loaded at start-up, never the network, and the only clock they consult supplies the
evaluation date when a context omits ``as_of_date``.

The tool logic lives in :class:`LgrcTools`, which does not depend on the MCP SDK. The core package
therefore works without the ``mcp`` extra, and the tools can be called and tested directly.
:func:`build_server` adapts them to the SDK (``mcp>=2.3,<3``), which is imported only there. The
adapter hands the raw arguments of every call to :meth:`LgrcTools.answer`, so arguments are checked in
one place, by this module and not by the SDK, and every answer and refusal carries the same envelope.

On stdio, every line the client sends passes :func:`screen_jsonrpc_line` before the SDK parses it. The
SDK's JSON parser keeps the last value of a repeated key, so a request that repeats a key is answered
with a refusal and never run.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import datetime as dt
import difflib
import hashlib
import io
import json
import logging
import math
import re
import reprlib
import secrets
import sys
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, TextIO

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import SchemaError, ValidationError

from . import __version__
from .compiler import validate_schema
from .constants import APPETITES, COUNTRY_CODE_RE, DOMAINS, SCHEMA_VERSION, Layout
from .engine import DEFAULT_APPETITE, ContextError, Graph, evaluate, review_status
from .io import load_json, load_yaml_text, loads_json
from .jurisdictions import expand_jurisdictions, jurisdiction_matches, normalize_alias

logger = logging.getLogger(__name__)

DISCLAIMER = "Informational only, not legal advice. Provided as is, without warranty. Verify against the cited official texts."
# Every answer comes from the compiled graph, which is licensed CC BY 4.0 (see REUSE.toml and ADR 6).
CONTENT_LICENSE = "CC-BY-4.0"
ATTRIBUTION = "Open LGRC contributors, https://github.com/open-lgrc/open-lgrc"
LICENSES = {
    "code_and_schemas": "Apache-2.0",
    "principles_conflicts_evals": "CC-BY-4.0",
    "sources_taxonomy_examples": "CC0-1.0",
}
ABOUT_URI = "lgrc://about"
TOOL_NAMES = (
    "lgrc_vocabulary",
    "lgrc_evaluate_context",
    "lgrc_get_principle",
    "lgrc_get_source",
    "lgrc_check_conflict",
    "lgrc_list_principles",
)
# The arguments of each tool, as (required, optional). The request contract in mcp-query.schema.json
# and the published input schemas list exactly these; any other argument name is refused.
TOOL_ARGUMENTS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "lgrc_vocabulary": ((), ()),
    "lgrc_evaluate_context": (("context",), ("system_id",)),
    "lgrc_get_principle": (("principle_id",), ()),
    "lgrc_get_source": (("source_id",), ()),
    "lgrc_check_conflict": (("principle_ids",), ()),
    "lgrc_list_principles": ((), ("domain", "jurisdiction")),
}
# Arguments that take a JSON object or array, with that JSON type. Some MCP clients send such a value as a
# string holding its JSON text; that string is decoded and the result says so, unless the text repeats a key,
# which is refused. No other argument is ever decoded or coerced.
JSON_CONTAINER_ARGUMENTS: dict[str, tuple[type, str]] = {"context": (dict, "object"), "principle_ids": (list, "array")}
SCHEMA_NAMES = ("mcp-query.schema.json", "principle.schema.json", "overlay.schema.json")
SCHEMA_ID_PREFIX = "urn:open-lgrc:schema:"
# Strings an agent may send when it means "no system".
_NULL_WORDS = frozenset({"null", "none", "nil", "undefined"})
# A refusal names at most this many repeated keys and counts the rest.
REPEATED_KEY_LIMIT = 10

INSTRUCTIONS = (
    "Open LGRC serves a source-grounded knowledge graph of legal, governance, risk and compliance obligations and a "
    "deterministic evaluation engine. Workflow: (1) call lgrc_vocabulary and map the situation to exact trigger, metric, "
    "actor-role and jurisdiction ids; (2) call lgrc_evaluate_context; (3) explain the answer with lgrc_get_principle, "
    "lgrc_get_source and lgrc_check_conflict, citing the official texts. Do not invent ids or fill gaps with assumptions. "
    "Report what the answer leaves open: when needs_more_information is true, the principles in "
    "unknown_threshold_principles and unknown_nexus_principles may apply once the missing metric or nexus is given, and "
    "potential_conflicts would then be active. upcoming_principles do not apply on the evaluation date: each would apply "
    "from its applies_from date, when its source takes effect (if its own needs_more_information is true, only once the "
    "missing data is given), and upcoming_conflicts become active from their applies_from date. They add no controls and "
    "do not affect escalation_required; report them as obligations to come. jurisdiction_notices name codes the graph "
    "does not cover, where an empty result does not mean there are no obligations, aliases read as ISO codes, and "
    "principles none of whose sources is scoped to the codes that matched them. Treat a principle whose "
    "principle_review.verified is false as unverified, and re-verify the records listed in review_warnings. When "
    "escalation_required is true, a qualified person must review the matter before anyone acts on it. Quote graph_digest "
    "and package_version so the answer can be replayed. Answers carry content_license and attribution: credit the "
    "attribution when you reuse them. " + DISCLAIMER
)

VOCABULARY_DESCRIPTION = (
    "List the exact ids the engine accepts: triggers (with description, synonyms, positive examples and exclusions), "
    "metrics (with unit and minimum), actor roles, jurisdiction codes (the codes this graph covers, the accepted aliases "
    "such as UK for GB, and the blocs), nexus kinds, risk appetites, AI risk tiers, domains, the systems of the loaded "
    "organization overlay, and the JSON schema of the evaluation context. Call it first and map the situation to these "
    "ids: unknown ids are refused, never guessed."
)
EVALUATE_DESCRIPTION = (
    "Evaluate a situation against the compiled graph. The answer's evaluation is the engine's output: matched principles, "
    "principles left undetermined by a missing metric or nexus (needs_more_information), principles and conflicts that "
    "apply only from a later date (upcoming_principles, upcoming_conflicts, each with applies_from), conflicts with the "
    "resolution path the engine selected, potential conflicts, the effective risk appetite per domain, required and waived "
    "controls, the review status of each principle, jurisdiction notices, review warnings, citations and "
    "escalation_required. The arguments must match this tool's input schema and the context must use ids from "
    "lgrc_vocabulary: invalid input, including an unknown argument name, returns an error that lists every problem with "
    "suggestions, never a partial answer. Give context.as_of_date for a reproducible answer (otherwise the server's "
    "current date is used). system_id selects a system of the organization overlay loaded at start-up; that system's "
    "actor roles, jurisdiction nexus and AI risk tier replace the context's. With an overlay, each domain's appetite is "
    "the more conservative of the context's and the overlay's."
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
    "List principles (id, title, domain, jurisdictions, deontic modality, status, and review status: maturity, review "
    "method, AI assistance and verified), optionally filtered by domain and jurisdiction. The jurisdiction filter matches "
    "like the engine: DE also lists principles scoped to EU, EEA or GLOBAL, a subdivision also lists those of its country "
    "(DE-BY: DE, EU, EEA; US-CA: US), and a country does not list principles scoped only to one of its subdivisions. UK and "
    "EL are read as GB and GR, also in a subdivision (UK-SCT as GB-SCT), and a code no principle is scoped to is flagged in "
    "jurisdiction_notices."
)
PATH_SELECTION_NOTE = (
    "This tool does not select a resolution path. Path selection depends on the context: the jurisdictions, the effective "
    "risk appetite (per domain, the more conservative of the context's and the overlay's; for a conflict, the most "
    "conservative among the domains in tension), the AI risk tier and the active triggers. With evaluation_strategy "
    "first_match the engine takes the first matching path in ascending priority; with all_matching it takes every "
    "matching path. An active conflict requires escalation when no path matches, when its effective appetite is "
    "conservative, or when the selected path is conditional_hold_with_escalation. Call lgrc_evaluate_context to get the "
    "selected path."
)
INTERNAL_ERROR_PROBLEM = "The server failed while answering. This is a defect in Open LGRC, not a problem with the request; no answer was produced."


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
    """Fold case, camelCase, spaces and hyphens: 'systemId', 'System ID' and 'system-id' all give 'system_id'."""
    snake = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", value.strip())
    return re.sub(r"[\s\-]+", "_", snake.lower())


def suggest(value: str, vocabulary: Iterable[str], aliases: dict[str, list[str]] | None = None, limit: int = 3) -> list[str]:
    """Return up to ``limit`` known ids close to ``value``.

    Matching ignores case, camelCase, spaces and hyphens first, then falls back to string similarity.
    An alias (for example a trigger synonym) suggests the ids it stands for, never itself.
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


def _json_type(value: Any) -> str:
    """Name the JSON type of a value for a message: 'null', 'a string', 'an array' and so on."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "a boolean"
    if isinstance(value, int | float):
        return "a number"
    if isinstance(value, str):
        return "a string"
    if isinstance(value, list):
        return "an array"
    if isinstance(value, dict):
        return "an object"
    return type(value).__name__


def _is_code_location(path: tuple[Any, ...]) -> bool:
    """True for the context locations that hold a jurisdiction code (checked by ``LgrcTools._code_problems``)."""
    if not path:
        return False
    if path[0] == "jurisdictions":
        return len(path) == 2
    if path[0] == "jurisdiction_nexus":
        return len(path) == 3
    return path[0] == "data_flows" and len(path) == 3 and path[2] in ("from", "to")


def _parse_date(value: Any) -> dt.date | None:
    try:
        return dt.date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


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


# Repeated keys ------------------------------------------------------------------------------------------
#
# JSON (RFC 8259) only says that the names in an object SHOULD be unique. Python's json module and the MCP
# SDK's parser both keep the last value of a repeated name, so {"system_id": "x", "system_id": null} would
# quietly mean "no system". The server never acts on a value it would have to pick: it names every repeated
# key instead.

_SIMPLE_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
_SHORT = reprlib.Repr()
_SHORT.maxstring = 60
_SHORT.maxother = 60

# Where a value sits in a JSON document: None for the top level, else (parent location, key or index).
# Locations are built only as links, so finding repeated keys stays linear in the size of the document.
_Location = tuple[Any, Any] | None


def _short(value: Any) -> str:
    """repr() of a value the client chose, shortened so that a huge key cannot flood a message."""
    return _SHORT.repr(value)


class _MarkedObject(dict[str, Any]):
    """A JSON object read with the keys it repeats; like json.loads, it keeps the last value of each key."""

    repeated: list[str]


def _mark_object(pairs: list[tuple[str, Any]]) -> _MarkedObject:
    marked = _MarkedObject(pairs)
    counts = Counter(key for key, _ in pairs)
    marked.repeated = [key for key in marked if counts[key] > 1]
    return marked


class _LongInteger:
    """An integer literal with more digits than Python converts by default. The MCP SDK refuses such a message."""


def _lenient_int(text: str) -> int | _LongInteger:
    try:
        return int(text)
    except ValueError:
        return _LongInteger()


def _read_json(text: str, **options: Any) -> tuple[Any, list[tuple[_Location, str]]]:
    """Parse JSON text and return it with every place where an object repeats a key, in document order.

    The value is what ``json.loads`` gives, so a repeated key keeps its last value; it must not be used when
    a key repeats. Raises ``ValueError`` or ``RecursionError`` when the text is not JSON Python can read.
    """
    repeats = False

    def plain(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        nonlocal repeats
        obj = dict(pairs)
        repeats = repeats or len(obj) != len(pairs)
        return obj

    value = json.loads(text, object_pairs_hook=plain, **options)
    if not repeats:
        return value, []
    found: list[tuple[_Location, str]] = []
    stack: list[tuple[_Location, Any]] = [(None, json.loads(text, object_pairs_hook=_mark_object, **options))]
    while stack:
        location, item = stack.pop()
        if isinstance(item, _MarkedObject):
            found.extend((location, key) for key in item.repeated)
            stack.extend(((location, key), child) for key, child in reversed(item.items()))
        elif isinstance(item, list):
            stack.extend(((location, index), child) for index, child in reversed(list(enumerate(item))))
    return value, found


def _path(location: _Location) -> list[Any]:
    parts: list[Any] = []
    while location is not None:
        location, part = location
        parts.append(part)
    return parts[::-1]


def _render_path(location: _Location, root: str = "") -> str:
    """A location as a path such as params.arguments.context.data_flows[0], under ``root``."""
    text = root
    for part in _path(location):
        if isinstance(part, int):
            text += f"[{part}]"
        elif _SIMPLE_KEY.fullmatch(part):
            text += f".{part}" if text else part
        else:
            text += f"[{_short(part)}]"
    return text


def _repeated_key_problems(found: list[tuple[_Location, str]], describe: Callable[[_Location, str], str]) -> list[str]:
    problems = [describe(location, key) for location, key in found[:REPEATED_KEY_LIMIT]]
    if len(found) > REPEATED_KEY_LIMIT:
        problems.append(f"and {len(found) - REPEATED_KEY_LIMIT} more repeated keys; send each key once")
    return problems


class _RefusedJsonText:
    """An argument sent as JSON text that repeats a key: the tool reports ``problems`` and reads nothing from it."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems


def _decode_json_text(name: str, text: str, container: type) -> Any:
    """Read an object or array argument sent as JSON text.

    Returns the value it holds, a :class:`_RefusedJsonText` when the text holds a value of the expected
    type but repeats a key, or ``None`` when it holds no such value (the argument then stays a string).
    """
    try:
        value, found = _read_json(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(value, container):
        return None
    if found:

        def describe(location: _Location, key: str) -> str:
            where = f" in {_render_path(location, name)}" if location is not None else ""
            return f"{name}: the JSON text repeats the key {_short(key)}{where}; send each key once"

        return _RefusedJsonText(_repeated_key_problems(found, describe))
    return value


def load_compiled_graph(path: Path) -> tuple[dict[str, Any], str]:
    """Read a compiled graph once and return it with the SHA-256 digest of the bytes read.

    The digest has the same form as :func:`open_lgrc.cli.load_graph`. A graph with duplicate keys, NaN or
    an infinity (which JSON does not have), another specification version or a missing section is refused
    rather than served.
    """
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ServerSetupError(f"cannot read the compiled graph {path}: {exc.strerror or exc}") from exc
    try:
        compiled = loads_json(raw)
    except (ValueError, RecursionError) as exc:  # JSONDecodeError, DuplicateKeyError and UnicodeDecodeError are ValueErrors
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

    An explicit directory wins. Otherwise the server looks in the workspace the graph belongs to, but
    only when the graph sits in that workspace's ``dist/`` directory (``<workspace>/dist/lgrc-graph.json``
    gives ``<workspace>/schemas``), and then in the source checkout this module runs from. Wheels do not
    ship the schemas, so a graph kept outside a workspace needs ``--schemas``.
    """
    if explicit is not None:
        missing = [name for name in SCHEMA_NAMES if not (explicit / name).is_file()]
        if missing:
            raise ServerSetupError(f"the schemas directory {explicit} does not contain {', '.join(missing)}")
        return explicit
    candidates: list[Path] = []
    graph_dir = graph_path.resolve().parent
    if graph_dir.name == Path(Layout.DIST_GRAPH).parent.name:
        candidates.append(graph_dir.parent / Layout.SCHEMAS)
    package_dir = Path(__file__).resolve().parent
    if package_dir.parent.name == "src":  # a source checkout (src layout), not an installed wheel
        candidates.append(package_dir.parent.parent / Layout.SCHEMAS)
    candidates = list(dict.fromkeys(candidates))
    for candidate in candidates:
        if all((candidate / name).is_file() for name in SCHEMA_NAMES):
            return candidate
    looked = ", ".join(str(candidate) for candidate in candidates) or "nowhere: the graph is not in a dist/ directory and this is no checkout"
    raise ServerSetupError(
        f"cannot find the Open LGRC JSON schemas (looked in {looked}); pass --schemas with the schemas/ directory of the "
        "Open LGRC release the graph was built from"
    )


def load_schema(path: Path) -> dict[str, Any]:
    """Load one Open LGRC JSON schema; check that it is valid Draft 2020-12 and the expected schema of this version.

    The ``$id`` must be exactly ``urn:open-lgrc:schema:<name>:<version>``, so a file that merely sits
    under the expected name cannot replace the published contract.
    """
    try:
        schema = load_json(path)
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise ServerSetupError(f"{path} is not a valid JSON schema: {exc.message}") from exc
    except (OSError, ValueError) as exc:
        raise ServerSetupError(f"cannot load the schema {path}: {exc}") from exc
    expected = f"{SCHEMA_ID_PREFIX}{path.name.removesuffix('.schema.json')}:{SCHEMA_VERSION}"
    schema_id = schema.get("$id") if isinstance(schema, dict) else None
    if schema_id != expected:
        raise ServerSetupError(f"{path} is not the Open LGRC {SCHEMA_VERSION} schema it should be: its $id is {schema_id!r}, expected {expected!r}")
    return schema


def load_overlay(path: Path, overlay_schema: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Load and validate an organization overlay; return it with the SHA-256 digest of the file.

    The file is read once: the digest describes exactly the bytes that were parsed. The overlay is
    checked against ``overlay.schema.json`` and must not repeat a ``system_id``. An invalid overlay
    stops the server instead of being applied in part.
    """
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ServerSetupError(f"cannot read the overlay {path}: {exc.strerror or exc}") from exc
    digest = f"sha256:{hashlib.sha256(raw).hexdigest()}"
    try:
        overlay = load_yaml_text(raw.decode("utf-8"))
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
        schemas_dir=schemas,
    )


class LgrcTools:
    """Read-only, deterministic implementations of the Open LGRC MCP tools.

    An instance serves one compiled graph and, optionally, one organization overlay. Every tool method
    returns a JSON-serializable dict that carries ``package_version``, ``graph_digest``,
    ``graph_schema_version``, the disclaimer and the content license, or raises :class:`ToolInputError`
    listing every problem in the request. Results are deep copies: callers cannot change the loaded graph
    through them.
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
        schemas_dir: Path | None = None,
    ) -> None:
        self.compiled = compiled
        self.graph = Graph.from_compiled(compiled, digest=digest)
        self.overlay = overlay
        self.overlay_digest = overlay_digest
        self.schemas_dir = schemas_dir
        self.schema_version = compiled.get("schema_version", SCHEMA_VERSION)
        self.reference_date = compiled.get("reference_date")
        self._reference = _parse_date(self.reference_date)
        self._today = today
        try:
            request = mcp_query_schema["properties"]["request"]["properties"]
            self.argument_schemas: dict[str, dict[str, Any]] = {
                name: request[name] for required, optional in TOOL_ARGUMENTS.values() for name in required + optional
            }
            self.context_schema: dict[str, Any] = self.argument_schemas["context"]
            self.system_id_schema: dict[str, Any] = self.argument_schemas["system_id"]
            self.response_schema: dict[str, Any] = mcp_query_schema["properties"]["response"]
            schema_roles = tuple(principle_schema["$defs"]["actorRole"]["enum"])
        except (KeyError, TypeError) as exc:
            raise ServerSetupError(f"the schemas do not have the expected structure (missing {exc})") from exc
        taxonomy = compiled.get("taxonomy", {})
        # The engine refuses actor roles outside the graph's taxonomy; offer and check exactly those.
        self.actor_roles: tuple[str, ...] = tuple(taxonomy.get("actor_roles") or schema_roles)
        dialect = mcp_query_schema.get("$schema", "https://json-schema.org/draft/2020-12/schema")
        self._context_validator = Draft202012Validator({"$schema": dialect, **self.context_schema}, format_checker=FormatChecker())
        self._system_id_validator = Draft202012Validator({"$schema": dialect, **self.system_id_schema}, format_checker=FormatChecker())
        context_properties = self.context_schema.get("properties", {})
        self.ai_risk_tiers: tuple[str, ...] = tuple(context_properties.get("ai_risk_tier", {}).get("enum", ()))
        self._trigger_records: list[dict[str, Any]] = list(taxonomy.get("triggers", []))
        self._metric_records: list[dict[str, Any]] = list(taxonomy.get("metrics", []))
        self._trigger_synonyms: dict[str, list[str]] = {}
        for trigger in self._trigger_records:
            for synonym in trigger.get("synonyms", []):
                self._trigger_synonyms.setdefault(synonym, []).append(trigger["id"])
        hierarchy = self.graph.hierarchy
        self._wildcard: str = hierarchy.get("wildcard", "GLOBAL")
        self._blocs: dict[str, list[str]] = dict(hierarchy.get("blocs", {}))
        self.jurisdiction_aliases: dict[str, str] = dict(hierarchy.get("aliases") or {})
        self._scoped = self.graph.scoped_jurisdictions()
        # Every code the graph names. A covered country is scoped itself or belongs to a scoped bloc, so it is
        # among them. The taxonomy's federal_prefixes no longer affect matching; they only add known codes for
        # suggestions.
        country_codes = set(self._scoped) | set(hierarchy.get("federal_prefixes", [])) | set(self.jurisdiction_aliases.values())
        for members in self._blocs.values():
            country_codes.update(members)
        country_codes = {code for code in country_codes if COUNTRY_CODE_RE.fullmatch(code) and code not in self._blocs}
        self.covered_jurisdictions: list[str] = sorted(code for code in country_codes if self.is_covered(code))
        self._known_codes = sorted(country_codes)
        self.input_schemas: dict[str, dict[str, Any]] = {tool: self._input_schema(tool) for tool in TOOL_NAMES}
        self._methods: dict[str, Callable[..., dict[str, Any]]] = {
            "lgrc_vocabulary": self.vocabulary,
            "lgrc_evaluate_context": self.evaluate_context,
            "lgrc_get_principle": self.get_principle,
            "lgrc_get_source": self.get_source,
            "lgrc_check_conflict": self.check_conflict,
            "lgrc_list_principles": self.list_principles,
        }

    # Shared helpers --------------------------------------------------------------------------------------

    def is_covered(self, code: str) -> bool:
        """True when some principle or conflict resolution path is scoped to ``code``.

        Directly, through its country when ``code`` is a subdivision, or through a bloc that contains
        either; the wildcard does not count. This is the test the engine applies before it reports that no
        principle is scoped to a code.
        """
        return bool((expand_jurisdictions([code], self.graph.hierarchy) - {self._wildcard}) & self._scoped)

    def _input_schema(self, tool: str) -> dict[str, Any]:
        """The input schema published for ``tool``: its arguments from the request contract, nothing else."""
        required, optional = TOOL_ARGUMENTS[tool]
        schema: dict[str, Any] = {
            "type": "object",
            "properties": {name: copy.deepcopy(self.argument_schemas[name]) for name in required + optional},
            "additionalProperties": False,
        }
        if required:
            schema["required"] = list(required)
        return schema

    def _envelope(self, tool: str, payload: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = {
            "tool": tool,
            "package_version": __version__,
            "graph_digest": self.graph.digest,
            "graph_schema_version": self.schema_version,
            "reference_date": self.reference_date,
            "disclaimer": DISCLAIMER,
            "content_license": CONTENT_LICENSE,
            "attribution": ATTRIBUTION,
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

    def _system(self, system_id: Any) -> dict[str, Any] | None:
        if not isinstance(system_id, str) or self.overlay is None:
            return None
        return next((system for system in self.overlay.get("systems", []) if system["system_id"] == system_id), None)

    def _require(self, value: Any, table: dict[str, dict[str, Any]], field: str, kind: str, where: str) -> dict[str, Any]:
        if value is None:
            raise ToolInputError("invalid_argument", [f"{field} is required: give a {kind} id (see {where})"])
        if not isinstance(value, str):
            raise ToolInputError("invalid_argument", [f"{field} must be a string, not {_json_type(value)}"])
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

    # Calls from the MCP adapter -----------------------------------------------------------------------------

    def call(self, tool: str, arguments: Any) -> dict[str, Any]:
        """Run ``tool`` on the raw arguments of an MCP call and return its result.

        Every argument is checked here, not by the SDK: an unknown argument name is refused with a
        suggestion, and every problem in the call is reported together. Nothing is coerced, except that an
        object or array argument sent as a string holding its JSON text is decoded, and the result's notes
        say so; JSON text that repeats a key is refused, never decoded. Raises :class:`ToolInputError`.
        """
        if not isinstance(tool, str) or tool not in TOOL_ARGUMENTS:
            raise ToolInputError("unknown_tool", [f"unknown tool {tool!r}{_hint(str(tool), TOOL_NAMES, 'tools/list')}"])
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise ToolInputError("invalid_argument", [f"the arguments of {tool} must be a JSON object, not {_json_type(arguments)}"])
        required, optional = TOOL_ARGUMENTS[tool]
        accepted = required + optional
        problems = [
            f"unexpected argument {name!r}{_hint(str(name), accepted, 'the tool input schema')} ({tool} takes {', '.join(accepted)})"
            if accepted
            else f"unexpected argument {name!r} ({tool} takes no arguments)"
            for name in arguments
            if name not in accepted
        ]
        values: dict[str, Any] = {}
        notes: list[str] = []
        for name in accepted:
            value = arguments.get(name)
            if name in JSON_CONTAINER_ARGUMENTS and isinstance(value, str):
                container, json_type = JSON_CONTAINER_ARGUMENTS[name]
                decoded = _decode_json_text(name, value, container)
                if isinstance(decoded, _RefusedJsonText):
                    value = decoded  # the tool reports its problems with the call's other problems
                elif decoded is not None:
                    value = decoded
                    notes.append(f"{name} was sent as a string holding JSON text; it was decoded and used as the JSON {json_type} it contains.")
            values[name] = value
        try:
            result = self._methods[tool](**values)
        except ToolInputError as exc:
            if problems:
                raise ToolInputError("invalid_argument", problems + exc.problems) from exc
            raise
        if problems:
            raise ToolInputError("invalid_argument", problems)
        if notes:
            result["notes"] = notes + list(result.get("notes", []))
        return result

    def answer(self, tool: str, arguments: Any) -> tuple[dict[str, Any], bool]:
        """Return ``(payload, is_error)`` for one MCP call. It never raises: a refusal or a defect is enveloped too."""
        try:
            return self.call(tool, arguments), False
        except ToolInputError as exc:
            return self.error_payload(str(tool), exc), True
        except Exception:  # a defect, not a bad request: log it for the operator, give the agent no internals
            logger.exception("Open LGRC tool %r failed unexpectedly", tool)
            return self.error_payload(str(tool), ToolInputError("internal_error", [INTERNAL_ERROR_PROBLEM])), True

    # Tools -------------------------------------------------------------------------------------------

    def vocabulary(self) -> dict[str, Any]:
        """Tool ``lgrc_vocabulary``: every id an agent may use, and the context schema."""
        context_properties = self.context_schema.get("properties", {})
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
                "note": "The engine applies this overlay's default_risk_appetite and domain_overrides itself: in each domain it "
                "uses the more conservative of the overlay's appetite and the context's (see effective_appetites in every "
                "evaluation). A context can make an answer stricter than the overlay, never looser.",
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
                    "code_format": "ISO 3166-1 alpha-2 country code (DE, GB, IL) or ISO 3166-2 subdivision (US-CA, DE-BY)",
                    "aliases": dict(self.jurisdiction_aliases),
                    "covered": list(self.covered_jurisdictions),
                    "wildcard": self._wildcard,
                    "blocs": copy.deepcopy(self._blocs),
                    "matching": "A context code matches principles scoped to the code itself, to its country when the code is an "
                    "ISO 3166-2 subdivision (DE-BY matches DE, US-CA matches US), to a bloc that contains either (DE-BY matches EU "
                    "and EEA), and to the wildcard. This holds for every country. A country code does not match a principle "
                    "scoped only to one of its subdivisions: US does not match a principle scoped to US-CA.",
                    "coverage": "covered lists every country code that at least one principle or conflict resolution path is "
                    "scoped to, directly or through a bloc, and every subdivision code a record is scoped to. A subdivision of "
                    "a covered country is covered too, because it matches through its country. Principles scoped to the "
                    "wildcard apply everywhere and are not counted. For any other code an evaluation reports a jurisdiction "
                    "notice: an empty result there means the library has no record, not that no obligation applies. An alias "
                    "is read as the ISO code it stands for, also as the country of a subdivision (UK-SCT is read as GB-SCT), "
                    "with a notice.",
                },
                "nexus_kinds": list(context_properties.get("jurisdiction_nexus", {}).get("properties", {})),
                "risk_appetites": list(APPETITES),
                "default_risk_appetite": DEFAULT_APPETITE,
                "domains": list(DOMAINS),
                "ai_risk_tiers": list(self.ai_risk_tiers),
                "company_maturity_tiers": list(context_properties.get("company_maturity_tier", {}).get("enum", [])),
                "overlay": overlay,
                "context_schema": self.context_schema,
                "notes": [
                    "Use trigger ids, not synonyms: a synonym is refused with the id it stands for.",
                    "Unknown argument names, triggers, metrics, actor roles, nexus kinds, domains, risk appetites and AI risk "
                    "tiers are refused with suggestions; nothing is ignored.",
                    "Metric values must be finite numbers at or above the metric's minimum. Omit a metric you do not know.",
                    "A principle whose threshold metric or required nexus kind is missing is reported as undetermined "
                    "(unknown_threshold_principles, unknown_nexus_principles), not as inapplicable, and needs_more_information "
                    "is then true. A conflict among undetermined principles is listed in potential_conflicts.",
                    "A principle that passes every check except that its relevant sources take effect after as_of_date is "
                    "listed in upcoming_principles with applies_from, not in matched_principles. It adds no controls and does "
                    "not set the top-level needs_more_information or escalation_required; its own needs_more_information says "
                    "whether a metric or nexus is missing. A conflict whose trigger guard holds and whose principles are all "
                    "matched or upcoming, with at least one upcoming, is listed in upcoming_conflicts with the latest "
                    "applies_from among them, and is not resolved.",
                    "In each domain the engine uses the most conservative of context.domain_overrides (else "
                    "context.risk_appetite) and, with an overlay, the overlay's domain_overrides (else default_risk_appetite); "
                    f"with none of these it uses {DEFAULT_APPETITE!r}. It reports the result in effective_appetites. For a "
                    "conflict it uses the most conservative appetite among the domains in tension, and an active conflict "
                    "under a conservative appetite requires escalation.",
                    "With system_id, the overlay system's actor roles, jurisdiction nexus and AI risk tier replace the context's.",
                    "company_maturity_tier is accepted for compatibility with eval contexts; the engine does not use it to decide "
                    "applicability. Tier-specific control guidance is in each control's tiers (lgrc_get_principle).",
                ],
            },
        )

    def context_problems(self, context: Any, system_id: Any = None) -> list[str]:
        """Every problem that stops ``context`` (and ``system_id``) from being evaluated; empty when valid.

        The checks cover everything the engine refuses, so an invalid context is reported here, with
        suggestions, and every problem at once.
        """
        problems: list[str] = []
        if isinstance(context, _RefusedJsonText):
            problems.extend(context.problems)
        elif context is None:
            problems.append("context is required: give the situation to evaluate as a JSON object")
        elif not isinstance(context, dict):
            problems.append(f"context must be a JSON object, not {_json_type(context)}")
        else:
            schema_errors = sorted(self._context_validator.iter_errors(context), key=lambda e: (_json_path("context", e.absolute_path), e.message))
            for error in schema_errors:
                if error.validator == "pattern" and _is_code_location(tuple(error.absolute_path)):
                    continue  # reported by _code_problems with a suggestion
                problems.append(self._schema_problem(error))
            problems.extend(self._code_problems(context))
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

    def _code_problem(self, code: Any, where: str) -> str | None:
        """A problem when ``code`` is a string but not exactly an ISO 3166 code (the schema checks the type)."""
        if not isinstance(code, str) or COUNTRY_CODE_RE.fullmatch(code):
            return None
        aliases = {alias: [target] for alias, target in self.jurisdiction_aliases.items()}
        return f"{where}: {code!r} is not an ISO 3166 code such as 'DE', 'GB' or 'US-CA'{_hint(code, self._known_codes, 'lgrc_vocabulary', aliases)}"

    def _code_problems(self, context: dict[str, Any]) -> list[str]:
        """Check every jurisdiction code exactly; a JSON Schema pattern would let 'DE\\n' through."""
        located: list[tuple[Any, str]] = []
        jurisdictions = context.get("jurisdictions")
        if isinstance(jurisdictions, list):
            located += [(code, f"context.jurisdictions[{i}]") for i, code in enumerate(jurisdictions)]
        nexus = context.get("jurisdiction_nexus")
        if isinstance(nexus, dict):
            for kind, codes in nexus.items():
                if isinstance(codes, list):
                    located += [(code, f"context.jurisdiction_nexus.{kind}[{i}]") for i, code in enumerate(codes)]
        flows = context.get("data_flows")
        if isinstance(flows, list):
            for i, flow in enumerate(flows):
                if isinstance(flow, dict):
                    located += [(flow[end], f"context.data_flows[{i}].{end}") for end in ("from", "to") if end in flow]
        return [problem for code, where in located if (problem := self._code_problem(code, where))]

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
                problem = self._metric_value_problem(metric, value, record)
                if problem:
                    problems.append(problem)
        return problems

    @staticmethod
    def _metric_value_problem(metric: str, value: Any, record: dict[str, Any]) -> str | None:
        if isinstance(value, bool) or not isinstance(value, int | float):
            return None  # the schema reports a value that is not a number
        if isinstance(value, float) and not math.isfinite(value):
            return (
                f"context.metrics.{metric}: {value!r} is not a finite number; omit the metric if it is unknown "
                "(principles that need it are then reported as undetermined)"
            )
        if isinstance(value, int) and abs(value) > sys.float_info.max:
            return f"context.metrics.{metric}: the value ({value.bit_length()} bits) is too large to evaluate; give a finite number"
        minimum = record.get("minimum")
        if minimum is not None and value < minimum:
            return f"context.metrics.{metric}: {value} is below the minimum {minimum} ({record.get('unit', 'no unit')})"
        return None

    def _system_id_problems(self, system_id: Any) -> list[str]:
        if system_id is None:
            return []
        if not isinstance(system_id, str):
            return [f"system_id must be a string or null, not {_json_type(system_id)}"]
        problems = [f"system_id: {error.message}" for error in self._system_id_validator.iter_errors(system_id)]
        if problems:
            return problems
        if self.overlay is None:
            return [
                f"system_id {system_id!r} was given, but the server was started without --overlay, so no system can be resolved; "
                "omit system_id or restart the server with --overlay"
            ]
        known = [system["system_id"] for system in self.overlay.get("systems", [])]
        if system_id not in known:
            hint = _hint(system_id, known, "lgrc_vocabulary")
            if system_id.lower() in _NULL_WORDS:
                hint += "; to evaluate without a system, omit system_id or send JSON null"
            return [f"system_id: unknown system {system_id!r} in overlay {self.overlay.get('org_name')!r}{hint}"]
        return []

    def evaluate_context(self, context: Any, system_id: Any = None) -> dict[str, Any]:
        """Tool ``lgrc_evaluate_context``: validate the context, then run the engine on it unchanged."""
        problems = self.context_problems(context, system_id)
        if problems:
            raise ToolInputError("invalid_context", problems)
        try:
            result = evaluate(self.graph, context, overlay=self.overlay, system_id=system_id, default_as_of=self._today())
        except ContextError as exc:  # a safety net: the checks above cover what the engine refuses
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

    def _evaluation_notes(self, context: dict[str, Any], system_id: Any, result: dict[str, Any]) -> list[str]:
        """What shaped the answer and is not in the evaluation itself (the engine reports everything else)."""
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
        as_of = _parse_date(result.get("evaluated_as_of_date"))
        if self._reference is not None and as_of is not None and as_of > self._reference:
            days = (as_of - self._reference).days
            notes.append(
                f"The evaluation date {as_of.isoformat()} is {days} day{'s' if days != 1 else ''} after the graph's reference date "
                f"{self._reference.isoformat()}. Obligations that arose or changed after {self._reference.isoformat()} may be "
                "missing from the graph; review_warnings lists the records whose scheduled review fell due before the evaluation date."
            )
        return notes

    def get_principle(self, principle_id: Any) -> dict[str, Any]:
        """Tool ``lgrc_get_principle``: one compiled principle with its citations resolved."""
        principle = self._require(principle_id, self.graph.principles, "principle_id", "principle", "lgrc_list_principles")
        verification = review_status(principle)
        compiled_status = principle.get("_compiled", {})
        controls = [
            # The engine treats a control as waivable only when it says waivable: true.
            {"control_id": item["control_id"], "type": bucket, "waivable": item.get("waivable") is True, "control": item.get("control")}
            for bucket, items in (principle.get("counsel") or {}).items()
            if isinstance(items, list)
            for item in items
        ]
        notes = [
            "Anchor summaries are Open LGRC paraphrases, not the official text; quote the official text at each citation's url.",
            "cited_text.status: 'authoritative' is a legally authoritative language version, 'translation' is not legally binding, "
            "'not_declared' means the source lists no language versions.",
        ]
        if not verification["verified"]:
            notes.append(
                f"Treat this principle as unverified: its maturity is {verification['maturity']!r} and its review method is "
                f"{verification['review_method'] or 'not recorded'!r}. Only a stable record with a qualified review counts as verified."
            )
        if compiled_status.get("ttl_status") == "overdue":
            notes.append("This principle was overdue for review on the graph's reference date; re-verify it before relying on it.")
        return self._envelope(
            "lgrc_get_principle",
            {
                "principle": {key: value for key, value in principle.items() if key != "_compiled"},
                "compiled_status": compiled_status,
                "verification": verification,
                "controls": controls,
                "citations": [self._citation(entry) for entry in principle.get("grounded_in", [])],
                "conflicts": sorted(
                    cid for cid, conflict in self.graph.conflicts.items() if principle_id in conflict.get("principles_in_tension", [])
                ),
                "notes": notes,
            },
        )

    def get_source(self, source_id: Any) -> dict[str, Any]:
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

    def check_conflict(self, principle_ids: Any) -> dict[str, Any]:
        """Tool ``lgrc_check_conflict``: recorded conflicts among the given principles, without choosing a path."""
        if isinstance(principle_ids, _RefusedJsonText):
            raise ToolInputError("invalid_argument", principle_ids.problems)
        if principle_ids is None:
            raise ToolInputError("invalid_argument", ["principle_ids is required: give a non-empty list of principle ids; see lgrc_list_principles"])
        if not isinstance(principle_ids, list) or not principle_ids or not all(isinstance(pid, str) for pid in principle_ids):
            given = _json_type(principle_ids)
            if isinstance(principle_ids, list):
                given = "an empty array" if not principle_ids else "an array holding a value that is not a string"
            raise ToolInputError(
                "invalid_argument", [f"principle_ids must be a non-empty list of principle ids, not {given}; see lgrc_list_principles"]
            )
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
        if not isinstance(code, str):
            return f"jurisdiction must be a string or null, not {_json_type(code)}"
        if code == self._wildcard or code in self._blocs or COUNTRY_CODE_RE.fullmatch(code):
            return None
        blocs = sorted(self._blocs)
        candidates = sorted({self._wildcard, *blocs, *self._known_codes})
        aliases = {alias: [target] for alias, target in self.jurisdiction_aliases.items()}
        hint = _hint(code, candidates, "lgrc_vocabulary", aliases)
        return f"jurisdiction: {code!r} is not an ISO 3166 code (DE, US-CA), a bloc ({', '.join(blocs)}) or {self._wildcard}{hint}"

    def list_principles(self, domain: Any = None, jurisdiction: Any = None) -> dict[str, Any]:
        """Tool ``lgrc_list_principles``: principles with their review status, optionally filtered by domain and jurisdiction."""
        problems = []
        if domain is not None:
            if not isinstance(domain, str):
                problems.append(f"domain must be a string or null, not {_json_type(domain)}")
            elif domain not in DOMAINS:
                problems.append(f"domain: unknown domain {domain!r}{_hint(domain, DOMAINS, 'lgrc_vocabulary')}")
        notices: list[str] = []
        code = None
        if jurisdiction is not None:
            problem = self._jurisdiction_problem(jurisdiction)
            if problem:
                problems.append(problem)
            else:
                # The engine reads aliases the same way, with the same notice (UK -> GB, UK-SCT -> GB-SCT).
                code = normalize_alias(jurisdiction, self.jurisdiction_aliases)
                if code != jurisdiction:
                    standard = "ISO 3166-2" if "-" in code else "ISO 3166-1"
                    notices.append(f"jurisdiction: {jurisdiction!r} was read as {code!r} ({standard})")
                if code != self._wildcard and not self.is_covered(code):
                    notices.append(
                        f"No principle in this graph is scoped to {code}; an empty result for {code} does not mean there are no obligations there"
                    )
        if problems:
            raise ToolInputError("invalid_argument", problems)
        rows = []
        for pid, principle in sorted(self.graph.principles.items()):
            jurisdictions = principle.get("applicability", {}).get("jurisdictions", [])
            if domain is not None and principle.get("domain") != domain:
                continue
            if code is not None and not jurisdiction_matches(jurisdictions, [code], self.graph.hierarchy):
                continue
            rows.append(
                {
                    "id": pid,
                    "title": principle.get("title"),
                    "domain": principle.get("domain"),
                    "jurisdictions": jurisdictions,
                    "deontic": (principle.get("rule") or {}).get("deontic"),
                    "status": principle.get("status", "active"),
                    **review_status(principle),
                }
            )
        return self._envelope(
            "lgrc_list_principles",
            {
                "filters": {"domain": domain, "jurisdiction": jurisdiction},
                "count": len(rows),
                "principles": rows,
                "jurisdiction_notices": notices,
            },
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
            "determinism": "An answer depends only on the graph (graph_digest), the overlay (overlay digest), the package "
            "version and the context. With context.as_of_date set, the same inputs always give the same answer.",
            "disclaimer": DISCLAIMER,
            "licenses": dict(LICENSES),
            "attribution": ATTRIBUTION,
        }


# Screening stdin for repeated keys ------------------------------------------------------------------------


def screen_jsonrpc_line(line: str, refusal_tool: str) -> str | None:
    """Check one line from the client before the MCP SDK parses it, and return the line the SDK should read.

    A line in which no object repeats a key is returned unchanged. The SDK would keep the last value of
    a repeated key and run the request on it, so a request that repeats a key is replaced by a call of
    ``refusal_tool`` with the same id and the problems found: :func:`build_server` answers that call with a
    refusal, and the original request is never run. Its id must be a string or an integer that is itself
    not repeated, so that the answer reaches the request the client sent. Any other message that repeats a
    key cannot be answered (a notification, a response, or a request whose id is repeated or of another
    type) and is dropped. So is a line that Python cannot read as JSON even leniently, because a line the
    server cannot check is never passed on; the SDK gives a line that is not JSON no answer either. Both
    are logged to stderr.
    """
    try:
        message, found = _read_json(line, strict=False, parse_int=_lenient_int)
    except (ValueError, RecursionError):
        logger.warning("Ignored a line of %d characters that is not JSON the server can read", len(line))
        return None
    if not found:
        return line

    def describe(location: _Location, key: str) -> str:
        where = f"in {_render_path(location)}" if location is not None else "at its top level"
        return f"the JSON-RPC message repeats the key {_short(key)} {where}; send each key once"

    problems = _repeated_key_problems(found, describe)
    at_top = {key for location, key in found if location is None}
    in_params = {key for location, key in found if location == (None, "params")}
    request_id = message.get("id") if isinstance(message, dict) else None
    answerable = (
        isinstance(message, dict)
        and "method" in message
        and "id" not in at_top
        and isinstance(request_id, int | str)
        and not isinstance(request_id, bool)
    )
    if not answerable:
        logger.warning("Ignored a JSON-RPC message that cannot be answered: %s", "; ".join(problems))
        return None
    params = message.get("params")
    tool = None
    if (
        message.get("method") == "tools/call"
        and not {"method", "params"} & at_top
        and isinstance(params, dict)
        and "name" not in in_params
        and isinstance(params.get("name"), str)
    ):
        tool = params["name"]
    logger.warning("Refused request %s: %s", _short(request_id), "; ".join(problems))
    refusal = {"tool": tool, "problems": problems}
    return json.dumps({"jsonrpc": "2.0", "id": request_id, "method": "tools/call", "params": {"name": refusal_tool, "arguments": refusal}})


class ScreenedStdin:
    """The lines of a text stream, each passed through :func:`screen_jsonrpc_line`, for the SDK's stdio transport.

    ``mcp.server.stdio.stdio_server(stdin=...)`` reads the client's messages from any async iterator of
    lines. Each line is read and screened in a worker thread (the SDK's own reader also reads stdin in a
    worker thread), so screening a long line does not block the event loop.
    """

    def __init__(self, stream: TextIO, refusal_tool: str) -> None:
        self._stream = stream
        self._refusal_tool = refusal_tool

    def __aiter__(self) -> ScreenedStdin:
        return self

    async def __anext__(self) -> str:
        import anyio.to_thread  # installed with the mcp extra, which is the only user of this class

        line = await anyio.to_thread.run_sync(self._next_line)
        if line is None:
            raise StopAsyncIteration
        return line

    def _next_line(self) -> str | None:
        """The next line the SDK should read, or None at the end of the stream."""
        while True:
            line = self._stream.readline()
            if not line:
                return None
            try:
                screened = screen_jsonrpc_line(line, self._refusal_tool)
            except Exception:  # a defect: a line that was not screened is never passed on
                logger.exception("Ignored a line the server failed to screen for repeated keys")
                continue
            if screened is not None:
                return screened


class _UnownedTextWrapper(io.TextIOWrapper):
    """A text layer that leaves the stream it reads open when it is closed or garbage collected."""

    def close(self) -> None:
        with contextlib.suppress(ValueError):
            self.detach()


def _tool_placeholder(name: str) -> Callable[[], dict[str, Any]]:
    """A function the SDK can register under ``name``; :func:`build_server` dispatches calls itself."""

    def tool() -> dict[str, Any]:
        raise RuntimeError(f"{name} is dispatched by the Open LGRC server's call_tool, never by the SDK")

    tool.__name__ = tool.__qualname__ = name
    return tool


def build_server(tools: LgrcTools) -> Any:
    """Wrap ``tools`` in an MCP server (MCP Python SDK 2.x) with six read-only tools and ``lgrc://about``.

    Each tool publishes the input schema of :attr:`LgrcTools.input_schemas`: its arguments from the
    request contract and ``additionalProperties: false``. The SDK does not validate or convert the
    arguments: the server's ``call_tool`` passes them unchanged to :meth:`LgrcTools.answer`, which
    checks everything and envelopes every answer and refusal.

    On stdio, every line passes :func:`screen_jsonrpc_line` first. A request that repeats a key becomes a
    call of a tool whose name is a secret of this process, so no client can call it. ``call_tool`` answers
    it with a ``repeated_key`` refusal when the request was a ``tools/call`` with one tool name, and with a
    JSON-RPC error (-32600, Invalid Request) otherwise. Raises :class:`ServerSetupError` when the ``mcp``
    extra is missing or does not provide what the server needs.
    """
    try:
        import anyio.to_thread
        from mcp.server.mcpserver import MCPServer
        from mcp.server.mcpserver.tools import Tool
        from mcp.server.stdio import stdio_server
        from mcp.shared.exceptions import MCPError
        from mcp.types import INVALID_REQUEST, CallToolResult, TextContent, ToolAnnotations
    except ImportError as exc:
        raise ServerSetupError("`lgrc mcp` needs the MCP Python SDK 2.x; install it with: pip install 'open-lgrc[mcp]'") from exc

    refusal_tool = f"open-lgrc-refusal-{secrets.token_hex(16)}"

    def tool_result(payload: dict[str, Any], is_error: bool) -> Any:
        text = json.dumps(payload, indent=2, ensure_ascii=False)
        return CallToolResult(content=[TextContent(type="text", text=text)], structured_content=payload, is_error=is_error)

    def refuse(arguments: dict[str, Any]) -> Any:
        """Answer a request that screen_jsonrpc_line replaced because it repeats a key."""
        problems = [str(problem) for problem in arguments.get("problems") or []]
        tool = arguments.get("tool")
        if isinstance(tool, str):
            return tool_result(tools.error_payload(tool, ToolInputError("repeated_key", problems)), True)
        raise MCPError(code=INVALID_REQUEST, message="; ".join(problems), data={"problems": problems})

    class LgrcServer(MCPServer):
        """An MCPServer whose tool calls bypass the SDK's argument model (it would drop unknown arguments)."""

        async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> Any:
            if name == refusal_tool:
                return refuse(arguments)
            payload, is_error = await anyio.to_thread.run_sync(tools.answer, name, arguments)
            return tool_result(payload, is_error)

        async def run_stdio_async(self) -> None:
            """Serve on stdio as MCPServer.run_stdio_async does, but read stdin through the repeated-key screen.

            With an explicit stdin, the SDK reads it as given and does not point file descriptor 0 at the
            null device while serving. No tool reads stdin or starts a process.
            """
            stdin = ScreenedStdin(_UnownedTextWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace"), refusal_tool)
            lowlevel = self._lowlevel_server
            async with stdio_server(stdin=stdin) as (read_stream, write_stream):
                await lowlevel.run(read_stream, write_stream, lowlevel.create_initialization_options())

    read_only = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
    registrations = (
        ("lgrc_vocabulary", "Open LGRC vocabulary", VOCABULARY_DESCRIPTION),
        ("lgrc_evaluate_context", "Evaluate a context", EVALUATE_DESCRIPTION),
        ("lgrc_get_principle", "Get a principle", GET_PRINCIPLE_DESCRIPTION),
        ("lgrc_get_source", "Get a source card", GET_SOURCE_DESCRIPTION),
        ("lgrc_check_conflict", "Check conflicts between principles", CHECK_CONFLICT_DESCRIPTION),
        ("lgrc_list_principles", "List principles", LIST_PRINCIPLES_DESCRIPTION),
    )
    registered = [
        Tool.from_function(
            _tool_placeholder(name), name=name, title=title, description=description, annotations=read_only, structured_output=True
        ).model_copy(update={"parameters": tools.input_schemas[name]})
        for name, title, description in registrations
    ]
    server = LgrcServer("open-lgrc", title="Open LGRC", instructions=INSTRUCTIONS, version=__version__, log_level="WARNING", tools=registered)
    # run_stdio_async needs the SDK's low-level server; check now, so that a changed SDK stops the server at start-up.
    lowlevel = getattr(server, "_lowlevel_server", None)
    if not all(callable(getattr(lowlevel, method, None)) for method in ("run", "create_initialization_options")):
        raise ServerSetupError(
            "the installed MCP Python SDK does not provide the low-level server that `lgrc mcp` reads stdin through; "
            "install a supported version with: pip install 'open-lgrc[mcp]'"
        )

    def about() -> str:
        return json.dumps(tools.about(), indent=2, ensure_ascii=False)

    server.resource(
        ABOUT_URI,
        name="about",
        title="About this Open LGRC graph",
        description="Counts, reference date, graph digest, package version, licenses and disclaimer of the graph this server serves.",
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
        help="directory holding the Open LGRC JSON schemas (default: the workspace whose dist/ holds the graph, then this package's source checkout)",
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
    print(
        f"open-lgrc MCP server {__version__}: graph {tools.graph.digest} (reference date {tools.reference_date}), "
        f"schemas {tools.schemas_dir}{overlay}; serving on stdio",
        file=sys.stderr,
    )
    try:
        server.run("stdio")
    except KeyboardInterrupt:
        return 130
    return 0
