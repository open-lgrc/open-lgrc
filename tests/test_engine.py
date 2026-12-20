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


def test_balanced_appetite_selects_the_art_4a_1_path(graph, overlay):
    balanced_org = json.loads(json.dumps(overlay))
    balanced_org["domain_overrides"]["privacy"] = "balanced"
    ctx = hr_context()
    ctx["domain_overrides"] = {"privacy": "balanced", "ai-governance": "balanced"}
    result = evaluate(graph, ctx, overlay=balanced_org, system_id="hr-screening-ai", default_as_of=REF_DATE)
    assert result["matched_conflicts"][0]["selected_paths"] == ["eu-high-risk-provider-art4a-1"]
    assert result["matched_resolution_modes"] == ["concurrent_bounded_compliance"]
    assert result["escalation_required"] is False


def test_context_cannot_loosen_the_organizations_declared_appetite(graph, overlay):
    # The overlay declares privacy: conservative. A caller asking for balanced must not get a looser answer.
    ctx = hr_context()
    ctx["domain_overrides"] = {"privacy": "pragmatic", "ai-governance": "pragmatic"}
    ctx["risk_appetite"] = "pragmatic"
    result = evaluate(graph, ctx, overlay=overlay, system_id="hr-screening-ai", default_as_of=REF_DATE)
    assert result["effective_appetites"]["privacy"] == "conservative"
    assert result["matched_conflicts"][0]["effective_appetite"] == "conservative"
    assert result["escalation_required"] is True


def test_default_appetite_is_conservative(graph):
    ctx = hr_context()
    ctx.pop("risk_appetite")
    ctx.pop("domain_overrides")
    result = evaluate(graph, ctx, default_as_of=REF_DATE)
    assert set(result["effective_appetites"].values()) == {"conservative"}


def test_missing_nexus_is_undetermined_not_dropped(graph):
    ctx = {"jurisdictions": ["DE"], "actor_roles": ["controller"], "triggers": ["personal_data_collection"], "risk_appetite": "balanced"}
    result = evaluate(graph, ctx, default_as_of=REF_DATE)
    assert result["matched_principles"] == []
    assert result["unknown_nexus_principles"] == [
        {"principle_id": "priv.data-minimization", "missing_nexus": ["corporate_establishment", "customer_markets"]}
    ]
    assert result["needs_more_information"] is True


def test_partial_nexus_still_reports_the_missing_kinds(graph):
    ctx = {
        "jurisdictions": ["DE"],
        "jurisdiction_nexus": {"compute_regions": ["DE"]},
        "actor_roles": ["controller"],
        "triggers": ["personal_data_collection"],
    }
    result = evaluate(graph, ctx, default_as_of=REF_DATE)
    assert [u["principle_id"] for u in result["unknown_nexus_principles"]] == ["priv.data-minimization"]


def test_supplied_nexus_outside_scope_is_not_applicable(graph):
    ctx = {
        "jurisdictions": ["DE"],
        "jurisdiction_nexus": {"corporate_establishment": ["US"], "customer_markets": ["US"], "compute_regions": ["DE"]},
        "actor_roles": ["controller"],
        "triggers": ["personal_data_collection"],
    }
    result = evaluate(graph, ctx, default_as_of=REF_DATE)
    assert result["unknown_nexus_principles"] == []
    assert "priv.data-minimization" not in result["matched_principles"]


def test_potential_conflict_is_flagged_when_a_party_is_undetermined(graph, overlay):
    ctx = hr_context()
    ctx.pop("jurisdiction_nexus")
    result = evaluate(graph, ctx, default_as_of=REF_DATE)  # no overlay system: nexus unknown
    assert result["matched_conflicts"] == []
    assert result["potential_conflicts"] == ["conflict.priv-vs-ai-bias"]


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), True, "150", -5])
def test_metric_values_must_be_finite_numbers_within_range(graph, bad):
    ctx = read_yaml(ROOT / "evals/eval.unknown-threshold-and-sanctions.yaml")["system_context"]
    ctx["metrics"] = {"authorized_users_count": bad}
    with pytest.raises(ContextError):
        evaluate(graph, ctx, default_as_of=REF_DATE)


def test_uk_alias_is_read_as_gb_with_a_notice(graph):
    base = {
        "jurisdictions": ["GB"],
        "jurisdiction_nexus": {"corporate_establishment": ["GB"], "customer_markets": ["GB"]},
        "actor_roles": ["controller"],
        "triggers": ["personal_data_collection"],
    }
    iso = evaluate(graph, base, default_as_of=REF_DATE)
    alias = evaluate(graph, json.loads(json.dumps(base).replace('"GB"', '"UK"')), default_as_of=REF_DATE)
    assert iso["matched_principles"] == alias["matched_principles"] == ["priv.data-minimization"]
    assert any("'UK' was read as 'GB'" in n for n in alias["jurisdiction_notices"])


