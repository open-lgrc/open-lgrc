"""Robustness: evaluate() raises only ContextError, `lgrc evaluate` never prints a traceback, numbers are finite."""

from __future__ import annotations

import copy
import datetime as dt
import json
import random
import subprocess
import sys

import pytest

from conftest import ROOT, write_yaml
from open_lgrc import cli
from open_lgrc.compiler import _compile_overlays, make_validator
from open_lgrc.engine import ContextError, Graph, _review_status, context_problems, evaluate, review_status
from open_lgrc.identity import canonicalize_principle, compute_uuidv5
from test_engine_workspace import AS_OF, MiniWorkspace, context, response_errors

GOOD_CONTEXT = {
    "as_of_date": AS_OF,
    "jurisdictions": ["DE", "GB"],
    "jurisdiction_nexus": {"customer_markets": ["DE"], "corporate_establishment": ["GB"]},
    "data_flows": [{"from": "DE", "to": "US"}],
    "actor_roles": ["controller"],
    "triggers": ["data_collection", "sensitive_data"],
    "metrics": {"employee_count": 300},
    "risk_appetite": "balanced",
    "domain_overrides": {"privacy": "conservative"},
    "ai_risk_tier": "high",
    "company_maturity_tier": "growth",
}

GOOD_OVERLAY = {
    "org_name": "Test organization",
    "default_risk_appetite": "balanced",
    "domain_overrides": {"privacy": "conservative"},
    "systems": [{"system_id": "app", "name": "Test app", "actor_roles": ["controller"], "jurisdiction_nexus": {"customer_markets": ["DE"]}}],
    "data_flows": [{"from": "DE", "to": "US"}],
    "approved_exceptions": [
        {
            "principle_id": "priv.limit",
            "control_id": "test.limit.waivable",
            "approved_for_uuid": "00000000-0000-5000-8000-000000000000",
            "rationale": "A test exception.",
            "approver": "Test approver",
            "expires_on": "2027-06-30",
        }
    ],
}


def _deep(depth: int) -> list:
    value: list = []
    for _ in range(depth):
        value = [value]
    return value


BAD_VALUES = [
    None,
    True,
    False,
    0,
    -1,
    1.5,
    float("nan"),
    float("inf"),
    float("-inf"),
    10**400,
    -(10**400),
    "",
    "DE",
    "x" * 5000,
    "\udc80",
    [],
    [None],
    [1, 2],
    ["DE", None],
    [["DE"]],
    [{"from": "DE"}],
    [{"from": "DE", "to": 5}],
    {},
    {"a": 1},
    {1: "x"},
    {"customer_markets": "DE"},
    {"privacy": ["balanced"]},
    {"employee_count": True},
    {"employee_count": 10**400},
    {"employee_count": "300"},
    {None: None},
    dt.date(2026, 12, 15),
    _deep(500),
]


@pytest.fixture(scope="module")
def graph(tmp_path_factory) -> Graph:
    mini = MiniWorkspace(tmp_path_factory.mktemp("robust"))
    mini.source("test.law.2020", "EEA")
    mini.source("test.gb-law.2021", "GB")
    mini.source("test.later.2024", "EEA", effective_from="2028-01-01")
    mini.principle(
        "priv.limit",
        ["EEA", "GB"],
        [{"source_id": "test.law.2020"}, {"source_id": "test.gb-law.2021"}],
        thresholds=[{"metric": "employee_count", "op": "gte", "value": 250}],
        any_of_groups=[{"all_of": ["sensitive_data"]}, {"thresholds": [{"metric": "user_count", "op": "gte", "value": 10}]}],
        controls=[{"control_id": "test.limit.waivable", "control": "A waivable control.", "waivable": True, "evidence": ["Test"]}],
    )
    mini.principle("ai.later", ["EEA"], [{"source_id": "test.later.2024"}], required_nexus=["customer_markets"])
    mini.conflict("conflict.limit-vs-later", ["priv.limit", "ai.later"])
    return mini.graph()


