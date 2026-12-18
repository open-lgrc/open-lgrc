from __future__ import annotations

import json

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from conftest import REF_DATE, ROOT, read_yaml
from open_lgrc.engine import ContextError, Graph, eval_thresholds_tristate, evaluate


@pytest.fixture(scope="module")
def graph(baseline) -> Graph:
    return Graph.from_compiled(json.loads(json.dumps(baseline)), digest="sha256:" + "0" * 64)


@pytest.fixture(scope="module")
def overlay():
    return read_yaml(ROOT / "examples/overlays/org-overlay.example.yaml")


def hr_context() -> dict:
    return read_yaml(ROOT / "evals/eval.saas-llm-eu-il.yaml")["system_context"]


def test_thresholds_are_tristate():
    rules = [{"metric": "authorized_users_count", "op": "gte", "value": 100}]
    assert eval_thresholds_tristate(rules, {"authorized_users_count": 150}) == ("true", [])
    assert eval_thresholds_tristate(rules, {"authorized_users_count": 10}) == ("false", [])
    assert eval_thresholds_tristate(rules, {}) == ("unknown", ["authorized_users_count"])


def test_evaluation_is_deterministic(graph, overlay):
    first = evaluate(graph, hr_context(), overlay=overlay, system_id="hr-screening-ai", default_as_of=REF_DATE)
    second = evaluate(graph, hr_context(), overlay=overlay, system_id="hr-screening-ai", default_as_of=REF_DATE)
    assert first == second


def test_response_matches_the_published_mcp_contract(graph, overlay):
    schema = json.loads((ROOT / "schemas/mcp-query.schema.json").read_text())
    response_schema = dict(schema["properties"]["response"])
    response_schema["$schema"] = schema["$schema"]
    result = evaluate(graph, hr_context(), overlay=overlay, system_id="hr-screening-ai", default_as_of=REF_DATE)
    errors = list(Draft202012Validator(response_schema, format_checker=FormatChecker()).iter_errors(result))
    assert not errors, [e.message for e in errors]


def test_unknown_vocabulary_raises_instead_of_being_ignored(graph):
    ctx = hr_context()
    ctx["triggers"] = ctx["triggers"] + ["bias_testin"]
    with pytest.raises(ContextError) as info:
        evaluate(graph, ctx, default_as_of=REF_DATE)
    assert "bias_testing" in str(info.value)


def test_system_id_without_overlay_is_rejected(graph):
    with pytest.raises(ContextError):
        evaluate(graph, hr_context(), system_id="hr-screening-ai", default_as_of=REF_DATE)


def test_conservative_privacy_appetite_holds_and_escalates(graph, overlay):
    result = evaluate(graph, hr_context(), overlay=overlay, system_id="hr-screening-ai", default_as_of=REF_DATE)
    assert result["matched_conflicts"] == [
        {
            "conflict_id": "conflict.priv-vs-ai-bias",
            "effective_appetite": "conservative",
            "selected_paths": ["conservative-synthetic-only-hold"],
        }
    ]
    assert result["escalation_required"] is True
    assert "conflict.bias.counsel-hold-gate" in result["required_controls"]


def test_balanced_appetite_selects_the_art_10_5_carveout(graph, overlay):
    ctx = hr_context()
    ctx["domain_overrides"] = {"privacy": "balanced", "ai-governance": "balanced"}
    result = evaluate(graph, ctx, overlay=overlay, system_id="hr-screening-ai", default_as_of=REF_DATE)
    assert result["matched_conflicts"][0]["selected_paths"] == ["eea-high-risk-art10-5-carveout"]
    assert result["matched_resolution_modes"] == ["synthesized_carveout"]


def test_expired_exception_is_not_applied_at_runtime(graph, overlay):
    ctx = hr_context()
    ctx["as_of_date"] = "2027-07-01"  # after the example exception expires (2027-06-30)
    result = evaluate(graph, ctx, overlay=overlay, system_id="hr-screening-ai", default_as_of=REF_DATE)
    assert result["waived_controls"] == []
    assert "priv.min.retention-ttl" in result["required_controls"]
    assert any("expired" in w for w in result["exception_warnings"])


def test_drifted_exception_is_void_at_runtime(graph, overlay):
    drifted = json.loads(json.dumps(overlay))
    drifted["approved_exceptions"][0]["approved_for_uuid"] = "00000000-0000-5000-8000-000000000000"
    result = evaluate(graph, hr_context(), overlay=drifted, system_id="hr-screening-ai", default_as_of=REF_DATE)
    assert result["waived_controls"] == []
    assert any("re-approve" in w for w in result["exception_warnings"])


def test_time_travel_before_a_law_applies(graph):
    ctx = hr_context()
    ctx["as_of_date"] = "2018-01-01"  # before GDPR application (2018-05-25)
    result = evaluate(graph, ctx, default_as_of=REF_DATE)
    assert "priv.data-minimization" not in result["matched_principles"]


def test_missing_metric_surfaces_as_unknown_not_as_no_obligation(graph):
    ctx = read_yaml(ROOT / "evals/eval.unknown-threshold-and-sanctions.yaml")["system_context"]
    result = evaluate(graph, ctx, default_as_of=REF_DATE)
    assert result["unknown_threshold_principles"] == [
        {"principle_id": "priv.il-sensitive-minimization", "missing_metrics": ["authorized_users_count"]}
    ]


def test_answers_carry_citations(graph, overlay):
    result = evaluate(graph, hr_context(), overlay=overlay, system_id="hr-screening-ai", default_as_of=REF_DATE)
    cited = {(c["principle_id"], c["source_id"]) for c in result["citations"]}
    assert ("ai.bias-monitoring", "eu.ai-act.2024") in cited
    assert all(c["url"].startswith("https://") for c in result["citations"])
