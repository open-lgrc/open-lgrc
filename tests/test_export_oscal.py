"""OSCAL catalog export: conformance to the official NIST schema, completeness and determinism.

The official OSCAL JSON schemas are draft-07 and use Unicode property escapes such as ``\\p{L}``,
which Python's ``re`` cannot compile, so stock jsonschema cannot apply them. ``OscalValidator``
extends Draft7Validator with a ``pattern`` keyword implemented with the ``regex`` module. It also
rewrites the two ECMA-262 constructs that mean something else in Python, so the validator is not
more lenient than the JSON Schema specification: ``$`` matches only at the end of the input, and
``.`` never matches a line terminator.

jsonschema checks the ``date-time``, ``uri`` and ``uri-reference`` formats only when optional
packages are installed, and they are not dependencies of this project. The tests check those
fields explicitly instead (the schema's own patterns cover dates and namespaces; links are
resolved and URLs parsed below).
"""

from __future__ import annotations

import copy
import hashlib
import json
import uuid
from collections.abc import Iterator
from functools import cache
from typing import Any
from urllib.parse import urlsplit

import pytest
import regex
from jsonschema import Draft7Validator, FormatChecker, ValidationError, validators

from conftest import REF_DATE, ROOT, read_yaml
from open_lgrc import cli
from open_lgrc.constants import APPETITES, OPEN_LGRC_NAMESPACE
from open_lgrc.engine import conflict_safeguard_ids, evaluate, principle_controls
from open_lgrc.export import oscal

FIXTURES = ROOT / "tests" / "fixtures" / "oscal"
SCHEMA_PATH = FIXTURES / "oscal_catalog_schema.json"
GRAPH_PATH = ROOT / "dist" / "lgrc-graph.json"

# SHA-256 of oscal_catalog_schema.json, identical to the digest GitHub publishes for the v1.2.3
# release asset. A schema update must update this value and tests/fixtures/oscal/README.md.
SCHEMA_SHA256 = "ab95836e9e8dfeb6fde80007f6cc76fa3192f595d427c751a3f3923c3f474fc2"

NS = oscal.LGRC_NS

# ECMA-262 '.' matches anything except a line terminator.
_ECMA_DOT = r"[^\n\r\u2028\u2029]"


def ecma_to_python(pattern: str) -> str:
    """Rewrite an ECMA-262 pattern so the ``regex`` module matches it the way JSON Schema does.

    Outside character classes, ``$`` becomes ``\\Z`` (Python's ``$`` also matches before a final
    newline) and ``.`` becomes a class without line terminators (Python's ``.`` matches ``\\r``).
    Escapes and character classes are copied unchanged.
    """
    out: list[str] = []
    in_class = False
    i = 0
    while i < len(pattern):
        char = pattern[i]
        if char == "\\" and i + 1 < len(pattern):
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


def schema_format_checker() -> FormatChecker:
    """Draft-07 format checker whose 'regex' format accepts the Unicode-aware OSCAL patterns."""
    checker = FormatChecker(Draft7Validator.FORMAT_CHECKER.checkers)

    @checker.checks("regex", raises=regex.error)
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
    return OscalValidator(schema, format_checker=Draft7Validator.FORMAT_CHECKER)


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

    assert ecma_to_python(r"^[.$](a.b)$") == r"^[.$](a" + _ECMA_DOT + r"b)\Z"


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
            assert prop_values(child, "waivable") == ["true" if item.get("waivable", True) else "false"]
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
        assert resource["rlinks"] == [{"href": source["canonical_url"]}]
        url = urlsplit(resource["rlinks"][0]["href"])
        assert url.scheme == "https" and url.netloc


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


def test_cli_fails_cleanly_without_a_graph(tmp_path, capsys):
    out = tmp_path / "catalog.json"
    assert cli.main(["export", "oscal-catalog", "--graph", str(tmp_path / "missing.json"), "--output", str(out)]) == 2
    assert "FAILED" in capsys.readouterr().err
    assert not out.exists()


def test_cli_export_requires_a_format():
    with pytest.raises(SystemExit) as info:
        cli.main(["export"])
    assert info.value.code == 2


def test_catalog_uuid_follows_the_content(graph):
    first = oscal.build_catalog(copy.deepcopy(graph))["catalog"]["uuid"]
    assert oscal.build_catalog(copy.deepcopy(graph))["catalog"]["uuid"] == first
    assert uuid.UUID(first).version == 5
    changed = copy.deepcopy(graph)
    changed["principles"]["priv.data-minimization"]["title"] = "A different title for the same principle"
    assert oscal.build_catalog(changed)["catalog"]["uuid"] != first


# Edge cases ----------------------------------------------------------------------------------------


def _first_counsel_item(graph: dict[str, Any], pid: str) -> dict[str, Any]:
    counsel = graph["principles"][pid]["counsel"]
    return next(item for layer in oscal.COUNSEL_LAYERS for item in counsel.get(layer, []))


def test_identifiers_that_are_not_oscal_tokens_are_prefixed(graph, validator):
    assert oscal.oscal_token("priv.data-minimization") == "priv.data-minimization"
    assert oscal.oscal_token("9th.control") == "lgrc_9th.control"
    with pytest.raises(oscal.OscalExportError):
        oscal.oscal_token("not a token")

    changed = copy.deepcopy(graph)
    _first_counsel_item(changed, "priv.data-minimization")["control_id"] = "9th.digit-first"
    document = oscal.build_catalog(changed)
    assert schema_errors(validator, document) == []
    control = controls_by_class(document, "counsel-control")["lgrc_9th.digit-first"]
    assert prop_values(control, "alt-identifier", ns=None) == ["9th.digit-first"]


def test_a_control_without_waivable_is_exported_as_waivable(graph):
    # The schema default, the engine and the UUID canonicalization all treat a missing flag as true.
    changed = copy.deepcopy(graph)
    item = _first_counsel_item(changed, "priv.data-minimization")
    del item["waivable"]
    control = controls_by_class(oscal.build_catalog(changed), "counsel-control")[item["control_id"]]
    assert prop_values(control, "waivable") == ["true"]


def test_duplicate_identifiers_are_refused(graph):
    changed = copy.deepcopy(graph)
    _first_counsel_item(changed, "priv.data-minimization")["control_id"] = "ai.bias-monitoring"
    with pytest.raises(oscal.OscalExportError, match="more than once"):
        oscal.build_catalog(changed)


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
    active = controls_by_class(document, "principle")["ai.bias-monitoring"]
    assert prop_values(active, "status", ns=None) == []


def test_single_line_fields_are_normalized(graph, validator):
    changed = copy.deepcopy(graph)
    changed["principles"]["priv.data-minimization"]["title"] = "Collect only\n  necessary\tdata "
    document = oscal.build_catalog(changed)
    assert schema_errors(validator, document) == []
    assert controls_by_class(document, "principle")["priv.data-minimization"]["title"] == "Collect only necessary data"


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