def assert_safe(graph: Graph, ctx, overlay=None, system_id=None) -> None:
    """evaluate() either refuses with ContextError or returns a result that meets the response contract."""
    try:
        result = evaluate(graph, ctx, overlay=overlay, system_id=system_id, default_as_of=dt.date(2026, 12, 15))
    except ContextError as exc:
        assert exc.problems and all(isinstance(problem, str) for problem in exc.problems)
        return
    assert not response_errors(result), response_errors(result)


def test_the_fuzz_baseline_is_a_valid_context(graph):
    result = evaluate(graph, GOOD_CONTEXT, overlay=GOOD_OVERLAY, system_id="app")
    assert result["matched_principles"] == ["priv.limit"]
    assert not response_errors(result)


@pytest.mark.parametrize("value", BAD_VALUES, ids=lambda v: type(v).__name__)
@pytest.mark.parametrize("key", [*GOOD_CONTEXT, "unknown_field"])
def test_any_value_in_any_context_field_is_refused_or_evaluated(graph, key, value):
    ctx = copy.deepcopy(GOOD_CONTEXT)
    ctx[key] = value
    assert_safe(graph, ctx)
    assert isinstance(context_problems(graph, ctx), list)


@pytest.mark.parametrize("ctx", [None, [], "DE", 1, True, 1.5, [GOOD_CONTEXT], _deep(50)], ids=repr)
def test_a_context_that_is_not_a_mapping_is_refused(graph, ctx):
    with pytest.raises(ContextError, match="context must be a mapping"):
        evaluate(graph, ctx)
    (problem,) = context_problems(graph, ctx)
    assert problem.startswith("context must be a mapping, not ")


def _fresh(value):
    # copy.deepcopy itself overflows the stack on the 500-deep list, so that one is built anew.
    return _deep(500) if value is BAD_VALUES[-1] else copy.deepcopy(value)


def _mutate(value, rng: random.Random, depth: int = 0):
    """Replace a random part of a JSON-like value with a random bad value."""
    if depth < 3 and isinstance(value, dict) and value and rng.random() < 0.7:
        key = rng.choice(list(value))
        value[key] = _mutate(value[key], rng, depth + 1)
        return value
    if depth < 3 and isinstance(value, list) and value and rng.random() < 0.7:
        index = rng.randrange(len(value))
        value[index] = _mutate(value[index], rng, depth + 1)
        return value
    return _fresh(rng.choice(BAD_VALUES))


def test_random_malformed_contexts_and_overlays_are_refused_or_evaluated(graph):
    rng = random.Random(20261215)
    for _ in range(600):
        ctx, overlay = copy.deepcopy(GOOD_CONTEXT), copy.deepcopy(GOOD_OVERLAY)
        for _ in range(rng.randint(1, 4)):
            if rng.random() < 0.6:
                ctx = _mutate(ctx, rng)
            else:
                overlay = _mutate(overlay, rng)
        system_id = rng.choice(["app", None, "missing", 5, ["app"]])
        assert_safe(graph, ctx, overlay if rng.random() < 0.8 else None, system_id)


