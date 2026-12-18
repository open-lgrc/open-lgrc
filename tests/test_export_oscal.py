"""OSCAL catalog export: conformance to the official NIST schema, fidelity to the engine, input checks and determinism.

The official OSCAL JSON schemas are draft-07 and use Unicode property escapes such as ``\\p{L}``,
which Python's ``re`` cannot compile, so stock jsonschema cannot apply them. ``OscalValidator``
extends Draft7Validator with a ``pattern`` keyword implemented with the ``regex`` module.
``ecma_to_python`` rewrites the ECMA-262 constructs that mean something else in Python, so the
validator is not more lenient than the JSON Schema specification for the patterns the schema uses:
``$`` matches only at the end of the input, ``.`` never matches a line terminator, and ``\\s``,
``\\S``, ``\\d`` and ``\\w`` keep their ECMA-262 meaning (ECMA-262 white space includes U+FEFF and
leaves out U+001C to U+001F and U+0085). It refuses the constructs it does not translate.

jsonschema checks the ``date-time``, ``uri`` and ``uri-reference`` formats only when optional
packages are installed, and they are not dependencies of this project. ``instance_format_checker``
implements them from RFC 3339 and RFC 3986, and the validator uses it.
"""

from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import re
import shutil
import unicodedata
import uuid
from collections.abc import Callable, Iterator
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
import regex
from jsonschema import Draft7Validator, Draft202012Validator, FormatChecker, ValidationError, validators

from conftest import REF_DATE, ROOT, compile_errors, read_yaml, write_yaml
from open_lgrc import cli
from open_lgrc.constants import APPETITES, OPEN_LGRC_NAMESPACE
from open_lgrc.engine import Graph, conflict_safeguard_ids, evaluate, principle_controls
from open_lgrc.export import oscal

FIXTURES = ROOT / "tests" / "fixtures" / "oscal"
SCHEMA_PATH = FIXTURES / "oscal_catalog_schema.json"
GRAPH_PATH = ROOT / "dist" / "lgrc-graph.json"
DOCS_PATH = ROOT / "docs" / "interop" / "oscal.md"
CONFLICT_ID = "conflict.priv-vs-ai-bias"

# SHA-256 of oscal_catalog_schema.json, identical to the digest GitHub publishes for the v1.2.3
# release asset. A schema update must update this value and tests/fixtures/oscal/README.md.
SCHEMA_SHA256 = "ab95836e9e8dfeb6fde80007f6cc76fa3192f595d427c751a3f3923c3f474fc2"

NS = oscal.LGRC_NS

# ECMA-262 '.' matches anything except a line terminator.
_ECMA_DOT = r"[^\n\r\N{LINE SEPARATOR}\N{PARAGRAPH SEPARATOR}]"
# ECMA-262 white space and line terminators: what '\s' matches in a JSON Schema pattern.
_ECMA_SPACE = (
    r"\t\n\x0b\x0c\r \xa0\N{OGHAM SPACE MARK}\N{EN QUAD}-\N{HAIR SPACE}\N{LINE SEPARATOR}\N{PARAGRAPH SEPARATOR}"
    r"\N{NARROW NO-BREAK SPACE}\N{MEDIUM MATHEMATICAL SPACE}\N{IDEOGRAPHIC SPACE}\N{ZERO WIDTH NO-BREAK SPACE}"
)
_ECMA_SHORTHANDS = {"s": _ECMA_SPACE, "d": "0-9", "w": "A-Za-z0-9_"}


def ecma_to_python(pattern: str) -> str:
    """Rewrite an ECMA-262 pattern so the ``regex`` module matches it the way JSON Schema does.

    Outside character classes, ``$`` becomes ``\\Z`` (Python's ``$`` also matches before a final
    newline) and ``.`` becomes a class without line terminators (Python's ``.`` matches ``\\r``).
    ``\\s``, ``\\d`` and ``\\w`` and their negations become explicit ECMA-262 classes, because
    Python's are Unicode-aware and its ``\\s`` differs from ECMA-262's. Word boundaries and negated
    shorthands inside a class are refused rather than translated approximately. Other escapes and
    character classes are copied unchanged.
    """
    out: list[str] = []
    in_class = False
    i = 0
    while i < len(pattern):
        char = pattern[i]
        if char == "\\" and i + 1 < len(pattern):
            escape = pattern[i + 1]
            if escape.lower() in _ECMA_SHORTHANDS:
                body = _ECMA_SHORTHANDS[escape.lower()]
                if not in_class:
                    out.append(f"[^{body}]" if escape.isupper() else f"[{body}]")
                elif escape.isupper():
                    raise ValueError(f"a negated shorthand inside a character class is not translated: {pattern!r}")
                else:
                    out.append(body)
            elif escape in "bB" and not in_class:
                raise ValueError(f"word boundaries are not translated: {pattern!r}")
            else:
                out.append(pattern[i : i + 2])
            i += 2
            continue
        if in_class:
            in_class = char != "]"
            out.append(char)
        elif char == "[":
            in_class = True
            out.append(char)
        elif char == ".":
            out.append(_ECMA_DOT)
        elif char == "$":
            out.append(r"\Z")
        else:
            out.append(char)
        i += 1
    return "".join(out)


@cache
def _compiled_pattern(pattern: str) -> regex.Pattern:
    return regex.compile(ecma_to_python(pattern))


def _pattern_keyword(validator: Any, pattern: str, instance: Any, schema: dict[str, Any]) -> Iterator[ValidationError]:
    if validator.is_type(instance, "string") and _compiled_pattern(pattern).search(instance) is None:
        yield ValidationError(f"{instance!r} does not match {pattern!r}")


OscalValidator = validators.extend(Draft7Validator, {"pattern": _pattern_keyword})