def test_uncovered_jurisdiction_is_flagged(graph):
    ctx = {"jurisdictions": ["JP"], "actor_roles": ["controller"], "triggers": ["personal_data_collection"]}
    result = evaluate(graph, ctx, default_as_of=REF_DATE)
    assert result["matched_principles"] == []
    assert any("No principle in this graph is scoped to JP" in n for n in result["jurisdiction_notices"])


@pytest.mark.parametrize("code", ["DE\n", "de", "DEU", "", "U-K"])
def test_malformed_jurisdiction_codes_are_refused(graph, code):
    ctx = {"jurisdictions": [code], "actor_roles": ["controller"], "triggers": ["personal_data_collection"]}
    with pytest.raises(ContextError):
        evaluate(graph, ctx, default_as_of=REF_DATE)


def test_unknown_actor_role_is_refused(graph):
    ctx = hr_context()
    ctx["actor_roles"] = ["data_controller"]
    with pytest.raises(ContextError) as info:
        evaluate(graph, ctx, default_as_of=REF_DATE)
    assert "controller" in str(info.value)


def test_late_evaluation_warns_about_overdue_reviews(graph, overlay):
    ctx = hr_context()
    ctx["as_of_date"] = "2027-06-01"
    result = evaluate(graph, ctx, overlay=overlay, system_id="hr-screening-ai", default_as_of=REF_DATE)
    assert any("ai.special-category-bias-detection" in w and "review was due" in w for w in result["review_warnings"])


def test_every_matched_principle_carries_its_review_status(graph, overlay):
    result = evaluate(graph, hr_context(), overlay=overlay, system_id="hr-screening-ai", default_as_of=REF_DATE)
    upcoming = {u["principle_id"] for u in result["upcoming_principles"]}
    assert upcoming == {"ai.high-risk-bias-examination"}
    assert set(result["principle_review"]) == set(result["matched_principles"]) | upcoming
    assert all(r["verified"] is False and r["review_method"] is None for r in result["principle_review"].values())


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
        {"principle_id": "priv.il-high-security-level", "missing_metrics": ["authorized_users_count", "records_count"]}
    ]
    # Purpose limitation and notice apply whatever the number of users; only the security level waits for the counts.
    assert "priv.il-purpose-limitation" in result["matched_principles"]


def test_answers_carry_citations(graph, overlay):
    result = evaluate(graph, hr_context(), overlay=overlay, system_id="hr-screening-ai", default_as_of=REF_DATE)
    cited = {(c["principle_id"], c["source_id"]) for c in result["citations"]}
    assert ("ai.special-category-bias-detection", "eu.ai-act.2024") in cited
    assert all(c["url"].startswith("https://") for c in result["citations"])


def test_eu_art50_assistive_editing_carveout_and_upcoming_date(graph):
    base = {
        "as_of_date": "2026-12-20",
        "jurisdictions": ["DE"],
        "jurisdiction_nexus": {"customer_markets": ["DE"]},
        "actor_roles": ["ai_provider"],
        "triggers": ["ai_direct_user_interaction", "synthetic_content_generation", "assistive_standard_editing_only"],
    }
    carved_out = evaluate(graph, base, default_as_of=REF_DATE)
    assert carved_out["matched_principles"] == ["ai.eu-transparency-disclosure"]

    before_aug = {**base, "as_of_date": "2026-06-01", "triggers": ["ai_direct_user_interaction", "synthetic_content_generation"]}
    upcoming = evaluate(graph, before_aug, default_as_of=REF_DATE)
    assert upcoming["matched_principles"] == []
    assert upcoming["upcoming_principles"] == [
        {"principle_id": "ai.eu-synthetic-content-marking", "applies_from": "2026-08-02", "needs_more_information": False},
        {"principle_id": "ai.eu-transparency-disclosure", "applies_from": "2026-08-02", "needs_more_information": False},
    ]


def test_china_decree_790_10m_threshold_boundary_and_fail_closed(graph):
    base = {
        "as_of_date": "2026-12-20",
        "jurisdictions": ["CN"],
        "jurisdiction_nexus": {"customer_markets": ["CN"]},
        "actor_roles": ["controller"],
        "triggers": ["personal_data_collection", "network_data_processing"],
    }
    unknown = evaluate(graph, base, default_as_of=REF_DATE)
    assert unknown["matched_principles"] == ["priv.cn-network-data-baseline"]
    assert unknown["needs_more_information"] is True
    assert unknown["unknown_threshold_principles"] == [{"principle_id": "priv.cn-large-scale-network-data", "missing_metrics": ["records_count"]}]

    below = evaluate(graph, {**base, "metrics": {"records_count": 9_999_999}}, default_as_of=REF_DATE)
    assert below["matched_principles"] == ["priv.cn-network-data-baseline"]
    assert below["needs_more_information"] is False

    at_threshold = evaluate(graph, {**base, "metrics": {"records_count": 10_000_000}}, default_as_of=REF_DATE)
    assert at_threshold["matched_principles"] == ["priv.cn-large-scale-network-data", "priv.cn-network-data-baseline"]