@pytest.mark.parametrize("value", BAD_VALUES, ids=lambda v: type(v).__name__)
@pytest.mark.parametrize("key", ["default_risk_appetite", "domain_overrides", "systems", "data_flows", "approved_exceptions"])
def test_any_value_in_any_overlay_field_is_refused_or_evaluated(graph, key, value):
    overlay = copy.deepcopy(GOOD_OVERLAY)
    overlay[key] = value
    assert_safe(graph, GOOD_CONTEXT, overlay, "app")
    assert_safe(graph, GOOD_CONTEXT, overlay)


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"domain_overrides": ["privacy"]}, "context.domain_overrides must be a mapping of domain to risk appetite, not a list"),
        ({"domain_overrides": "conservative"}, "context.domain_overrides must be a mapping of domain to risk appetite, not a string"),
        ({"metrics": {"employee_count": True}}, "context.metrics.employee_count: True is not a finite number"),
        ({"metrics": {"employee_count": 10**400}}, "is not a finite number; omit the metric if it is unknown"),
        ({"metrics": [["employee_count", 3]]}, "context.metrics must be a mapping of metric id to number, not a list"),
        ({"jurisdictions": "DE"}, "context.jurisdictions must list at least one ISO 3166 code"),
        ({"actor_roles": "controller"}, "context.actor_roles must be a list of strings, not a string"),
        ({"actor_roles": [{"role": "controller"}]}, "context.actor_roles[0]: {'role': 'controller'} is not a string"),
        ({"triggers": {"data_collection": True}}, "context.triggers must be a list of strings, not a mapping"),
        ({"triggers": [["data_collection"]]}, "context.triggers[0]: ['data_collection'] is not a string"),
        ({"jurisdiction_nexus": {"customer_markets": "DE"}}, "context.jurisdiction_nexus.customer_markets must be a list of ISO 3166 codes"),
        ({"data_flows": 5}, "context.data_flows must be a list of mappings with 'from' and 'to', not a number"),
        ({"as_of_date": 20261215}, "Invalid as_of_date 20261215; expected a string YYYY-MM-DD"),
        ({"as_of_date": dt.date(2026, 12, 15)}, "Invalid as_of_date datetime.date(2026, 12, 15)"),
        ({"as_of_date": ""}, "Invalid as_of_date ''"),
        ({"as_of_date": "20261215"}, "Invalid as_of_date '20261215'"),  # accepted by date.fromisoformat on Python 3.11+
        ({"as_of_date": "2026-W50-2"}, "Invalid as_of_date '2026-W50-2'"),
        ({"as_of_date": "2026-02-30"}, "Invalid as_of_date '2026-02-30'"),
        ({"risk_appetite": ["balanced"]}, "Unknown risk_appetite ['balanced']"),
        ({"ai_risk_tier": {"tier": "high"}}, "Unknown ai_risk_tier {'tier': 'high'}"),
    ],
)
def test_wrong_types_are_refused_with_a_problem_that_names_them(graph, change, problem):
    with pytest.raises(ContextError) as info:
        evaluate(graph, {**GOOD_CONTEXT, **change})
    assert any(problem in p for p in info.value.problems), info.value.problems


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"systems": {"app": {}}}, "overlay.systems must be a list, not a mapping"),
        ({"systems": [{"system_id": "app", "name": "App"}]}, "overlay.systems[0].actor_roles must be a list of actor roles"),
        ({"systems": [{"system_id": "app", "actor_roles": ["boss"]}]}, "Unknown actor role in overlay.systems[0].actor_roles: 'boss'"),
        ({"approved_exceptions": [{"principle_id": "priv.limit"}]}, "overlay.approved_exceptions[0].control_id must be a string"),
        ({"approved_exceptions": [{**GOOD_OVERLAY["approved_exceptions"][0], "expires_on": "soon"}]}, "expires_on must be a date YYYY-MM-DD"),
        ({"domain_overrides": {"privacy": "reckless"}}, "overlay.domain_overrides.privacy: unknown appetite 'reckless'"),
        ({"default_risk_appetite": "reckless"}, "overlay.default_risk_appetite: unknown appetite 'reckless'"),
        ({"data_flows": [{"from": "DE", "to": "de"}]}, "overlay.data_flows[0].to: 'de' is not an ISO 3166 code"),
    ],
)
def test_a_malformed_overlay_is_refused_with_its_problems(graph, change, problem):
    with pytest.raises(ContextError) as info:
        evaluate(graph, GOOD_CONTEXT, overlay={**GOOD_OVERLAY, **change}, system_id="app")
    assert any(problem in p for p in info.value.problems), info.value.problems


def test_an_overlay_that_is_not_a_mapping_is_refused(graph):
    with pytest.raises(ContextError, match="overlay must be a mapping"):
        evaluate(graph, GOOD_CONTEXT, overlay=["not", "an", "overlay"])


def test_a_system_id_that_is_not_a_string_is_refused(graph):
    with pytest.raises(ContextError, match="system_id must be a string, not a list"):
        evaluate(graph, GOOD_CONTEXT, overlay=GOOD_OVERLAY, system_id=["app"])