# RFC 3986, appendix A. IP literals are only checked for their characters; no export contains one.
_PCT = r"%[0-9A-Fa-f]{2}"
_UNRESERVED = r"A-Za-z0-9\-._~"
_SUB_DELIMS = r"!$&'()*+,;="
_PCHAR = rf"(?:[{_UNRESERVED}{_SUB_DELIMS}:@]|{_PCT})"
_AUTHORITY = (
    rf"(?:(?:[{_UNRESERVED}{_SUB_DELIMS}:]|{_PCT})*@)?"
    rf"(?:\[(?:[0-9A-Fa-f:.]+|v[0-9A-Fa-f]+\.[{_UNRESERVED}{_SUB_DELIMS}:]+)\]|(?:[{_UNRESERVED}{_SUB_DELIMS}]|{_PCT})*)"
    r"(?::[0-9]*)?"
)
_PATH_ABEMPTY = rf"(?:/{_PCHAR}*)*"
_PATH_ABSOLUTE = rf"/(?:{_PCHAR}+(?:/{_PCHAR}*)*)?"
_PATH_ROOTLESS = rf"{_PCHAR}+(?:/{_PCHAR}*)*"
_PATH_NOSCHEME = rf"(?:[{_UNRESERVED}{_SUB_DELIMS}@]|{_PCT})+(?:/{_PCHAR}*)*"
_QUERY_AND_FRAGMENT = rf"(?:\?(?:{_PCHAR}|[/?])*)?(?:#(?:{_PCHAR}|[/?])*)?"
URI_RE = re.compile(rf"[A-Za-z][A-Za-z0-9+\-.]*:(?://{_AUTHORITY}{_PATH_ABEMPTY}|{_PATH_ABSOLUTE}|{_PATH_ROOTLESS}|){_QUERY_AND_FRAGMENT}")
RELATIVE_REF_RE = re.compile(rf"(?://{_AUTHORITY}{_PATH_ABEMPTY}|{_PATH_ABSOLUTE}|{_PATH_NOSCHEME}|){_QUERY_AND_FRAGMENT}")
# RFC 3339, section 5.6.
_DATE_TIME_RE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})[Tt]([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.[0-9]+)?(?:[Zz]|[+-]([0-9]{2}):([0-9]{2}))")


def _is_date_time(value: str) -> bool:
    match = _DATE_TIME_RE.fullmatch(value)
    if not match:
        return False
    dt.date(int(match[1]), int(match[2]), int(match[3]))
    hour, minute, second = int(match[4]), int(match[5]), int(match[6])
    offset_ok = match[7] is None or (int(match[7]) <= 23 and int(match[8]) <= 59)
    return hour <= 23 and minute <= 59 and second <= 60 and offset_ok


def instance_format_checker() -> FormatChecker:
    """Format checker for catalogs: jsonschema's own checks plus date-time, uri and uri-reference."""
    checker = FormatChecker()
    checker.checks("date-time", raises=ValueError)(lambda value: not isinstance(value, str) or _is_date_time(value))
    checker.checks("uri")(lambda value: not isinstance(value, str) or bool(URI_RE.fullmatch(value)))
    checker.checks("uri-reference")(lambda value: not isinstance(value, str) or bool(URI_RE.fullmatch(value) or RELATIVE_REF_RE.fullmatch(value)))
    return checker


def schema_format_checker() -> FormatChecker:
    """Draft-07 format checker whose 'regex' format accepts the Unicode-aware OSCAL patterns."""
    checker = FormatChecker(Draft7Validator.FORMAT_CHECKER.checkers)

    @checker.checks("regex", raises=(regex.error, ValueError))
    def is_regex(instance: object) -> bool:
        if isinstance(instance, str):
            _compiled_pattern(instance)
        return True

    return checker


@pytest.fixture(scope="module")
def schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def validator(schema):
    return OscalValidator(schema, format_checker=instance_format_checker())


@pytest.fixture(scope="module")
def graph_file() -> tuple[dict[str, Any], str]:
    return oscal.load_compiled_graph(GRAPH_PATH)


@pytest.fixture(scope="module")
def graph(graph_file) -> dict[str, Any]:
    return graph_file[0]


@pytest.fixture(scope="module")
def document(graph_file) -> dict[str, Any]:
    compiled, digest = graph_file
    return oscal.build_catalog(compiled, graph_digest=digest)


def schema_errors(validator, document: dict[str, Any]) -> list[str]:
    return [f"{list(e.absolute_path)}: {e.message}" for e in validator.iter_errors(document)]


def walk(node: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Every group, control and part below ``node``, depth first."""
    for key in ("groups", "controls", "parts"):
        for child in node.get(key, []):
            yield child
            yield from walk(child)


def iter_controls(node: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Every control below ``node`` (groups and nested controls are followed, parts are not)."""
    for group in node.get("groups", []):
        yield from iter_controls(group)
    for control in node.get("controls", []):
        yield control
        yield from iter_controls(control)


def iter_parts(node: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Every part of ``node``, including parts of parts, but not the parts of child controls."""
    for part in node.get("parts", []):
        yield part
        yield from iter_parts(part)


def controls_by_class(document: dict[str, Any], cls: str) -> dict[str, dict[str, Any]]:
    return {control["id"]: control for control in iter_controls(document["catalog"]) if control.get("class") == cls}


def prop_values(obj: dict[str, Any], name: str, ns: str | None = NS) -> list[str]:
    return [p["value"] for p in obj.get("props", []) if p["name"] == name and p.get("ns") == ns]


def child_parts(obj: dict[str, Any], name: str) -> list[dict[str, Any]]:
    return [p for p in obj.get("parts", []) if p["name"] == name]


def all_links(document: dict[str, Any]) -> Iterator[dict[str, Any]]:
    for group in document["catalog"]["groups"]:
        for node in [group, *walk(group)]:
            yield from node.get("links", [])


def resource_of(document: dict[str, Any], source_id: str) -> dict[str, Any]:
    (resource,) = [r for r in document["catalog"]["back-matter"]["resources"] if prop_values(r, "source-id") == [source_id]]
    return resource


def changed_graph(graph: dict[str, Any], change: Callable[[dict[str, Any]], Any]) -> Any:
    """A deep copy of ``graph`` after ``change``; a change that returns a value replaces the copy."""
    copied = copy.deepcopy(graph)
    result = change(copied)
    return copied if result is None else result


def export_with_cli(tmp_path: Path, capsys, graph: Any) -> tuple[int, str, Path]:
    """Write ``graph`` to a file, run ``lgrc export oscal-catalog`` on it, return (exit code, stderr, output)."""
    graph_path = tmp_path / "graph.json"
    graph_path.write_text(json.dumps(graph, indent=2) + "\n", encoding="utf-8")
    output = tmp_path / "out" / "catalog.json"
    code = cli.main(["export", "oscal-catalog", "--graph", str(graph_path), "--output", str(output)])
    return code, capsys.readouterr().err, output


def saas_context(**changes: Any) -> dict[str, Any]:
    """The context of evals/eval.saas-llm-eu-il.yaml, which makes conflict.priv-vs-ai-bias active."""
    context = copy.deepcopy(read_yaml(ROOT / "evals" / "eval.saas-llm-eu-il.yaml")["system_context"])
    context.update(changes)
    return context


# The vendored schema and the validator ------------------------------------------------------------


def test_vendored_schema_is_the_pinned_official_release(schema):
    assert hashlib.sha256(SCHEMA_PATH.read_bytes()).hexdigest() == SCHEMA_SHA256
    assert schema["$id"] == f"http://csrc.nist.gov/ns/oscal/{oscal.OSCAL_VERSION}/oscal-catalog-schema.json"
    readme = (FIXTURES / "README.md").read_text(encoding="utf-8")
    assert f"v{oscal.OSCAL_VERSION}" in readme
    assert SCHEMA_SHA256 in readme


def test_vendored_schema_is_a_valid_draft_07_schema(schema):
    Draft7Validator.check_schema(schema, format_checker=schema_format_checker())


def test_pattern_keyword_follows_json_schema_semantics(schema):
    definitions = schema["definitions"]
    token = OscalValidator(definitions["TokenDatatype"])
    assert token.is_valid("priv.data-minimization")
    assert token.is_valid("Ünïcode_1.x")  # \p{L} and \p{N} are honored
    assert not token.is_valid("1st.control")  # a token cannot start with a digit
    assert not token.is_valid("-x.y")

    line = OscalValidator(definitions["MarkupLineDatatype"])
    assert line.is_valid("A single line")
    assert not line.is_valid("A trailing newline\n")  # '$' is end of input, as in ECMA-262

    string = OscalValidator(definitions["StringDatatype"])
    assert string.is_valid("a b")
    assert not string.is_valid("a\rb")  # '.' excludes line terminators, as in ECMA-262
    assert not string.is_valid(" padded")
    assert not string.is_valid("\N{ZERO WIDTH NO-BREAK SPACE}x")  # U+FEFF is white space in ECMA-262, though not in Python
    assert not string.is_valid("x\N{IDEOGRAPHIC SPACE}")
    assert string.is_valid("\x85x\x1c")  # U+0085 and U+001C are white space in Python, not in ECMA-262
    assert string.is_valid("a\N{NO-BREAK SPACE}b")  # white space inside a value is allowed

    assert ecma_to_python(r"^[.$](a.b)$") == r"^[.$](a" + _ECMA_DOT + r"b)\Z"
    assert ecma_to_python(r"^\S(.*\S)?$") == rf"^[^{_ECMA_SPACE}]({_ECMA_DOT}*[^{_ECMA_SPACE}])?\Z"
    assert ecma_to_python(r"[\s\d]\w") == rf"[{_ECMA_SPACE}0-9][A-Za-z0-9_]"
    with pytest.raises(ValueError, match="word boundaries"):
        ecma_to_python(r"\bword")
    with pytest.raises(ValueError, match="negated shorthand"):
        ecma_to_python(r"[\S]")


def test_ecma_white_space_is_the_space_separators_and_eight_more_characters():
    # ECMA-262: WhiteSpace is TAB, VT, FF, ZWNBSP and the Unicode category Zs; LineTerminator is
    # LF, CR, LS and PS. All of them are in the Basic Multilingual Plane.
    space_separators = {chr(c) for c in range(0x110000) if unicodedata.category(chr(c)) == "Zs"}
    expected = space_separators | set("\t\x0b\x0c\N{ZERO WIDTH NO-BREAK SPACE}\n\r\N{LINE SEPARATOR}\N{PARAGRAPH SEPARATOR}")
    pattern = _compiled_pattern(r"^\s$")
    assert {chr(c) for c in range(0x10000) if pattern.search(chr(c))} == expected


def test_the_validator_understands_every_pattern_and_format_in_the_schema(schema):
    patterns, formats = set(), set()
    stack: list[Any] = [schema]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if isinstance(node.get("pattern"), str):
                patterns.add(node["pattern"])
            if isinstance(node.get("format"), str):
                formats.add(node["format"])
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    for pattern in patterns:
        _compiled_pattern(pattern)  # raises on a construct ecma_to_python does not translate
    assert formats == {"date-time", "email", "uri", "uri-reference"}
    assert formats <= set(instance_format_checker().checkers)


@pytest.mark.parametrize(
    ("fmt", "value", "valid"),
    [
        ("uri", "urn:open-lgrc:ns:oscal", True),
        ("uri", "http://csrc.nist.gov/ns/rmf", True),
        ("uri", "https://eur-lex.europa.eu/eli/reg/2016/679/oj/eng", True),
        ("uri", "#fragment-only", False),
        ("uri", "https://example.test/a|b", False),
        ("uri", "https://example.test/\N{HEBREW LETTER HET}\N{HEBREW LETTER VAV}\N{HEBREW LETTER QOF}", False),
        ("uri-reference", "#priv.data-minimization", True),
        ("uri-reference", "#98e39bec-1315-549f-8f33-318523d8109c", True),
        ("uri-reference", "https://example.test/a%7Cb?q=1#f", True),
        ("uri-reference", "https://example.test/a|b", False),
        ("uri-reference", "https://example.test/a%zz", False),
        ("uri-reference", "https://example.test/a#b#c", False),
        ("date-time", "2026-12-15T00:00:00Z", True),
        ("date-time", "2026-12-15T00:00:00+02:00", True),
        ("date-time", "2026-02-30T00:00:00Z", False),
        ("date-time", "2026-12-15", False),
    ],
)
def test_format_checks_follow_the_rfcs(fmt, value, valid):
    assert instance_format_checker().conforms(value, fmt) is valid


# Conformance -------------------------------------------------------------------------------------


def test_export_of_the_committed_graph_conforms_to_the_official_schema(validator, document):
    assert schema_errors(validator, document) == []


def test_export_of_an_in_memory_graph_conforms_and_digests_like_lgrc_build(validator, baseline):
    document = oscal.build_catalog(copy.deepcopy(baseline))
    assert schema_errors(validator, document) == []
    expected = "sha256:" + hashlib.sha256(cli.render_graph(baseline).encode("utf-8")).hexdigest()
    assert prop_values(document["catalog"]["metadata"], "graph-digest") == [expected]


def test_metadata_is_derived_from_the_graph_not_the_clock(document, graph):
    metadata = document["catalog"]["metadata"]
    assert metadata["last-modified"] == f"{graph['reference_date']}T00:00:00Z"
    assert re.fullmatch(rf"{graph['reference_date']}\+[0-9a-f]{{12}}", metadata["version"])
    assert metadata["oscal-version"] == oscal.OSCAL_VERSION
    # The digest is the one the engine reports as graph_digest for the same file.
    assert prop_values(metadata, "graph-digest") == [cli.load_graph(GRAPH_PATH).digest]


def test_ids_are_unique_and_every_control_has_a_statement(document):
    ids = [node["id"] for group in document["catalog"]["groups"] for node in [group, *walk(group)] if "id" in node]
    assert len(ids) == len(set(ids))
    controls = list(iter_controls(document["catalog"]))
    assert controls
    for control in controls:
        statements = [p for p in child_parts(control, "statement") if "ns" not in p]
        assert len(statements) == 1, control["id"]


def test_local_links_resolve_like_oscal_requires(document):
    controls = {control["id"] for control in iter_controls(document["catalog"])}
    resources = {r["uuid"] for r in document["catalog"]["back-matter"]["resources"]}
    links = list(all_links(document))
    assert links
    for link in links:
        assert link["href"].startswith("#"), link
        assert "media-type" not in link  # a local reference has no media type
        target = link["href"][1:]
        assert target in (resources if link["rel"] == "reference" else controls), link


def test_every_control_the_engine_requires_is_a_control_in_the_catalog(document):
    # The engine's required_controls are counsel control and safeguard ids; OSCAL tools must find them.
    graph = cli.load_graph(GRAPH_PATH)
    controls = {control["id"]: control for control in iter_controls(document["catalog"])}
    required: set[str] = set()
    for path in sorted((ROOT / "evals").glob("*.yaml")):
        context = read_yaml(path).get("system_context")
        if isinstance(context, dict):
            required |= set(evaluate(graph, context, default_as_of=REF_DATE)["required_controls"])
    assert required
    assert required <= set(controls)
    assert {controls[control_id]["class"] for control_id in required} <= {"counsel-control", "conflict-safeguard"}


# Completeness ------------------------------------------------------------------------------------


def test_every_principle_and_counsel_control_is_exported(document, graph):
    principles = controls_by_class(document, "principle")
    assert set(principles) == set(graph["principles"])
    for pid, principle in graph["principles"].items():
        control = principles[pid]
        assert prop_values(control, "principle-uuid") == [principle["uuid"]]
        assert prop_values(control, "deontic") == [principle["rule"]["deontic"]]
        assert prop_values(control, "consensus") == [principle["consensus"]]
        assert prop_values(control, "maturity") == [principle.get("maturity", "community")]
        assert prop_values(control, "severity") == [principle["risk_profile"]["severity"]]
        assert prop_values(control, "jurisdiction") == sorted(principle["applicability"]["jurisdictions"])
        assert prop_values(control, "review-status") == [principle["_compiled"]["ttl_status"]]

        (statement,) = child_parts(control, "statement")
        assert statement["prose"] == principle["rule"]["summary"]
        assert [item["prose"] for item in statement.get("parts", [])] == principle["rule"].get("non_negotiables", [])
        readings = {p["class"]: p["prose"] for g in child_parts(control, "guidance") for p in g["parts"]}
        assert readings == {a: principle["rule"]["interpretations"][a] for a in APPETITES if a in principle["rule"].get("interpretations", {})}

        sources = {link["href"] for link in control["links"] if link["rel"] == "reference"}
        assert sources == {f"#{oscal.resource_uuid(g['source_id'])}" for g in principle["grounded_in"]}

        expected = principle_controls(principle)
        children = {c["id"]: c for c in control.get("controls", [])}
        assert set(children) == set(expected)
        for control_id, item in expected.items():
            child = children[control_id]
            assert child["class"] == "counsel-control"
            assert prop_values(child, "waivable") == ["true" if item["waivable"] else "false"]
            assert prop_values(child, "role") == sorted(item.get("roles", []))
            assert prop_values(child, "effort") == ([item["effort"]] if "effort" in item else [])
            layers = [layer for layer in oscal.COUNSEL_LAYERS if item in principle["counsel"].get(layer, [])]
            assert prop_values(child, "layer") == layers
            (child_statement,) = child_parts(child, "statement")
            assert child_statement["prose"] == item["control"]
            (method,) = child_parts(child, "assessment-method")
            assert prop_values(method, "method", ns=oscal.RMF_NS) == ["EXAMINE"]
            objects = method["parts"][0]["prose"].splitlines()
            assert objects == [f"- {entry}" for entry in item["evidence"]]


def test_every_conflict_and_safeguard_is_exported_as_conditional(document, graph):
    conflicts = controls_by_class(document, "conflict")
    assert set(conflicts) == set(graph["conflicts"])
    conflict_group = next(g for g in document["catalog"]["groups"] if g["id"] == oscal.CONFLICTS_GROUP_ID)
    assert {c["id"] for c in conflict_group["controls"]} == set(graph["conflicts"])
    for cid, conflict in graph["conflicts"].items():
        control = conflicts[cid]
        assert prop_values(control, "status", ns=None) == ["conditional"]
        assert prop_values(control, "conflict-uuid") == [conflict["uuid"]]
        assert prop_values(control, "review-status") == [conflict["_compiled"]["ttl_status"]]
        tension = {link["href"][1:] for link in control["links"] if link["text"] == "principle in tension"}
        assert tension == set(conflict["principles_in_tension"])
        paths = {p["title"] for p in child_parts(control, "resolution-path")}
        assert paths == {path["path_id"] for path in conflict["resolution_paths"]}

        safeguards = {c["id"]: c for c in control["controls"]}
        assert set(safeguards) == conflict_safeguard_ids(conflict)
        for safeguard in safeguards.values():
            assert safeguard["class"] == "conflict-safeguard"
            assert prop_values(safeguard, "status", ns=None) == ["conditional"]
            assert prop_values(safeguard, "resolution-path")


def test_every_source_is_a_back_matter_resource(document, graph):
    resources = {r["uuid"]: r for r in document["catalog"]["back-matter"]["resources"]}
    assert len(resources) == len(graph["sources"])
    for sid, source in graph["sources"].items():
        # One stable UUID per source id, so references survive re-exports.
        resource = resources[str(uuid.uuid5(OPEN_LGRC_NAMESPACE, f"oscal-resource:{sid}"))]
        assert resource["title"] == source["title"]
        assert prop_values(resource, "source-id") == [sid]
        assert prop_values(resource, "type", ns=None) == [oscal.OSCAL_RESOURCE_TYPES[source["type"]]]
        assert prop_values(resource, "source-type") == [source["type"]]
        assert prop_values(resource, "authority-level") == [source["authority_level"]]
        assert prop_values(resource, "jurisdiction") == [source["jurisdiction"]]
        assert prop_values(resource, "status") == [source["status"]]
        # What the engine warns about at evaluation time is visible in the catalog too.
        assert prop_values(resource, "drift-status") == [source["_compiled"]["drift_status"]]
        assert prop_values(resource, "review-status") == [source["_compiled"]["ttl_status"]]
        assert prop_values(resource, "unofficial-translation") == [str(source["_compiled"]["has_unofficial_translation"]).lower()]
        assert resource["rlinks"] == [{"href": source["canonical_url"]}]
        url = urlsplit(resource["rlinks"][0]["href"])
        assert url.scheme == "https" and url.netloc


# Fidelity to the engine --------------------------------------------------------------------------


# The engine's escalation conditions for one active conflict, in the order of oscal.ESCALATION_RULES:
# the words each exported rule must contain, and the condition read from the engine's result.
ENGINE_ESCALATION_CONDITIONS: tuple[tuple[str, Callable[[dict[str, Any], dict[str, Any]], bool]], ...] = (
    ("No resolution path matches", lambda conflict, result: not conflict["selected_paths"]),
    ("risk appetite is conservative", lambda conflict, result: conflict["effective_appetite"] == "conservative"),
    ("`conditional_hold_with_escalation`", lambda conflict, result: "conditional_hold_with_escalation" in result["matched_resolution_modes"]),
)


def test_conflict_statements_list_the_engine_escalation_rules(document, graph):
    assert len(oscal.ESCALATION_RULES) == len(ENGINE_ESCALATION_CONDITIONS)
    for rule, (words, _) in zip(oscal.ESCALATION_RULES, ENGINE_ESCALATION_CONDITIONS, strict=True):
        assert words in rule
    for cid, conflict in graph["conflicts"].items():
        (statement,) = child_parts(controls_by_class(document, "conflict")[cid], "statement")
        items = statement["parts"]
        assert [p["prose"] for p in items if p["class"] == "escalation-rule"] == list(oscal.ESCALATION_RULES)
        assert [p["prose"] for p in items if p["class"] == "escalation-trigger"] == [
            f"Escalation trigger, as the record words it: {conflict['escalation_trigger']}"
        ]
        assert "which the engine does not evaluate" in statement["prose"]
        assert "`potential_conflicts`" in statement["prose"]
        assert "conservative when neither states one" in statement["prose"]


def _hold_becomes_override(graph: dict[str, Any]) -> None:
    graph["conflicts"][CONFLICT_ID]["resolution_paths"][0]["resolution_mode"] = "override"


def _carveout_becomes_hold(graph: dict[str, Any]) -> None:
    graph["conflicts"][CONFLICT_ID]["resolution_paths"][1]["resolution_mode"] = "conditional_hold_with_escalation"


def _carveout_moves_to_us(graph: dict[str, Any]) -> None:
    graph["conflicts"][CONFLICT_ID]["resolution_paths"][1]["applies_to_jurisdictions"] = ["US"]


BALANCED = {"domain_overrides": {"privacy": "balanced", "ai-governance": "balanced"}}


@pytest.mark.parametrize(
    ("change", "context_changes", "expected_rules"),
    [
        pytest.param(None, {}, {1, 2}, id="conservative-hold"),
        pytest.param(_hold_becomes_override, {}, {1}, id="conservative-override"),
        pytest.param(None, BALANCED, set(), id="balanced-carveout"),
        pytest.param(_carveout_becomes_hold, BALANCED, {2}, id="balanced-hold"),
        pytest.param(_carveout_moves_to_us, BALANCED, {0}, id="no-path-matches"),
    ],
)
def test_the_engine_escalates_exactly_when_an_exported_escalation_rule_holds(graph, change, context_changes, expected_rules):
    """Each ESCALATION_RULES entry alone makes the engine escalate, and without one it does not."""
    changed = changed_graph(graph, change) if change else graph
    result = evaluate(Graph.from_compiled(changed), saas_context(**context_changes), default_as_of=REF_DATE)
    (conflict,) = result["matched_conflicts"]
    holding = {index for index, (_, holds) in enumerate(ENGINE_ESCALATION_CONDITIONS) if holds(conflict, result)}
    assert holding == expected_rules
    assert result["escalation_required"] is bool(holding)


def test_applicability_part_describes_what_the_engine_evaluates(graph):
    changed = copy.deepcopy(graph)
    changed["principles"]["ai.bias-monitoring"]["applicability"]["sectors"] = ["health"]
    document = oscal.build_catalog(changed)

    (part,) = child_parts(controls_by_class(document, "principle")["ai.bias-monitoring"], "applicability")
    conditions, after = part["prose"].split("It applies when all of these hold:\n\n")[1].split("\n\n", 1)
    assert "  - eu.ai-act.2024: status in_force, effective from 2024-08-01; Art. 10(5) from 2026-08-02" in conditions.splitlines()
    assert "(`unknown_nexus_principles`), not inapplicable" in conditions
    assert "Sectors" not in conditions  # informational, not a condition
    assert after.endswith("Sectors, for information only (the engine does not evaluate them): health.")

    (part,) = child_parts(controls_by_class(document, "principle")["ets.sanctions-50pct-screening"], "applicability")
    assert "- Thresholds, all of: sanctioned_ownership_pct >= 50." in part["prose"]
    assert "(`unknown_threshold_principles`), not inapplicable" in part["prose"]

    # Only groundings that mandate the principle count; nist.privacy.1.0 merely implements it.
    (part,) = child_parts(controls_by_class(document, "principle")["priv.data-minimization"], "applicability")
    listed = [line.split(":")[0].removeprefix("  - ") for line in part["prose"].splitlines() if line.startswith("  - ")]
    assert listed == ["eu.gdpr.2016", "uk.uk-gdpr.2018"]


def test_only_mandating_groundings_keep_a_principle_in_effect(graph):
    context = saas_context(**BALANCED)
    assert "priv.data-minimization" in evaluate(Graph.from_compiled(graph), context, default_as_of=REF_DATE)["matched_principles"]
    changed = copy.deepcopy(graph)
    for source_id in ("eu.gdpr.2016", "uk.uk-gdpr.2018"):
        changed["sources"][source_id]["status"] = "repealed"
    assert changed["sources"]["nist.privacy.1.0"]["status"] == "in_force"
    assert "priv.data-minimization" not in evaluate(Graph.from_compiled(changed), context, default_as_of=REF_DATE)["matched_principles"]


def test_the_engine_ignores_sectors_and_honors_provision_effective_dates(graph):
    """The two applicability claims the export makes beyond the conditions themselves."""
    context = saas_context(**BALANCED)
    base = evaluate(Graph.from_compiled(graph), context, default_as_of=REF_DATE)
    assert "ai.bias-monitoring" in base["matched_principles"]

    with_sectors = copy.deepcopy(graph)
    with_sectors["principles"]["ai.bias-monitoring"]["applicability"]["sectors"] = ["no_such_sector"]
    assert evaluate(Graph.from_compiled(with_sectors), context, default_as_of=REF_DATE)["matched_principles"] == base["matched_principles"]

    # ai.bias-monitoring is grounded in Art. 10(5) of the AI Act, effective from 2026-08-02.
    before = evaluate(Graph.from_compiled(graph), {**context, "as_of_date": "2026-08-01"})
    on_the_day = evaluate(Graph.from_compiled(graph), {**context, "as_of_date": "2026-08-02"})
    assert "ai.bias-monitoring" not in before["matched_principles"]
    assert "ai.bias-monitoring" in on_the_day["matched_principles"]


def test_source_remarks_give_the_effective_date_of_each_provision(document, graph):
    for sid, source in graph["sources"].items():
        remarks = resource_of(document, sid)["remarks"]
        for anchor in source.get("anchors", []):
            effective = f", effective from {anchor['effective_date']}" if anchor.get("effective_date") else ""
            assert f"(`{anchor['anchor_id']}`){effective}: " in remarks
        if source.get("phased_dates"):
            assert "Phased application dates, for information only (the engine does not evaluate them):" in remarks


def test_resolution_paths_and_safeguards_follow_the_order_the_engine_tries_paths(graph):
    changed = copy.deepcopy(graph)
    conflict = changed["conflicts"][CONFLICT_ID]
    first, second = conflict["resolution_paths"]
    shared = copy.deepcopy(first["required_safeguards"][0])
    second["required_safeguards"].append(shared)
    first["priority"], second["priority"] = second["priority"], first["priority"]
    # Let both paths match, so the engine reports the order in which it selects them.
    conflict["evaluation_strategy"] = "all_matching"
    for path in conflict["resolution_paths"]:
        path["risk_appetite_match"] = list(APPETITES)

    control = controls_by_class(oscal.build_catalog(changed), "conflict")[CONFLICT_ID]
    exported_order = [part["title"] for part in child_parts(control, "resolution-path")]
    assert exported_order == [second["path_id"], first["path_id"]]
    safeguard = next(c for c in control["controls"] if c["id"] == shared["safeguard_id"])
    assert prop_values(safeguard, "resolution-path") == exported_order

    result = evaluate(Graph.from_compiled(changed), saas_context(), default_as_of=REF_DATE)
    assert result["matched_conflicts"][0]["selected_paths"] == exported_order


def test_a_path_without_priority_is_exported_with_the_priority_the_engine_uses(graph, validator):
    changed = copy.deepcopy(graph)
    paths = changed["conflicts"][CONFLICT_ID]["resolution_paths"]
    del paths[0]["priority"]  # position 0: the engine ranks it as 1000, after the path with priority 2
    document = oscal.build_catalog(changed)
    assert schema_errors(validator, document) == []
    parts = child_parts(controls_by_class(document, "conflict")[CONFLICT_ID], "resolution-path")
    assert [(p["title"], prop_values(p, "priority")) for p in parts] == [(paths[1]["path_id"], ["2"]), (paths[0]["path_id"], ["1000"])]


# Determinism and the CLI -------------------------------------------------------------------------


def test_cli_writes_byte_identical_files_on_every_run(graph_file, tmp_path, capsys):
    first, second = tmp_path / "one" / "catalog.json", tmp_path / "two" / "nested" / "catalog.json"
    for out in (first, second):
        assert cli.main(["export", "oscal-catalog", "--graph", str(GRAPH_PATH), "--output", str(out)]) == 0
    assert first.read_bytes() == second.read_bytes()
    compiled, digest = graph_file
    assert first.read_bytes() == oscal.render_catalog(oscal.build_catalog(compiled, graph_digest=digest)).encode("utf-8")
    stdout = capsys.readouterr().out
    assert f"OSCAL {oscal.OSCAL_VERSION} catalog written to {first}" in stdout
    assert f"{len(compiled['principles'])} principles" in stdout
    assert sorted(p.name for p in first.parent.iterdir()) == ["catalog.json"]  # no temporary file is left


def test_cli_fails_cleanly_without_a_graph(tmp_path, capsys):
    out = tmp_path / "catalog.json"
    assert cli.main(["export", "oscal-catalog", "--graph", str(tmp_path / "missing.json"), "--output", str(out)]) == 2
    assert "FAILED" in capsys.readouterr().err
    assert not out.exists()


def test_cli_export_requires_a_format():
    with pytest.raises(SystemExit) as info:
        cli.main(["export"])
    assert info.value.code == 2


def test_cli_refuses_a_dangling_reference_and_writes_nothing(graph, tmp_path, capsys):
    changed = copy.deepcopy(graph)
    changed["principles"]["priv.data-minimization"]["grounded_in"][0]["source_id"] = "xx.missing.1"
    code, err, output = export_with_cli(tmp_path, capsys, changed)
    assert code == 2
    assert err == "FAILED: reference to a source that is not in the graph: 'xx.missing.1'\n"
    assert not output.parent.exists()


def test_cli_refuses_to_write_over_the_graph(tmp_path, capsys):
    graph_path = tmp_path / "graph.json"
    shutil.copyfile(GRAPH_PATH, graph_path)
    before = graph_path.read_bytes()
    spellings = [graph_path, tmp_path / "missing" / ".." / "graph.json"]
    link = tmp_path / "link.json"
    try:
        link.symlink_to(graph_path)
        spellings.append(link)
    except OSError:  # no symlinks on this platform
        pass
    for output in spellings:
        assert cli.main(["export", "oscal-catalog", "--graph", str(graph_path), "--output", str(output)]) == 2
        assert "is the compiled graph itself" in capsys.readouterr().err
    assert graph_path.read_bytes() == before
    assert not (tmp_path / "missing").exists()


def test_cli_refuses_a_directory_as_output(tmp_path, capsys):
    directory = tmp_path / "a-directory"
    directory.mkdir()
    assert cli.main(["export", "oscal-catalog", "--graph", str(GRAPH_PATH), "--output", str(directory)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("FAILED: --output") and "is a directory" in err
    assert list(directory.iterdir()) == []


def test_cli_replaces_a_symlink_at_the_output_path_instead_of_writing_through_it(tmp_path, capsys):
    target = tmp_path / "precious.txt"
    target.write_text("do not overwrite\n", encoding="utf-8")
    link = tmp_path / "catalog.json"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("symlinks are not available on this platform")
    assert cli.main(["export", "oscal-catalog", "--graph", str(GRAPH_PATH), "--output", str(link)]) == 0
    assert target.read_text(encoding="utf-8") == "do not overwrite\n"
    assert not link.is_symlink()
    assert json.loads(link.read_text(encoding="utf-8"))["catalog"]["uuid"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["catalog.json", "precious.txt"]


def test_a_failed_write_reports_failed_and_leaves_no_file(tmp_path, capsys, monkeypatch):
    def refuse(source: Any, destination: Any) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(oscal.os, "replace", refuse)
    output = tmp_path / "out" / "catalog.json"
    assert cli.main(["export", "oscal-catalog", "--graph", str(GRAPH_PATH), "--output", str(output)]) == 2
    assert capsys.readouterr().err == f"FAILED: could not write {output}: Permission denied\n"
    assert list(output.parent.iterdir()) == []


def test_catalog_uuid_follows_the_content(graph):
    first = oscal.build_catalog(copy.deepcopy(graph))["catalog"]["uuid"]
    assert oscal.build_catalog(copy.deepcopy(graph))["catalog"]["uuid"] == first
    assert uuid.UUID(first).version == 5
    changed = copy.deepcopy(graph)
    changed["principles"]["priv.data-minimization"]["title"] = "A different title for the same principle"
    assert oscal.build_catalog(changed)["catalog"]["uuid"] != first


def test_metadata_version_distinguishes_revisions_with_the_same_reference_date(graph):
    first = oscal.build_catalog(copy.deepcopy(graph))["catalog"]
    again = oscal.build_catalog(copy.deepcopy(graph))["catalog"]
    changed = copy.deepcopy(graph)
    changed["principles"]["priv.data-minimization"]["rule"]["summary"] = "A materially different rule summary for this principle."
    other = oscal.build_catalog(changed)["catalog"]
    assert first["metadata"]["version"] == again["metadata"]["version"]
    assert first["metadata"]["version"] != other["metadata"]["version"]
    assert first["metadata"]["last-modified"] == other["metadata"]["last-modified"]
    assert first["uuid"] != other["uuid"]


# Input that is not a compiled Open LGRC 0.1 graph ------------------------------------------------


def _principle(graph: dict[str, Any]) -> dict[str, Any]:
    return graph["principles"]["priv.data-minimization"]


def _drop(mapping: dict[str, Any], key: str) -> None:
    del mapping[key]


def _first_counsel_item(graph: dict[str, Any], pid: str = "priv.data-minimization") -> dict[str, Any]:
    counsel = graph["principles"][pid]["counsel"]
    return next(item for layer in oscal.COUNSEL_LAYERS for item in counsel.get(layer, []))


REFUSED_GRAPHS = [
    pytest.param(lambda g: ["not", "a", "graph"], "expected a compiled Open LGRC graph (a JSON object), found array", id="a-list"),
    pytest.param(lambda g: {"reference_date": "2026-12-15", "name": "some other json"}, "has no schema_version", id="other-json"),
    pytest.param(lambda g: {**g, "schema_version": "9.9"}, "schema_version is '9.9'", id="other-version"),
    pytest.param(
        lambda g: {**g, "principles": list(g["principles"].values())}, "graph.principles: expected object, found array", id="principles-list"
    ),
    pytest.param(lambda g: {k: v for k, v in g.items() if k != "conflicts"}, "graph: 'conflicts' is a required property", id="no-conflicts"),
    pytest.param(lambda g: {**g, "principles": {}}, "  - graph.principles: {}", id="no-principles"),
    pytest.param(lambda g: _drop(_principle(g), "rule"), "graph.principles['priv.data-minimization']: 'rule' is a required property", id="no-rule"),
    pytest.param(
        lambda g: _principle(g)["applicability"].update(jurisdictions="EEA"),
        "graph.principles['priv.data-minimization'].applicability.jurisdictions: expected array, found string",
        id="jurisdictions-string",
    ),
    pytest.param(
        lambda g: _principle(g).update(domain="tax"), "graph.principles['priv.data-minimization'].domain: 'tax' is not one of", id="unknown-domain"
    ),
    pytest.param(
        lambda g: _principle(g).update(id="priv.other"),
        "graph.principles['priv.data-minimization'].id: 'priv.other' does not match the key",
        id="id-not-key",
    ),
    pytest.param(
        lambda g: g["conflicts"][CONFLICT_ID]["resolution_paths"][0].update(resolution_mode="escalate"),
        f"graph.conflicts[{CONFLICT_ID!r}].resolution_paths[0].resolution_mode: 'escalate' is not one of",
        id="unknown-resolution-mode",
    ),
    pytest.param(
        lambda g: g["conflicts"][CONFLICT_ID]["resolution_paths"][1].update(applies_to_jurisdictions=[]),
        f"graph.conflicts[{CONFLICT_ID!r}].resolution_paths[1].applies_to_jurisdictions: []",
        id="path-without-jurisdictions",
    ),
    pytest.param(
        lambda g: g["sources"]["eu.gdpr.2016"].update(effective_from="2018-02-30"),
        "graph.sources['eu.gdpr.2016'].effective_from: '2018-02-30' is not a 'date'",
        id="impossible-date",
    ),
    pytest.param(lambda g: _drop(g["sources"]["eu.gdpr.2016"], "_compiled"), "'_compiled' is a required property", id="source-not-compiled"),
    pytest.param(lambda g: g["sources"].update({"EU GDPR": g["sources"]["eu.gdpr.2016"]}), "'EU GDPR' is not a valid source id", id="bad-source-key"),
    pytest.param(lambda g: g.update(reference_date="1850-01-01"), "outside the years 1900 to 2999", id="reference-date-1850"),
]


@pytest.mark.parametrize(("change", "message"), REFUSED_GRAPHS)
def test_input_that_is_not_a_compiled_0_1_graph_is_refused(graph, change, message):
    with pytest.raises(oscal.OscalExportError, match=re.escape(message)):
        oscal.build_catalog(changed_graph(graph, change))


@pytest.mark.parametrize(("change", "message"), REFUSED_GRAPHS)
def test_cli_refuses_input_that_is_not_a_compiled_0_1_graph(graph, tmp_path, capsys, change, message):
    code, err, output = export_with_cli(tmp_path, capsys, changed_graph(graph, change))
    assert code == 2
    assert err.startswith("FAILED: ")
    assert message in err
    assert not output.parent.exists()


@pytest.mark.parametrize("waivable", [None, "false", 0])
def test_a_counsel_control_without_a_boolean_waivable_is_refused(graph, waivable):
    # The 0.1 schema requires the flag, and the engine treats anything but true as a non-waivable
    # statutory floor; exporting a guess in either direction would misstate the control.
    changed = copy.deepcopy(graph)
    item = _first_counsel_item(changed)
    if waivable is None:
        del item["waivable"]
    else:
        item["waivable"] = waivable
    with pytest.raises(oscal.OscalExportError, match=r"counsel\.technological\[0\]"):
        oscal.build_catalog(changed)


def test_non_finite_threshold_values_are_refused(graph, tmp_path, capsys):
    changed = copy.deepcopy(graph)
    changed["principles"]["ets.sanctions-50pct-screening"]["applicability"]["thresholds"][0]["value"] = float("nan")
    with pytest.raises(oscal.OscalExportError, match=r"thresholds\[0\]\.value: nan is not a 'finite'"):
        oscal.build_catalog(changed)
    # In a file, NaN is not JSON at all (Python writes it anyway); the reader refuses it.
    code, err, output = export_with_cli(tmp_path, capsys, changed)
    assert code == 2
    assert err.startswith("FAILED: ") and "NaN is not a JSON number" in err
    assert not output.parent.exists()


def test_an_unexpected_mapping_error_is_reported_as_an_export_error(graph, monkeypatch, tmp_path, capsys):
    def broken(self: Any, pid: str) -> dict[str, Any]:
        raise KeyError("rule")

    monkeypatch.setattr(oscal._CatalogBuilder, "principle_control", broken)
    with pytest.raises(oscal.OscalExportError, match=r"cannot be exported \(KeyError: 'rule'\)"):
        oscal.build_catalog(copy.deepcopy(graph))
    code, err, _ = export_with_cli(tmp_path, capsys, graph)
    assert code == 2
    assert err == "FAILED: the graph cannot be exported (KeyError: 'rule')\n"


# Every input check on a record's fields must also be a constraint of the 0.1 content schemas, or
# concern a field that `lgrc build` always adds, so the exporter refuses no valid graph that
# `lgrc build` wrote. (Its one addition, finite threshold values, is not compared here.)
COMPILER_ADDED = {"uuid", "schema_version", "_compiled"}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value]


def _resolve(root: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in node:
        node = root["$defs"][node["$ref"].rsplit("/", 1)[-1]]
    return node


def _schema_pairs(mine: dict[str, Any], real: dict[str, Any], root: dict[str, Any], where: str) -> Iterator[tuple[str, dict, dict]]:
    real = _resolve(root, real)
    yield where, mine, real
    for key, sub in mine.get("properties", {}).items():
        if key in COMPILER_ADDED:
            continue
        assert key in real.get("properties", {}), f"{where}.{key} is not a field of the 0.1 schema"
        yield from _schema_pairs(sub, real["properties"][key], root, f"{where}.{key}")
    if "items" in mine:
        yield from _schema_pairs(mine["items"], real["items"], root, f"{where}[]")


@pytest.mark.parametrize(
    ("record", "section", "schema_name"),
    [("_PRINCIPLE", "principles", "principle"), ("_CONFLICT", "conflicts", "conflict"), ("_SOURCE", "sources", "source")],
)
def test_input_checks_never_demand_more_than_the_0_1_schemas(record, section, schema_name):
    real_root = json.loads((ROOT / "schemas" / f"{schema_name}.schema.json").read_text(encoding="utf-8"))
    assert f"^{oscal._ID_PATTERNS[section].pattern}$" == real_root["properties"]["id"]["pattern"]
    pairs = list(_schema_pairs(getattr(oscal, record), real_root, real_root, schema_name))
    assert len(pairs) > 20
    for where, mine, real in pairs:
        assert set(mine.get("required", [])) - COMPILER_ADDED <= set(real.get("required", [])), where
        assert mine.get("minItems", 0) <= real.get("minItems", 0), where
        if "type" in mine and "type" in real:
            assert set(_as_list(mine["type"])) >= set(_as_list(real["type"])), where
        if "enum" in mine:
            assert set(mine["enum"]) == set(real.get("enum", [])), where
        for keyword in ("const", "minimum", "maximum"):
            if keyword in mine:
                assert mine[keyword] == real.get(keyword), where


def test_the_input_schema_is_a_valid_json_schema():
    Draft202012Validator.check_schema(oscal._GRAPH_SCHEMA)


# Edge cases ----------------------------------------------------------------------------------------


def test_identifiers_that_are_not_oscal_tokens_are_prefixed(graph, validator):
    assert oscal.oscal_token("priv.data-minimization") == "priv.data-minimization"
    assert oscal.oscal_token("9th.control") == "lgrc_9th.control"
    with pytest.raises(oscal.OscalExportError):
        oscal.oscal_token("not a token")

    changed = copy.deepcopy(graph)
    _first_counsel_item(changed)["control_id"] = "9th.digit-first"
    document = oscal.build_catalog(changed)
    assert schema_errors(validator, document) == []
    control = controls_by_class(document, "counsel-control")["lgrc_9th.digit-first"]
    assert prop_values(control, "alt-identifier", ns=None) == ["9th.digit-first"]


def test_duplicate_identifiers_are_refused(graph):
    changed = copy.deepcopy(graph)
    _first_counsel_item(changed)["control_id"] = "ai.bias-monitoring"
    with pytest.raises(oscal.OscalExportError, match="more than once"):
        oscal.build_catalog(changed)


def test_a_part_id_that_is_not_an_oscal_token_is_refused(graph):
    changed = copy.deepcopy(graph)
    changed["conflicts"][CONFLICT_ID]["resolution_paths"][0]["path_id"] = "hold until counsel signs"
    with pytest.raises(oscal.OscalExportError, match="not valid OSCAL tokens"):
        oscal.build_catalog(changed)


def test_build_refuses_what_export_refuses(workspace):
    """A safeguard defined twice, and a control id that reuses a principle id, fail `lgrc build` as well."""
    conflict_path = workspace / "library" / "conflicts" / f"{CONFLICT_ID}.yaml"
    conflict = read_yaml(conflict_path)
    first, second = conflict["resolution_paths"]
    second["required_safeguards"].append({**first["required_safeguards"][0], "safeguard": "A different definition of the same safeguard."})
    write_yaml(conflict_path, conflict)
    principle_path = workspace / "library" / "principles" / "priv.data-minimization.yaml"
    principle = read_yaml(principle_path)
    principle["counsel"]["technological"][0]["control_id"] = "ai.bias-monitoring"
    write_yaml(principle_path, principle)
    errors = compile_errors(workspace)
    assert any("is defined differently in another resolution path" in e for e in errors), errors
    assert any("must not reuse a principle or conflict id" in e for e in errors), errors


@pytest.mark.parametrize(("status", "oscal_status"), [("draft", "experimental"), ("deprecated", "withdrawn")])
def test_principles_the_engine_skips_carry_an_oscal_status(graph, validator, status, oscal_status):
    changed = copy.deepcopy(graph)
    changed["principles"]["priv.data-minimization"]["status"] = status
    document = oscal.build_catalog(changed)
    assert schema_errors(validator, document) == []
    control = controls_by_class(document, "principle")["priv.data-minimization"]
    assert prop_values(control, "status", ns=None) == [oscal_status]
    assert prop_values(control, "status") == [status]
    assert all(prop_values(child, "status", ns=None) == [oscal_status] for child in control["controls"])
    (applicability,) = child_parts(control, "applicability")
    assert f"The engine skips this principle while its status is `{status}`." in applicability["prose"]
    active = controls_by_class(document, "principle")["ai.bias-monitoring"]
    assert prop_values(active, "status", ns=None) == []


def test_single_line_fields_are_normalized(graph, validator):
    changed = copy.deepcopy(graph)
    changed["principles"]["priv.data-minimization"]["title"] = "Collect only\n  necessary\tdata "
    document = oscal.build_catalog(changed)
    assert schema_errors(validator, document) == []
    assert controls_by_class(document, "principle")["priv.data-minimization"]["title"] == "Collect only necessary data"


# Every character that is white space for ECMA-262 or for Python.
WHITESPACE = sorted(set(regex.findall(rf"[{_ECMA_SPACE}]", "".join(map(chr, range(0x10000))))) | {c for c in map(chr, range(0x10000)) if c.isspace()})


@pytest.mark.parametrize("space", WHITESPACE, ids=lambda c: f"U+{ord(c):04X}")
def test_single_line_values_never_start_or_end_with_white_space(graph, validator, space):
    changed = copy.deepcopy(graph)
    principle = changed["principles"]["ai.bias-monitoring"]
    principle["risk_profile"]["statutory_penalty_ceiling"] = f"{space}Up to{space}{space}EUR 15M{space}"
    principle["title"] = f"{space}Bias monitoring{space}"
    document = oscal.build_catalog(changed)
    assert schema_errors(validator, document) == []
    control = controls_by_class(document, "principle")["ai.bias-monitoring"]
    assert prop_values(control, "statutory-penalty-ceiling") == ["Up to EUR 15M"]
    assert control["title"] == "Bias monitoring"


def test_text_that_cannot_be_written_as_utf8_is_refused(graph, tmp_path, capsys):
    changed = copy.deepcopy(graph)
    changed["principles"]["priv.data-minimization"]["title"] = "Collect \ud800 data"
    with pytest.raises(oscal.OscalExportError, match="lone surrogate"):
        oscal.build_catalog(changed)
    # JSON can carry the surrogate as an escape; the CLI names the field.
    code, err, output = export_with_cli(tmp_path, capsys, changed)
    assert code == 2
    assert err == "FAILED: title of priv.data-minimization contains a lone surrogate code point, which cannot be written as UTF-8\n"
    assert not output.parent.exists()


@pytest.mark.parametrize(
    ("url", "href"),
    [
        ("https://example.test/a|b", "https://example.test/a%7Cb"),
        (
            "https://example.test/\N{HEBREW LETTER HET}\N{HEBREW LETTER VAV}\N{HEBREW LETTER QOF}?id=1#\N{HEBREW LETTER SAMEKH}",
            "https://example.test/%D7%97%D7%95%D7%A7?id=1#%D7%A1",
        ),
        ("https://example.test/a%20b?q=a&r=(b)", "https://example.test/a%20b?q=a&r=(b)"),
    ],
)
def test_canonical_urls_are_written_as_uris(graph, validator, url, href):
    changed = copy.deepcopy(graph)
    changed["sources"]["eu.ai-act.2024"]["canonical_url"] = url
    document = oscal.build_catalog(changed)
    assert schema_errors(validator, document) == []
    assert resource_of(document, "eu.ai-act.2024")["rlinks"] == [{"href": href}]


@pytest.mark.parametrize("url", ["https://example.test/a%zz", "https://example.test/a#b#c", "no scheme here"])
def test_a_canonical_url_that_cannot_be_a_uri_is_refused(graph, url):
    changed = copy.deepcopy(graph)
    changed["sources"]["eu.ai-act.2024"]["canonical_url"] = url
    with pytest.raises(oscal.OscalExportError, match=r"canonical_url of eu\.ai-act\.2024 is not a valid URI"):
        oscal.build_catalog(changed)


@pytest.mark.parametrize("where", ["interpretation", "grounding"])
def test_a_reference_to_a_provision_the_source_does_not_track_is_refused(graph, where):
    changed = copy.deepcopy(graph)
    principle = changed["principles"]["ai.bias-monitoring"]
    if where == "interpretation":
        principle["rule"]["interpretations_grounding"] = {"conservative": ["eu.ai-act.2024#no-such-anchor"]}
    else:
        principle["grounded_in"][0]["anchor_ids"] = ["no-such-anchor"]
    with pytest.raises(oscal.OscalExportError, match="does not track: 'no-such-anchor'"):
        oscal.build_catalog(changed)


def test_a_safeguard_shared_by_two_paths_becomes_one_control(graph):
    changed = copy.deepcopy(graph)
    conflict = next(iter(changed["conflicts"].values()))
    first, second = conflict["resolution_paths"][:2]
    second["required_safeguards"].append(copy.deepcopy(first["required_safeguards"][0]))
    shared = first["required_safeguards"][0]["safeguard_id"]
    control = controls_by_class(oscal.build_catalog(changed), "conflict-safeguard")[shared]
    assert prop_values(control, "resolution-path") == [first["path_id"], second["path_id"]]

    second["required_safeguards"][-1]["safeguard"] = "A different definition under the same safeguard id."
    with pytest.raises(oscal.OscalExportError, match="different definitions"):
        oscal.build_catalog(changed)


def test_a_graph_without_a_reference_date_is_refused(graph):
    changed = copy.deepcopy(graph)
    del changed["reference_date"]
    with pytest.raises(oscal.OscalExportError, match="reference_date"):
        oscal.build_catalog(changed)


def test_the_namespace_is_a_urn_and_the_repository_url_is_one_constant():
    assert oscal.LGRC_NS == "urn:open-lgrc:ns:oscal"
    source = Path(oscal.__file__).read_text(encoding="utf-8")
    assert source.count("github.com") == 1
    assert oscal.REPOSITORY_URL in oscal.CATALOG_REMARKS
    # The constant follows the project metadata, so a move of the repository shows up here.
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    homepages = re.findall(r'^Homepage = "([^"]+)"$', pyproject, flags=re.MULTILINE)
    assert homepages == [oscal.REPOSITORY_URL]


# The documentation ----------------------------------------------------------------------------------

# Part ids are the id of their control (or group) followed by one of these suffixes.
PART_ID_SUFFIXES = {
    "_smt": r"_smt",
    "_smt.<n>": r"_smt\.[0-9]+",
    "_gdn": r"_gdn",
    "_gdn.<appetite>": r"_gdn\.(conservative|balanced|pragmatic)",
    "_gdn.<tier>": r"_gdn\.(startup|growth|enterprise)",
    "_ovw": r"_ovw",
    "_applicability": r"_applicability",
    "_asm-examine": r"_asm-examine",
    "_asm-examine.objects": r"_asm-examine\.objects",
    "_path.<path_id>": r"_path\.[a-z0-9-]+",
    "_path.<path_id>.approach": r"_path\.[a-z0-9-]+\.approach",
    "_path.<path_id>.residual-risk": r"_path\.[a-z0-9-]+\.residual-risk",
    "_path.<path_id>.fallback": r"_path\.[a-z0-9-]+\.fallback",
}


def test_part_ids_use_the_documented_suffixes(document):
    docs = DOCS_PATH.read_text(encoding="utf-8")
    assert all(f"`{suffix}`" in docs for suffix in PART_ID_SUFFIXES), "docs/interop/oscal.md must list every part id suffix"
    suffix = re.compile("|".join(PART_ID_SUFFIXES.values()))
    used: set[str] = set()
    for group in document["catalog"]["groups"]:
        for owner in [group, *iter_controls(group)]:
            for part in iter_parts(owner):
                assert part["id"].startswith(f"{owner['id']}_"), part["id"]
                rest = part["id"][len(owner["id"]) :]
                assert suffix.fullmatch(rest), part["id"]
                used.add(next(name for name, pattern in PART_ID_SUFFIXES.items() if re.fullmatch(pattern, rest)))
    assert used == set(PART_ID_SUFFIXES)  # the committed graph exercises every suffix


def _find(node: Any, key: str, value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        if node.get(key) == value:
            yield node
        for child in node.values():
            yield from _find(child, key, value)
    elif isinstance(node, list):
        for child in node:
            yield from _find(child, key, value)


def _excerpt_error(small: Any, big: Any, where: str = "$") -> str | None:
    """None when ``small`` is ``big`` with keys and list items left out (list order is kept)."""
    if isinstance(small, dict):
        if not isinstance(big, dict):
            return f"{where}: expected an object"
        for key, value in small.items():
            if key not in big:
                return f"{where}.{key}: not in the export"
            error = _excerpt_error(value, big[key], f"{where}.{key}")
            if error:
                return error
        return None
    if isinstance(small, list):
        if not isinstance(big, list):
            return f"{where}: expected an array"
        position = 0
        for index, item in enumerate(small):
            while position < len(big) and _excerpt_error(item, big[position], f"{where}[{index}]"):
                position += 1
            if position == len(big):
                return f"{where}[{index}]: not in the export, in this order"
            position += 1
        return None
    return None if small == big else f"{where}: {small!r} != {big!r}"


def test_the_documented_example_is_an_excerpt_of_the_current_export(document):
    blocks = [json.loads(block) for block in re.findall(r"```json\n(.*?)```", DOCS_PATH.read_text(encoding="utf-8"), flags=re.S)]
    assert blocks
    for block in blocks:
        key = "id" if "id" in block else "uuid"
        (match,) = _find(document, key, block[key])
        assert _excerpt_error(block, match) is None, _excerpt_error(block, match)