def test_null_optional_fields_count_as_not_given(graph):
    nulls = {key: None for key in GOOD_CONTEXT if key != "jurisdictions"}
    result = evaluate(graph, {"jurisdictions": ["DE"], **nulls}, default_as_of=dt.date(2026, 12, 15))
    assert result["evaluated_as_of_date"] == "2026-12-15"
    assert set(result["effective_appetites"].values()) == {"conservative"}


# Non-finite thresholds in a graph ---------------------------------------------------------------------


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf"), "250", None, True, 10**400], ids=repr)
def test_a_threshold_that_is_not_a_finite_number_is_unknown_never_false(graph, value):
    broken = copy.deepcopy(graph)
    broken.principles["priv.limit"]["applicability"]["thresholds"][0]["value"] = value
    for metrics in ({"employee_count": 1}, {"employee_count": 10**6}):
        result = evaluate(broken, context("DE", triggers=["data_collection", "sensitive_data"], metrics=metrics))
        assert result["matched_principles"] == []
        assert result["unknown_threshold_principles"] == [{"principle_id": "priv.limit", "missing_metrics": ["employee_count"]}]


def test_an_unknown_threshold_operator_is_unknown_never_false(graph):
    broken = copy.deepcopy(graph)
    broken.principles["priv.limit"]["applicability"]["thresholds"][0]["op"] = "approximately"
    result = evaluate(broken, context("DE", triggers=["data_collection", "sensitive_data"], metrics={"employee_count": 300}))
    assert result["unknown_threshold_principles"] == [{"principle_id": "priv.limit", "missing_metrics": ["employee_count"]}]


def test_a_false_threshold_still_excludes_next_to_a_non_finite_one(graph):
    broken = copy.deepcopy(graph)
    rules = broken.principles["priv.limit"]["applicability"]["thresholds"]
    rules.append({"metric": "turnover_eur", "op": "gte", "value": float("nan")})
    result = evaluate(broken, context("DE", triggers=["data_collection", "sensitive_data"], metrics={"employee_count": 1}))
    assert result["unknown_threshold_principles"] == [] and result["matched_principles"] == []


def test_the_compiler_refuses_a_non_finite_metric_minimum(tmp_path):
    mini = MiniWorkspace(tmp_path)
    metrics = (tmp_path / "taxonomy/metrics.yaml").read_text(encoding="utf-8").replace("minimum: 0", "minimum: .nan", 1)
    (tmp_path / "taxonomy/metrics.yaml").write_text(metrics, encoding="utf-8")
    mini.source("test.law.2020", "EEA")
    mini.principle("priv.base", ["EEA"], [{"source_id": "test.law.2020"}])
    _, errors = mini.compile()
    assert any("Metric 'employee_count': minimum nan is not a finite number" in e for e in errors), errors


# Writing and reading the graph ------------------------------------------------------------------------


def test_the_graph_is_written_without_nan_or_infinity():
    with pytest.raises(ValueError):
        cli.render_graph({"value": float("nan")})
    with pytest.raises(ValueError):
        cli.render_graph({"value": float("inf")})
    assert cli.render_graph({"value": 1.5}) == '{\n  "value": 1.5\n}\n'


def test_build_refuses_to_write_a_graph_with_nan(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "compile_workspace", lambda root, reference, deterministic: ({"principles": {}, "x": float("nan")}, []))
    out = tmp_path / "graph.json"
    assert cli.main(["build", "--root", str(tmp_path), "--reference-date", "2026-12-15", "--output", str(out)]) == 1
    assert "cannot be written as JSON" in capsys.readouterr().out
    assert not out.exists()


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('{"taxonomy": {}, "sources": {}, "principles": {}, "conflicts": {}, "x": NaN}', "NaN is not a JSON number"),
        ('{"taxonomy": {}, "sources": {}, "principles": {}, "principles": {}, "conflicts": {}}', "duplicate JSON key 'principles'"),
        ("[1, 2]", "expected a JSON object"),
        ('{"taxonomy": {}, "sources": {}, "principles": []}', "the 'principles' section is missing or is not an object"),
        ("{not json", "Expecting property name"),
    ],
)
def test_load_graph_refuses_what_is_not_a_compiled_graph(tmp_path, text, message):
    path = tmp_path / "graph.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        cli.load_graph(path)


# lgrc evaluate never prints a traceback ---------------------------------------------------------------

GRAPH = ROOT / "dist/lgrc-graph.json"


def evaluate_cli(capsys, *args: str) -> tuple[int, str, str]:
    code = cli.main(["evaluate", *args])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_context_problems_exit_2_with_every_problem_listed(tmp_path, capsys):
    ctx = tmp_path / "ctx.yaml"
    write_yaml(ctx, {"jurisdictions": "DE", "triggers": [["x"]], "metrics": {"employee_count": True}, "domain_overrides": ["privacy"]})
    code, out, err = evaluate_cli(capsys, "--graph", str(GRAPH), "--context", str(ctx))
    assert code == 2 and out == ""
    payload = json.loads(err)
    assert payload["error"] == "invalid_context"
    assert len(payload["problems"]) >= 4, payload["problems"]


def test_a_malformed_overlay_file_exits_2_with_its_problems(tmp_path, capsys):
    ctx, overlay = tmp_path / "ctx.yaml", tmp_path / "overlay.yaml"
    write_yaml(ctx, {"jurisdictions": ["DE"], "actor_roles": ["controller"], "triggers": ["personal_data_collection"]})
    write_yaml(overlay, {"systems": 5, "approved_exceptions": [{"principle_id": 1}]})
    code, _, err = evaluate_cli(capsys, "--graph", str(GRAPH), "--context", str(ctx), "--overlay", str(overlay), "--system-id", "x")
    assert code == 2
    problems = json.loads(err)["problems"]
    assert "overlay.systems must be a list, not a number" in problems


@pytest.mark.parametrize(
    ("make", "message"),
    [
        (lambda d: None, "cannot read the context file"),
        (lambda d: (d / "ctx.yaml").write_text("jurisdictions: [DE\n", encoding="utf-8"), "is not valid YAML"),
        (lambda d: (d / "ctx.yaml").write_text("a: 1\na: 2\n", encoding="utf-8"), "duplicate key"),
        (lambda d: (d / "ctx.yaml").write_bytes(b"\xff\xfe\x00"), "is not valid YAML"),
        (lambda d: (d / "ctx.yaml").write_text("- DE\n", encoding="utf-8"), "the context file must be a mapping"),
    ],
)
def test_an_unreadable_context_file_exits_2_with_a_message(tmp_path, capsys, make, message):
    make(tmp_path)
    code, out, err = evaluate_cli(capsys, "--graph", str(GRAPH), "--context", str(tmp_path / "ctx.yaml"))
    assert code == 2 and out == ""
    assert err.startswith("FAILED: ") and message in err


@pytest.mark.parametrize(
    ("graph_text", "message"),
    [
        (None, "cannot read the graph"),
        ("{}", "is not a compiled Open LGRC graph: the 'taxonomy' section is missing"),
        ('{"taxonomy": {}, "sources": {}, "principles": {}, "conflicts": {}, "v": Infinity}', "Infinity is not a JSON number"),
        (
            '{"taxonomy": {}, "sources": {}, "conflicts": {}, "principles": {"priv.x": {"status": "active"}}}',
            "the graph could not be evaluated (KeyError: 'applicability')",
        ),
    ],
)
def test_an_unusable_graph_exits_2_with_a_message(tmp_path, capsys, graph_text, message):
    graph = tmp_path / "graph.json"
    if graph_text is not None:
        graph.write_text(graph_text, encoding="utf-8")
    ctx = tmp_path / "ctx.yaml"
    write_yaml(ctx, {"jurisdictions": ["DE"]})
    code, out, err = evaluate_cli(capsys, "--graph", str(graph), "--context", str(ctx))
    assert code == 2 and out == ""
    assert err.startswith("FAILED: ") and message in err, err


@pytest.mark.parametrize("context_text", ["jurisdictions: 5\n", "jurisdictions: [DE\n", "as_of_date: 2026-12-15\njurisdictions: [DE]\n"])
def test_lgrc_evaluate_prints_no_traceback(tmp_path, context_text):
    ctx = tmp_path / "ctx.yaml"
    ctx.write_text(context_text, encoding="utf-8")
    done = subprocess.run(
        [sys.executable, "-m", "open_lgrc", "evaluate", "--graph", str(GRAPH), "--context", str(ctx)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 2
    assert "Traceback" not in done.stderr and done.stdout == ""


# waivable has no default ------------------------------------------------------------------------------


def _principle_with_control(control: dict) -> dict:
    return {
        "id": "priv.x",
        "domain": "privacy",
        "applicability": {"jurisdictions": ["EEA"], "conditions": {"all_of": ["data_collection"]}},
        "rule": {"deontic": "obligation", "summary": "A test obligation."},
        "grounded_in": [{"source_id": "test.law.2020", "relation": "mandates", "ref": "Art. 1"}],
        "counsel": {"organizational": [control]},
        "uuid": "00000000-0000-5000-8000-000000000001",
    }


def test_identity_does_not_read_a_missing_waivable_as_true():
    missing = _principle_with_control({"control_id": "test.x.control", "control": "A control.", "evidence": ["E"]})
    explicit = _principle_with_control({"control_id": "test.x.control", "control": "A control.", "evidence": ["E"], "waivable": True})
    canonical = canonicalize_principle(missing, {}, {})
    assert "waivable" not in canonical["counsel"]["organizational"][0]
    assert compute_uuidv5("principle", canonical) != compute_uuidv5("principle", canonicalize_principle(explicit, {}, {}))


@pytest.mark.parametrize(("waivable", "stated"), [(None, "no waivable: true"), (False, "waivable=false"), ("true", "no waivable: true")])
def test_an_exception_needs_an_explicit_waivable_true(tmp_path, waivable, stated):
    control = {"control_id": "test.x.control", "control": "A control.", "evidence": ["E"]}
    if waivable is not None:
        control["waivable"] = waivable
    principle = _principle_with_control(control)
    overlay = {
        "schema_version": "0.1",
        "org_name": "Test organization",
        "upstream_version": "v0.1.0",
        "active_jurisdictions": ["DE"],
        "actor_roles": ["controller"],
        "company_maturity_tier": "growth",
        "default_risk_appetite": "balanced",
        "approved_exceptions": [
            {
                "principle_id": "priv.x",
                "control_id": "test.x.control",
                "approved_for_uuid": principle["uuid"],
                "rationale": "A test exception.",
                "approver": "Test approver",
                "expires_on": "2027-06-30",
            }
        ],
    }
    (tmp_path / "examples/overlays").mkdir(parents=True)
    write_yaml(tmp_path / "examples/overlays/org.yaml", overlay)
    errors: list[str] = []
    _compile_overlays(tmp_path, make_validator(ROOT / "schemas", "overlay.schema.json"), {"priv.x": principle}, {}, {}, dt.date(2026, 12, 15), errors)
    assert any(f"Statutory floor violation: control 'test.x.control' on 'priv.x' has {stated}" in e for e in errors), errors

    graph = Graph(sources={}, principles={"priv.x": principle}, conflicts={})
    result = evaluate(graph, {"jurisdictions": ["JP"]}, overlay=overlay, default_as_of=dt.date(2026, 12, 15))
    assert result["exception_warnings"] == ["Exception ignored: control 'test.x.control' on 'priv.x' is a non-waivable statutory floor"]


# The review status helper -----------------------------------------------------------------------------


def test_review_status_is_public_and_the_private_name_still_works():
    assert _review_status is review_status
    assert review_status({"maturity": "stable", "review": {"method": "qualified_review"}, "provenance": {"ai_assisted": False}}) == {
        "maturity": "stable",
        "review_method": "qualified_review",
        "ai_assisted": False,
        "verified": True,
    }
