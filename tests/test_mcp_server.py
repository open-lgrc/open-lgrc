from __future__ import annotations

import datetime as dt
import hashlib
import importlib
import json
import logging
import math
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from conftest import REF_DATE, ROOT, read_yaml, write_yaml
from open_lgrc import __version__, cli
from open_lgrc.constants import AI_RISK_TIERS, APPETITES, DOMAINS, SCHEMA_VERSION, Layout
from open_lgrc.engine import DEFAULT_APPETITE, NEXUS_KINDS, _review_status, evaluate
from open_lgrc.engine import context_problems as engine_context_problems
from open_lgrc.mcp_server import (
    DISCLAIMER,
    TOOL_ARGUMENTS,
    TOOL_NAMES,
    LgrcTools,
    ServerSetupError,
    ToolInputError,
    build_server,
    cited_text,
    cmd_mcp,
    find_schemas_dir,
    load_tools,
    suggest,
)

GRAPH = ROOT / Layout.DIST_GRAPH
OVERLAY = ROOT / "examples/overlays/org-overlay.example.yaml"
EVAL = ROOT / "evals/eval.saas-llm-eu-il.yaml"
PAIR = ["priv.data-minimization", "ai.bias-monitoring"]
ENVELOPE = {"tool", "package_version", "graph_digest", "graph_schema_version", "reference_date", "disclaimer"}


def schema(name: str) -> dict:
    return json.loads((ROOT / "schemas" / f"{name}.schema.json").read_text())


def hr_context() -> dict:
    return read_yaml(EVAL)["system_context"]


def run_async(scenario):
    anyio = pytest.importorskip("anyio")
    return anyio.run(scenario)


def refusal(tools: LgrcTools, tool: str, arguments: dict) -> dict:
    """Call a tool as the MCP adapter does and return the refusal, which must carry the full envelope."""
    payload, is_error = tools.answer(tool, arguments)
    assert is_error is True, payload
    assert ENVELOPE <= set(payload), payload
    return payload


@pytest.fixture(scope="module")
def tools() -> LgrcTools:
    return load_tools(GRAPH, overlay_path=OVERLAY, today=lambda: REF_DATE)


@pytest.fixture(scope="module")
def bare_tools() -> LgrcTools:
    return load_tools(GRAPH, today=lambda: REF_DATE)


@pytest.fixture(scope="module")
def server(tools):
    pytest.importorskip("mcp.server.mcpserver")
    return build_server(tools)


# Published contract ---------------------------------------------------------------------------------


def test_tool_names_match_the_published_contract():
    assert schema("mcp-query")["properties"]["request"]["properties"]["tool"]["enum"] == list(TOOL_NAMES)
    assert list(TOOL_ARGUMENTS) == list(TOOL_NAMES)


def test_mcp_context_reuses_the_eval_contract_for_shared_fields():
    mcp_context = schema("mcp-query")["properties"]["request"]["properties"]["context"]["properties"]
    eval_context = schema("eval")["properties"]["system_context"]["properties"]
    assert set(eval_context) <= set(mcp_context)
    for key in ("as_of_date", "jurisdictions", "jurisdiction_nexus", "data_flows", "triggers", "domain_overrides", "company_maturity_tier"):
        assert mcp_context[key] == eval_context[key], key
    assert mcp_context["risk_appetite"] == eval_context["risk_appetite"]
    assert mcp_context["ai_risk_tier"] == eval_context["ai_risk_tier"]


@pytest.mark.parametrize("path", sorted((ROOT / "evals").glob("*.yaml")), ids=lambda p: p.name)
def test_every_golden_eval_context_is_a_valid_mcp_context(tools, path):
    assert tools.context_problems(read_yaml(path)["system_context"]) == []


def test_request_contract_lists_exactly_the_arguments_of_each_tool():
    request = schema("mcp-query")["properties"]["request"]
    branches = {branch["if"]["properties"]["tool"]["const"]: branch["then"] for branch in request["allOf"]}
    assert list(branches) == list(TOOL_NAMES)
    for tool, (required, optional) in TOOL_ARGUMENTS.items():
        assert branches[tool].get("required", []) == list(required), tool
        assert branches[tool]["propertyNames"]["enum"] == ["tool", *required, *optional], tool
    assert set(request["properties"]) == {"tool"} | {name for required, optional in TOOL_ARGUMENTS.values() for name in required + optional}
    assert request["required"] == ["tool"] and request["additionalProperties"] is False


def test_request_contract_and_server_accept_and_refuse_the_same_calls(tools):
    contract = schema("mcp-query")
    validator = Draft202012Validator({"$schema": contract["$schema"], **contract["properties"]["request"]}, format_checker=FormatChecker())
    accepted = [
        {"tool": "lgrc_vocabulary"},
        {"tool": "lgrc_evaluate_context", "context": hr_context(), "system_id": "hr-screening-ai"},
        {"tool": "lgrc_evaluate_context", "context": hr_context(), "system_id": None},
        {"tool": "lgrc_get_principle", "principle_id": "priv.data-minimization"},
        {"tool": "lgrc_get_source", "source_id": "eu.gdpr.2016"},
        {"tool": "lgrc_check_conflict", "principle_ids": PAIR},
        {"tool": "lgrc_list_principles"},
        {"tool": "lgrc_list_principles", "domain": "privacy", "jurisdiction": "UK"},
        {"tool": "lgrc_list_principles", "domain": None, "jurisdiction": "GLOBAL"},
    ]
    refused = [
        {"tool": "lgrc_get_principle", "principle_id": "priv.data-minimization", "context": hr_context()},
        {"tool": "lgrc_evaluate_context", "principle_id": "priv.data-minimization"},
        {"tool": "lgrc_evaluate_context", "context": hr_context(), "systemId": "hr-screening-ai"},
        {"tool": "lgrc_evaluate_context", "context": hr_context(), "system_id": "HR Screening"},
        {"tool": "lgrc_vocabulary", "domain": "privacy"},
        {"tool": "lgrc_check_conflict"},
        {"tool": "lgrc_check_conflict", "principle_ids": []},
        {"tool": "lgrc_get_source"},
        {"tool": "lgrc_list_principles", "domain": "privcy"},
        {"tool": "lgrc_list_principles", "jurisdiction": "de"},
    ]
    for request in accepted:
        assert not list(validator.iter_errors(request)), request
        arguments = {key: value for key, value in request.items() if key != "tool"}
        assert tools.answer(request["tool"], arguments)[1] is False, request
    for request in refused:
        assert list(validator.iter_errors(request)), request
        arguments = {key: value for key, value in request.items() if key != "tool"}
        refusal(tools, request["tool"], arguments)


def test_published_input_schemas_are_the_contract_arguments_and_nothing_else(tools):
    arguments = schema("mcp-query")["properties"]["request"]["properties"]
    for tool, (required, optional) in TOOL_ARGUMENTS.items():
        published = tools.input_schemas[tool]
        assert published["type"] == "object"
        assert published["additionalProperties"] is False
        assert published.get("required", []) == list(required)
        assert published["properties"] == {name: arguments[name] for name in required + optional}


# lgrc_vocabulary -----------------------------------------------------------------------------------


def test_vocabulary_lists_the_exact_ids_agents_must_use(tools, baseline):
    vocabulary = tools.vocabulary()
    assert [t["id"] for t in vocabulary["triggers"]] == [t["id"] for t in baseline["taxonomy"]["triggers"]]
    assert set(vocabulary["triggers"][0]) == {"id", "domain", "description", "synonyms", "positive_examples", "excludes"}
    assert {m["id"]: m["unit"] for m in vocabulary["metrics"]}["authorized_users_count"] == "count"
    # The engine checks actor roles against the graph's taxonomy, which the compiler takes from principle.schema.json.
    assert vocabulary["actor_roles"] == baseline["taxonomy"]["actor_roles"] == schema("principle")["$defs"]["actorRole"]["enum"]
    assert vocabulary["nexus_kinds"] == list(NEXUS_KINDS)
    assert "DE" in vocabulary["jurisdictions"]["blocs"]["EU"]
    assert vocabulary["jurisdictions"]["federal_prefixes"] == ["US", "CA"]
    assert vocabulary["risk_appetites"] == list(APPETITES)
    assert vocabulary["domains"] == list(DOMAINS)
    assert vocabulary["ai_risk_tiers"] == list(AI_RISK_TIERS)
    assert [s["system_id"] for s in vocabulary["overlay"]["systems"]] == ["hr-screening-ai", "enterprise-billing-kyb"]
    assert "applies this overlay's default_risk_appetite and domain_overrides itself" in vocabulary["overlay"]["note"]
    assert vocabulary["context_schema"]["required"] == ["jurisdictions", "actor_roles", "triggers"]


def test_documented_default_risk_appetite_is_what_the_engine_uses(bare_tools):
    assert bare_tools.vocabulary()["default_risk_appetite"] == DEFAULT_APPETITE == "conservative"
    context = hr_context()
    del context["risk_appetite"], context["domain_overrides"]
    implicit = bare_tools.evaluate_context(context)["evaluation"]
    explicit = bare_tools.evaluate_context({**context, "risk_appetite": DEFAULT_APPETITE})["evaluation"]
    assert implicit == explicit
    assert implicit["effective_appetites"] == dict.fromkeys(DOMAINS, "conservative")
    assert implicit["matched_conflicts"], "the scenario must reach a conflict, or the default appetite is not exercised"
    assert implicit["escalation_required"] is True


def test_vocabulary_lists_the_covered_jurisdictions_and_the_aliases(bare_tools):
    jurisdictions = bare_tools.vocabulary()["jurisdictions"]
    assert jurisdictions["aliases"] == {"UK": "GB", "EL": "GR"}
    covered = jurisdictions["covered"]
    assert {"GB", "IL", "US", "DE", "GR", "NO"} <= set(covered)  # NO through the EEA
    assert not {"UK", "EL", "CA", "EU", "EEA"} & set(covered)
    assert jurisdictions["covered_subdivisions_of"] == ["US"]

    def notices(code: str) -> list[str]:
        context = {"as_of_date": "2026-12-15", "jurisdictions": [code], "actor_roles": ["controller"], "triggers": ["personal_data_collection"]}
        return bare_tools.evaluate_context(context)["evaluation"]["jurisdiction_notices"]

    # The list says what the engine says: no notice for a covered code, a notice for any other.
    for code in [*covered, "US-CA"]:
        assert not any(notice.startswith("No principle in this graph is scoped to") for notice in notices(code)), code
    for code in ("JP", "CA", "CA-ON", "GB-SCT"):
        expected = f"No principle in this graph is scoped to {code}; an empty result for {code} does not mean there are no obligations there"
        assert expected in notices(code), code


# Envelope and determinism ----------------------------------------------------------------------------


def test_every_tool_result_carries_version_digest_and_disclaimer(tools):
    digest = cli.load_graph(GRAPH).digest
    results = [
        tools.vocabulary(),
        tools.evaluate_context(hr_context(), "hr-screening-ai"),
        tools.get_principle("priv.data-minimization"),
        tools.get_source("eu.gdpr.2016"),
        tools.check_conflict(PAIR),
        tools.list_principles(),
    ]
    for name, result in zip(TOOL_NAMES, results, strict=True):
        assert result["tool"] == name
        assert result["package_version"] == __version__
        assert result["graph_digest"] == digest
        assert result["graph_schema_version"] == SCHEMA_VERSION
        assert result["disclaimer"] == "Informational only, not legal advice. Verify against the cited official texts."


def test_refusals_carry_the_same_envelope(tools):
    with pytest.raises(ToolInputError) as info:
        tools.get_principle("priv.nope")
    payload = tools.error_payload("lgrc_get_principle", info.value)
    assert payload["error"] == "unknown_id"
    assert payload["problems"] == info.value.problems
    assert payload["package_version"] == __version__
    assert payload["graph_digest"] == tools.graph.digest and payload["disclaimer"] == DISCLAIMER


def test_results_are_deterministic_and_do_not_expose_the_loaded_graph(tools):
    first = tools.get_principle("priv.data-minimization")
    first["principle"]["rule"]["summary"] = "tampered"
    assert tools.get_principle("priv.data-minimization")["principle"]["rule"]["summary"] != "tampered"
    assert tools.evaluate_context(hr_context(), "hr-screening-ai") == tools.evaluate_context(hr_context(), "hr-screening-ai")


# lgrc_evaluate_context -------------------------------------------------------------------------------


def test_evaluate_context_returns_the_engine_answer_unchanged(tools):
    result = tools.evaluate_context(hr_context(), "hr-screening-ai")
    expected = evaluate(cli.load_graph(GRAPH), hr_context(), overlay=read_yaml(OVERLAY), system_id="hr-screening-ai", default_as_of=REF_DATE)
    assert result["evaluation"] == expected
    assert result["evaluation"]["escalation_required"] is True
    assert result["as_of_date_source"] == "context"
    assert result["overlay"]["digest"] == "sha256:" + hashlib.sha256(OVERLAY.read_bytes()).hexdigest()
    contract = schema("mcp-query")
    response_schema = {"$schema": contract["$schema"], **contract["properties"]["response"]}
    errors = list(Draft202012Validator(response_schema, format_checker=FormatChecker()).iter_errors(result["evaluation"]))
    assert not errors, [e.message for e in errors]


def test_evaluate_context_matches_the_cli_byte_for_byte(tools, capsys):
    code = cli.main(["evaluate", "--graph", str(GRAPH), "--context", str(EVAL), "--overlay", str(OVERLAY), "--system-id", "hr-screening-ai"])
    assert code == 0
    printed = capsys.readouterr().out
    evaluation = tools.evaluate_context(hr_context(), "hr-screening-ai")["evaluation"]
    assert printed == json.dumps(evaluation, indent=2, ensure_ascii=False) + "\n"


def test_notes_add_only_what_the_evaluation_does_not_say(tools):
    result = tools.evaluate_context(hr_context(), "hr-screening-ai")
    assert result["notes"] == [
        "Overlay system 'hr-screening-ai' supplied actor_roles, jurisdiction_nexus, ai_risk_tier; "
        "the overlay takes precedence over the context for these."
    ]
    evaluation = result["evaluation"]
    # The engine applies the overlay's appetite itself (ethics-trade-sanctions: conservative, context: balanced).
    assert evaluation["effective_appetites"]["ethics-trade-sanctions"] == "conservative"
    assert evaluation["escalation_required"] is True


def test_unknown_vocabulary_is_rejected_with_every_problem_and_a_suggestion(tools):
    context = hr_context()
    context["triggers"] = ["bias_testin", "pii_collection"]
    context["actor_roles"] = ["controler"]
    context["metrics"] = {"authorized_user_count": 150}
    context["riskappetite"] = "conservative"
    with pytest.raises(ToolInputError) as info:
        tools.evaluate_context(context, "hr-screening-ai")
    assert info.value.code == "invalid_context"
    problems = info.value.problems
    assert len(problems) == 5, problems
    expected = [
        "'riskappetite'; did you mean 'risk_appetite'?",
        "unknown trigger 'bias_testin'; did you mean 'bias_testing'?",
        "'pii_collection' is a synonym, not a trigger id; use 'personal_data_collection'",
        "unknown actor role 'controler'; did you mean 'controller'",
        "unknown metric 'authorized_user_count'; did you mean 'authorized_users_count'?",
    ]
    for fragment in expected:
        assert any(fragment in problem for problem in problems), (fragment, problems)


def test_schema_violations_are_reported_with_their_location(tools):
    context = hr_context()
    context["as_of_date"] = "2026-02-30"
    context["jurisdictions"] = ["de"]
    context["ai_risk_tier"] = "High"
    context["metrics"] = {"authorized_users_count": -1}
    with pytest.raises(ToolInputError) as info:
        tools.evaluate_context(context)
    text = "\n".join(info.value.problems)
    assert "context.as_of_date: '2026-02-30' is not a 'date'" in text
    assert "context.jurisdictions[0]: 'de' is not an ISO 3166 code such as 'DE', 'GB' or 'US-CA'; did you mean 'DE'?" in text
    assert "context.ai_risk_tier" in text
    assert "context.metrics.authorized_users_count: -1 is below the minimum 0" in text


def test_context_must_be_an_object(tools):
    with pytest.raises(ToolInputError, match="context must be a JSON object, not an array"):
        tools.evaluate_context(["DE"])
    with pytest.raises(ToolInputError, match="context is required"):
        tools.evaluate_context(None)


def test_system_id_problems_are_explicit(tools, bare_tools):
    with pytest.raises(ToolInputError) as info:
        tools.evaluate_context(hr_context(), "hr-screening")
    assert "did you mean 'hr-screening-ai'?" in info.value.problems[0]
    with pytest.raises(ToolInputError) as info:
        bare_tools.evaluate_context(hr_context(), "hr-screening-ai")
    assert "started without --overlay" in info.value.problems[0]
    with pytest.raises(ToolInputError) as info:
        tools.evaluate_context(hr_context(), "HR Screening")
    assert any(problem.startswith("system_id: 'HR Screening' does not match") for problem in info.value.problems)
    with pytest.raises(ToolInputError, match="system_id must be a string or null, not a number"):
        tools.evaluate_context(hr_context(), 5)


def test_missing_as_of_date_uses_the_server_clock_and_says_so(tools):
    context = hr_context()
    del context["as_of_date"]
    result = tools.evaluate_context(context, "hr-screening-ai")
    assert result["evaluation"]["evaluated_as_of_date"] == REF_DATE.isoformat()
    assert result["as_of_date_source"] == "server_clock"
    assert any("as_of_date was not given" in note for note in result["notes"])


@pytest.mark.parametrize("nexus", [None, {"compute_regions": ["DE"]}], ids=["no nexus", "only compute regions"])
def test_a_missing_nexus_kind_is_reported_by_the_engine_as_undetermined(bare_tools, nexus):
    context = hr_context()
    del context["jurisdiction_nexus"]
    if nexus:
        context["jurisdiction_nexus"] = nexus
    result = bare_tools.evaluate_context(context)
    evaluation = result["evaluation"]
    missing = ["corporate_establishment", "customer_markets"]
    assert evaluation["unknown_nexus_principles"] == [
        {"principle_id": "ai.bias-monitoring", "missing_nexus": missing},
        {"principle_id": "priv.data-minimization", "missing_nexus": missing},
    ]
    assert evaluation["needs_more_information"] is True
    assert evaluation["potential_conflicts"] == ["conflict.priv-vs-ai-bias"]
    assert "priv.data-minimization" not in evaluation["matched_principles"]
    assert not any("nexus" in note for note in result["notes"]), "the engine reports it; a note would repeat it"


def test_missing_metric_is_reported_by_the_engine_as_undetermined(bare_tools):
    context = read_yaml(ROOT / "evals/eval.unknown-threshold-and-sanctions.yaml")["system_context"]
    result = bare_tools.evaluate_context(context)
    assert result["evaluation"]["unknown_threshold_principles"] == [
        {"principle_id": "priv.il-sensitive-minimization", "missing_metrics": ["authorized_users_count"]}
    ]
    assert result["evaluation"]["needs_more_information"] is True
    assert not any("metric" in note for note in result["notes"]), "the engine reports it; a note would repeat it"


@pytest.mark.parametrize(
    ("value", "fragment"),
    [
        (math.nan, "nan is not a finite number; omit the metric if it is unknown"),
        (math.inf, "inf is not a finite number; omit the metric if it is unknown"),
        (-math.inf, "-inf is not a finite number; omit the metric if it is unknown"),
        (10**400, "is too large to evaluate"),
    ],
    ids=["nan", "infinity", "minus infinity", "beyond float range"],
)
def test_unusable_metric_values_are_refused_with_every_other_problem(tools, value, fragment):
    context = hr_context()
    context["metrics"] = {"authorized_users_count": value}
    context["triggers"].append("bias_testin")
    with pytest.raises(ToolInputError) as info:
        tools.evaluate_context(context, "hr-screening-ai")
    problems = info.value.problems
    assert any(problem.startswith("context.metrics.authorized_users_count: ") and fragment in problem for problem in problems), problems
    assert any("unknown trigger 'bias_testin'" in problem for problem in problems), problems


def test_jurisdiction_codes_must_be_exact_iso_codes_everywhere(tools):
    context = hr_context()
    context["jurisdictions"] = ["DE\n", "IL"]
    context["jurisdiction_nexus"]["customer_markets"] = ["DE\n"]
    context["data_flows"] = [{"from": "IL", "to": "uk"}]
    context["triggers"].append("bias_testin")
    with pytest.raises(ToolInputError) as info:
        tools.evaluate_context(context)
    assert info.value.problems == [
        "context.jurisdictions[0]: 'DE\\n' is not an ISO 3166 code such as 'DE', 'GB' or 'US-CA'; did you mean 'DE'?",
        "context.jurisdiction_nexus.customer_markets[0]: 'DE\\n' is not an ISO 3166 code such as 'DE', 'GB' or 'US-CA'; did you mean 'DE'?",
        "context.data_flows[0].to: 'uk' is not an ISO 3166 code such as 'DE', 'GB' or 'US-CA'; did you mean 'GB'?",
        "context.triggers: unknown trigger 'bias_testin'; did you mean 'bias_testing'?",
    ]
    with pytest.raises(ToolInputError, match="did you mean 'DE'"):
        tools.list_principles(jurisdiction="DE\n")


def test_uk_and_el_are_read_as_gb_and_gr_and_uncovered_codes_are_flagged(bare_tools):
    def evaluation(code: str) -> dict:
        context = {
            "as_of_date": "2026-12-15",
            "jurisdictions": [code],
            "jurisdiction_nexus": {"corporate_establishment": [code], "customer_markets": [code]},
            "actor_roles": ["controller"],
            "triggers": ["personal_data_collection"],
        }
        return bare_tools.evaluate_context(context)["evaluation"]

    gb, uk, el, jp = evaluation("GB"), evaluation("UK"), evaluation("EL"), evaluation("JP")
    assert gb["matched_principles"] == uk["matched_principles"] == el["matched_principles"] == ["priv.data-minimization"]
    assert gb["jurisdiction_notices"] == []
    assert "context.jurisdictions: 'UK' was read as 'GB' (ISO 3166-1)" in uk["jurisdiction_notices"]
    assert "context.jurisdictions: 'EL' was read as 'GR' (ISO 3166-1)" in el["jurisdiction_notices"]
    assert jp["matched_principles"] == []
    assert any(notice.startswith("No principle in this graph is scoped to JP;") for notice in jp["jurisdiction_notices"])


def test_an_evaluation_after_the_graphs_reference_date_says_so(tools):
    context = hr_context()
    context["as_of_date"] = "2030-01-01"
    result = tools.evaluate_context(context, "hr-screening-ai")
    days = (dt.date(2030, 1, 1) - REF_DATE).days
    gap = [note for note in result["notes"] if "reference date" in note]
    assert len(gap) == 1 and gap[0].startswith(f"The evaluation date 2030-01-01 is {days} days after the graph's reference date 2026-12-15.")
    assert "principle ai.bias-monitoring: review was due on 2027-03-15; re-verify before relying on it" in result["evaluation"]["review_warnings"]
    assert not any("reference date" in note for note in tools.evaluate_context(hr_context(), "hr-screening-ai")["notes"])


def test_review_status_comes_with_every_principle(tools):
    evaluation = tools.evaluate_context(hr_context(), "hr-screening-ai")["evaluation"]
    assert set(evaluation["principle_review"]) == set(evaluation["matched_principles"])
    assert all(review["verified"] is False for review in evaluation["principle_review"].values())
    for row in tools.list_principles()["principles"]:
        review = {key: row[key] for key in ("maturity", "review_method", "ai_assisted", "verified")}
        assert review == _review_status(tools.graph.principles[row["id"]]), row["id"]
    assert tools.get_principle("ai.bias-monitoring")["verification"] == _review_status(tools.graph.principles["ai.bias-monitoring"])


ENGINE_REFUSALS = {
    "trailing newline in a jurisdiction": lambda c: c.update(jurisdictions=["DE\n"]),
    "trailing newline in a nexus code": lambda c: c["jurisdiction_nexus"].update(compute_regions=["DE\n"]),
    "trailing newline in a data flow": lambda c: c.update(data_flows=[{"from": "IL", "to": "DE\n"}]),
    "lowercase code": lambda c: c.update(jurisdictions=["de"]),
    "no jurisdiction": lambda c: c.update(jurisdictions=[]),
    "unknown nexus kind": lambda c: c["jurisdiction_nexus"].update(headquarters=["DE"]),
    "nan metric": lambda c: c.update(metrics={"authorized_users_count": math.nan}),
    "infinite metric": lambda c: c.update(metrics={"authorized_users_count": math.inf}),
    "boolean metric": lambda c: c.update(metrics={"authorized_users_count": True}),
    "string metric": lambda c: c.update(metrics={"authorized_users_count": "150"}),
    "metric below its minimum": lambda c: c.update(metrics={"authorized_users_count": -1}),
    "unknown metric": lambda c: c.update(metrics={"authorized_user_count": 1}),
    "unknown trigger": lambda c: c["triggers"].append("bias_testin"),
    "unknown actor role": lambda c: c.update(actor_roles=["controler"]),
    "unknown risk appetite": lambda c: c.update(risk_appetite="aggressive"),
    "unknown domain override": lambda c: c.update(domain_overrides={"privcy": "conservative"}),
    "unknown appetite in an override": lambda c: c.update(domain_overrides={"privacy": "strict"}),
    "unknown AI risk tier": lambda c: c.update(ai_risk_tier="High"),
}


@pytest.mark.parametrize("mutate", ENGINE_REFUSALS.values(), ids=ENGINE_REFUSALS)
def test_the_server_refuses_everything_the_engine_refuses(tools, mutate):
    context = hr_context()
    mutate(context)
    assert engine_context_problems(tools.graph, context), "the engine must refuse this context, or the case proves nothing"
    assert tools.context_problems(context), "the server must refuse it before the engine runs, with every other problem"


# lgrc_get_principle and lgrc_get_source ---------------------------------------------------------------


def test_get_principle_returns_the_rule_controls_and_resolved_citations(tools, baseline):
    result = tools.get_principle("priv.data-minimization")
    principle = result["principle"]
    assert principle["uuid"] == baseline["principles"]["priv.data-minimization"]["uuid"]
    assert {"rule", "applicability", "counsel", "risk_profile", "maturity", "lifecycle"} <= set(principle)
    assert "_compiled" not in principle
    assert result["compiled_status"]["ttl_status"] == "fresh"
    assert result["verification"] == {"maturity": "beta", "review_method": None, "ai_assisted": True, "verified": False}
    controls = {control["control_id"]: control for control in result["controls"]}
    assert controls["priv.min.field-allowlist"] == {
        "control_id": "priv.min.field-allowlist",
        "type": "technological",
        "waivable": False,
        "control": principle["counsel"]["technological"][0]["control"],
    }
    assert controls["priv.min.retention-ttl"]["waivable"] is True
    citations = {citation["source_id"]: citation for citation in result["citations"]}
    gdpr = citations["eu.gdpr.2016"]
    assert gdpr["authority_level"] == "binding"
    assert gdpr["url"] == "https://eur-lex.europa.eu/eli/reg/2016/679/oj/eng"
    assert gdpr["cited_text"]["status"] == "authoritative"
    assert [anchor["anchor_id"] for anchor in gdpr["anchors"]] == ["art-5-1-b", "art-5-1-c"]
    assert gdpr["verification_method"] == "ai_assisted_draft"
    assert citations["nist.privacy.1.0"]["cited_text"]["status"] == "not_declared"
    assert result["conflicts"] == ["conflict.priv-vs-ai-bias"]
    assert any("Treat this principle as unverified" in note for note in result["notes"])


def test_cited_text_distinguishes_authoritative_texts_from_translations(tools):
    israel = tools.get_principle("priv.il-sensitive-minimization")["citations"][0]
    assert israel["cited_text"]["status"] == "authoritative"
    assert israel["cited_text"]["language"] == "he"
    assert [text["language"] for text in israel["cited_text"]["translations"]] == ["en"]
    translated = {
        "canonical_url": "https://example.org/en",
        "languages": [
            {"code": "he", "is_authoritative": True, "url": "https://example.org/he"},
            {"code": "en", "is_authoritative": False, "url": "https://example.org/en"},
        ],
    }
    assert cited_text(translated)["status"] == "translation"


def test_get_source_returns_the_card_and_what_cites_it(tools):
    result = tools.get_source("il.ppl.1981")
    assert result["source"]["authority_level"] == "binding"
    assert "_compiled" not in result["source"]
    assert result["compiled_status"]["has_unofficial_translation"] is True
    assert result["cited_text"]["status"] == "authoritative"
    assert result["cited_by_principles"] == ["priv.il-sensitive-minimization"]
    assert tools.get_source("eu.gdpr.2016")["cited_by_conflicts"] == ["conflict.priv-vs-ai-bias"]
    assert any("only the authoritative-language text is legally binding" in note for note in result["notes"])


def test_unknown_ids_are_errors_with_suggestions(tools):
    with pytest.raises(ToolInputError) as info:
        tools.get_principle("priv.data-minimisation")
    assert info.value.code == "unknown_id"
    assert "did you mean 'priv.data-minimization'" in info.value.problems[0]
    with pytest.raises(ToolInputError) as info:
        tools.get_source("eu.gdpr.2018")
    assert "did you mean 'eu.gdpr.2016'" in info.value.problems[0]
    with pytest.raises(ToolInputError, match="principle_id is required"):
        tools.get_principle(None)


# lgrc_check_conflict and lgrc_list_principles -------------------------------------------------------------


def test_check_conflict_explains_every_path_without_choosing_one(tools):
    result = tools.check_conflict(["ai.bias-monitoring", "priv.data-minimization", "ai.bias-monitoring"])
    assert result["principle_ids"] == ["ai.bias-monitoring", "priv.data-minimization"]
    [conflict] = result["conflicts"]
    assert conflict["conflict_id"] == "conflict.priv-vs-ai-bias"
    assert conflict["tension"].startswith("GDPR Art. 5(1)(c)")
    assert len(conflict["precedence_logic"]) == 3
    paths = {path["path_id"]: path for path in conflict["resolution_paths"]}
    assert set(paths) == {"conservative-synthetic-only-hold", "eea-high-risk-art10-5-carveout"}
    hold = paths["conservative-synthetic-only-hold"]
    assert hold["risk_appetite_match"] == ["conservative"]
    assert [s["safeguard_id"] for s in hold["required_safeguards"]] == ["conflict.bias.counsel-hold-gate", "conflict.bias.synthetic-baseline"]
    assert {c["source_id"]: c["relation"] for c in conflict["citations"]} == {"eu.gdpr.2016": "mandates", "eu.ai-act.2024": "carveout"}
    assert any("does not select a resolution path" in note and "lgrc_evaluate_context" in note for note in result["notes"])


def test_check_conflict_without_a_recorded_conflict_says_so(tools):
    result = tools.check_conflict(["priv.data-minimization"])
    assert result["conflicts"] == []
    assert any("does not prove they are compatible" in note for note in result["notes"])


def test_check_conflict_rejects_bad_input(tools):
    with pytest.raises(ToolInputError) as info:
        tools.check_conflict([])
    assert info.value.code == "invalid_argument"
    with pytest.raises(ToolInputError) as info:
        tools.check_conflict(["priv.data-minimization", "ai.bias-monitor"])
    assert info.value.code == "unknown_id"
    assert "did you mean 'ai.bias-monitoring'" in info.value.problems[0]


def test_list_principles_filters_like_the_engine(tools, baseline):
    listed = tools.list_principles()
    assert [row["id"] for row in listed["principles"]] == sorted(baseline["principles"])
    assert listed["count"] == len(baseline["principles"])
    row = next(row for row in listed["principles"] if row["id"] == "priv.data-minimization")
    assert row == {
        "id": "priv.data-minimization",
        "title": "Collect and retain only strictly necessary personal data",
        "domain": "privacy",
        "jurisdictions": ["EEA", "GB"],
        "deontic": "obligation",
        "status": "active",
        "maturity": "beta",
        "review_method": None,
        "ai_assisted": True,
        "verified": False,
    }

    def ids(**filters):
        return [row["id"] for row in tools.list_principles(**filters)["principles"]]

    assert ids(domain="privacy") == ["priv.data-minimization", "priv.il-sensitive-minimization"]
    assert ids(jurisdiction="DE") == ["ai.bias-monitoring", "priv.data-minimization"]  # EEA-scoped principles cover DE
    assert ids(jurisdiction="US-CA") == ["ets.sanctions-50pct-screening"]  # US-scoped principles cover US-CA
    assert ids(domain="privacy", jurisdiction="IL") == ["priv.il-sensitive-minimization"]
    assert ids(jurisdiction="GLOBAL") == []


def test_list_principles_reads_aliases_and_flags_uncovered_codes(tools):
    def listing(code: str) -> tuple[list[str], list[str]]:
        result = tools.list_principles(jurisdiction=code)
        return [row["id"] for row in result["principles"]], result["jurisdiction_notices"]

    assert listing("GB") == (["priv.data-minimization"], [])
    assert listing("UK") == (["priv.data-minimization"], ["jurisdiction: 'UK' was read as 'GB' (ISO 3166-1)"])
    assert listing("EL") == (["ai.bias-monitoring", "priv.data-minimization"], ["jurisdiction: 'EL' was read as 'GR' (ISO 3166-1)"])
    assert listing("JP") == ([], ["No principle in this graph is scoped to JP; an empty result for JP does not mean there are no obligations there"])
    assert listing("GLOBAL") == ([], [])
    assert tools.list_principles(jurisdiction="UK")["filters"] == {"domain": None, "jurisdiction": "UK"}


def test_list_principles_rejects_unknown_filters_with_suggestions(tools):
    with pytest.raises(ToolInputError) as info:
        tools.list_principles(domain="privcy", jurisdiction="de")
    assert info.value.code == "invalid_argument"
    first, second = info.value.problems
    assert "did you mean 'privacy'?" in first
    assert "did you mean 'DE'?" in second


def test_suggestions_ignore_case_separators_and_camel_case_and_resolve_aliases():
    assert suggest("High Risk AI Deployment", ["high_risk_ai_deployment", "bias_testing"]) == ["high_risk_ai_deployment"]
    assert suggest("systemId", ["context", "system_id"]) == ["system_id"]
    aliases = {"pii_collection": ["personal_data_collection"]}
    assert suggest("pii_colection", ["personal_data_collection"], aliases=aliases) == ["personal_data_collection"]
    assert suggest("zzz", ["bias_testing"]) == []


# Arguments as the MCP adapter receives them ------------------------------------------------------------


@pytest.mark.parametrize(
    ("tool", "arguments", "fragment"),
    [
        ("lgrc_evaluate_context", {"systemId": "hr-screening-ai"}, "unexpected argument 'systemId'; did you mean 'system_id'?"),
        ("lgrc_evaluate_context", {"system": "hr-screening-ai"}, "unexpected argument 'system'; did you mean 'system_id'?"),
        ("lgrc_list_principles", {"domians": "privacy"}, "unexpected argument 'domians'; did you mean 'domain'?"),
        ("lgrc_get_principle", {"principle_id": "priv.data-minimization", "principleId": "x"}, "did you mean 'principle_id'?"),
        ("lgrc_vocabulary", {"verbose": True}, "unexpected argument 'verbose' (lgrc_vocabulary takes no arguments)"),
    ],
    ids=["systemId", "system", "domians", "principleId", "vocabulary argument"],
)
def test_unknown_argument_names_are_refused_not_dropped(tools, tool, arguments, fragment):
    if tool == "lgrc_evaluate_context":
        arguments = {"context": hr_context(), **arguments}
    payload = refusal(tools, tool, arguments)
    assert payload["error"] == "invalid_argument"
    assert any(fragment in problem for problem in payload["problems"]), payload["problems"]


def test_the_string_null_is_not_read_as_no_system(tools):
    payload = refusal(tools, "lgrc_evaluate_context", {"context": hr_context(), "system_id": "null"})
    assert payload["error"] == "invalid_context"
    assert payload["problems"] == [
        "system_id: unknown system 'null' in overlay 'Acme AI SaaS Ltd.'; no close match, see lgrc_vocabulary for the full list; "
        "to evaluate without a system, omit system_id or send JSON null"
    ]
    result, is_error = tools.answer("lgrc_evaluate_context", {"context": hr_context(), "system_id": None})
    assert is_error is False and result["system_id"] is None


@pytest.mark.parametrize(
    ("tool", "arguments", "code", "problem"),
    [
        (
            "lgrc_check_conflict",
            {"principle_ids": "priv.data-minimization"},
            "invalid_argument",
            "principle_ids must be a non-empty list of principle ids, not a string; see lgrc_list_principles",
        ),
        (
            "lgrc_check_conflict",
            {},
            "invalid_argument",
            "principle_ids is required: give a non-empty list of principle ids; see lgrc_list_principles",
        ),
        ("lgrc_get_principle", {"principle_id": 5}, "invalid_argument", "principle_id must be a string, not a number"),
        ("lgrc_get_principle", {}, "invalid_argument", "principle_id is required: give a principle id (see lgrc_list_principles)"),
        ("lgrc_evaluate_context", {}, "invalid_context", "context is required: give the situation to evaluate as a JSON object"),
        ("lgrc_evaluate_context", {"context": ["DE"]}, "invalid_context", "context must be a JSON object, not an array"),
        ("lgrc_list_principles", {"domain": 5}, "invalid_argument", "domain must be a string or null, not a number"),
        ("lgrc_evaluate", {}, "unknown_tool", "unknown tool 'lgrc_evaluate'; did you mean 'lgrc_evaluate_context' or 'lgrc_vocabulary'?"),
    ],
    ids=[
        "list as a string",
        "missing list",
        "id as a number",
        "missing id",
        "missing context",
        "context as a list",
        "domain as a number",
        "unknown tool",
    ],
)
def test_every_refusal_is_enveloped_with_a_precise_problem(tools, tool, arguments, code, problem):
    payload = refusal(tools, tool, arguments)
    assert payload["tool"] == tool and payload["package_version"] == __version__
    assert payload["graph_digest"] == tools.graph.digest and payload["disclaimer"] == DISCLAIMER
    assert (payload["error"], payload["problems"]) == (code, [problem])


def test_argument_and_context_problems_are_reported_together(tools):
    context = hr_context()
    context["triggers"].append("bias_testin")
    payload = refusal(tools, "lgrc_evaluate_context", {"context": context, "systemId": "hr-screening-ai"})
    assert payload["error"] == "invalid_argument"
    assert payload["problems"][0].startswith("unexpected argument 'systemId'; did you mean 'system_id'?")
    assert "context.triggers: unknown trigger 'bias_testin'; did you mean 'bias_testing'?" in payload["problems"]


def test_object_and_array_arguments_sent_as_json_text_are_decoded_and_said_so(tools):
    decoded, is_error = tools.answer("lgrc_evaluate_context", {"context": json.dumps(hr_context()), "system_id": "hr-screening-ai"})
    assert is_error is False
    assert decoded["evaluation"] == tools.evaluate_context(hr_context(), "hr-screening-ai")["evaluation"]
    assert decoded["notes"][0] == "context was sent as a string holding JSON text; it was decoded and used as the JSON object it contains."
    conflicts, is_error = tools.answer("lgrc_check_conflict", {"principle_ids": json.dumps(PAIR)})
    assert is_error is False and conflicts["principle_ids"] == PAIR
    assert conflicts["notes"][0].startswith("principle_ids was sent as a string holding JSON text")
    # Only JSON text of the declared type is decoded, and a repeated key is refused, not resolved.
    repeated_key = json.dumps(hr_context())[:-1] + ', "risk_appetite": "pragmatic"}'
    for text in (repeated_key, json.dumps(["DE"]), "DE, IL"):
        assert refusal(tools, "lgrc_evaluate_context", {"context": text})["problems"] == ["context must be a JSON object, not a string"]
    # String arguments are never decoded: the JSON text for null stays the string 'null'.
    assert refusal(tools, "lgrc_get_principle", {"principle_id": "null"})["error"] == "unknown_id"


def test_a_defect_is_enveloped_without_its_details(tools, caplog, monkeypatch):
    def broken() -> dict:
        raise RuntimeError("secret internal detail")

    monkeypatch.setitem(tools._methods, "lgrc_vocabulary", broken)
    with caplog.at_level(logging.ERROR, logger="open_lgrc.mcp_server"):
        payload, is_error = tools.answer("lgrc_vocabulary", {})
    assert is_error is True and payload["error"] == "internal_error"
    assert ENVELOPE <= set(payload)
    assert "secret internal detail" not in json.dumps(payload)
    assert "secret internal detail" in caplog.text


# lgrc://about ------------------------------------------------------------------------------------------


def test_about_reports_counts_reference_date_digest_and_disclaimer(tools, baseline):
    about = tools.about()
    assert about["package_version"] == __version__
    assert about["graph_digest"] == cli.load_graph(GRAPH).digest
    assert about["graph_schema_version"] == SCHEMA_VERSION
    assert about["reference_date"] == baseline["reference_date"]
    assert about["counts"]["sources"] == len(baseline["sources"])
    assert about["counts"]["principles"] == len(baseline["principles"])
    assert about["counts"]["conflicts"] == len(baseline["conflicts"])
    assert about["overlay"]["org_name"] == "Acme AI SaaS Ltd."
    assert about["tools"] == list(TOOL_NAMES)
    assert about["disclaimer"] == DISCLAIMER


# Start-up checks -----------------------------------------------------------------------------------------


def test_setup_refuses_a_graph_for_another_spec_version(tmp_path):
    graph = json.loads(GRAPH.read_text())
    graph["schema_version"] = "9.9"
    path = tmp_path / "graph.json"
    path.write_text(json.dumps(graph))
    with pytest.raises(ServerSetupError, match="schema_version '9.9'"):
        load_tools(path, schemas_dir=ROOT / "schemas")


def test_setup_refuses_duplicate_keys_in_the_graph(tmp_path):
    path = tmp_path / "graph.json"
    path.write_text('{"schema_version": "0.1", "schema_version": "0.1"}')
    with pytest.raises(ServerSetupError, match="duplicate JSON key 'schema_version'"):
        load_tools(path, schemas_dir=ROOT / "schemas")


def test_setup_refuses_an_unreadable_graph(tmp_path):
    with pytest.raises(ServerSetupError, match="cannot read the compiled graph"):
        load_tools(tmp_path / "missing.json")


def test_setup_refuses_an_overlay_that_fails_its_schema(tmp_path):
    overlay = read_yaml(OVERLAY)
    del overlay["org_name"]
    path = tmp_path / "overlay.yaml"
    write_yaml(path, overlay)
    with pytest.raises(ServerSetupError, match="'org_name' is a required property"):
        load_tools(GRAPH, overlay_path=path)


def test_setup_refuses_an_overlay_with_a_repeated_system_id(tmp_path):
    overlay = read_yaml(OVERLAY)
    overlay["systems"].append({**overlay["systems"][0], "name": "A second system with the same id"})
    path = tmp_path / "overlay.yaml"
    write_yaml(path, overlay)
    with pytest.raises(ServerSetupError, match="duplicate systems.system_id 'hr-screening-ai'"):
        load_tools(GRAPH, overlay_path=path)


def test_the_overlay_is_read_once_so_its_digest_covers_the_parsed_bytes(monkeypatch):
    reads: list[tuple[str, Path]] = []
    real_read_bytes, real_read_text = Path.read_bytes, Path.read_text

    def read_bytes(self):
        reads.append(("bytes", self))
        return real_read_bytes(self)

    def read_text(self, *args, **kwargs):
        reads.append(("text", self))
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    monkeypatch.setattr(Path, "read_text", read_text)
    loaded = load_tools(GRAPH, overlay_path=OVERLAY, today=lambda: REF_DATE)
    assert [kind for kind, path in reads if path == OVERLAY] == ["bytes"]
    monkeypatch.undo()
    assert loaded.overlay_digest == "sha256:" + hashlib.sha256(OVERLAY.read_bytes()).hexdigest()
    assert loaded.overlay == read_yaml(OVERLAY)


def test_schemas_are_found_next_to_the_graph_or_named_explicitly(tmp_path):
    (tmp_path / "dist").mkdir()
    shutil.copy(GRAPH, tmp_path / "dist" / "lgrc-graph.json")
    shutil.copytree(ROOT / "schemas", tmp_path / "schemas")
    assert find_schemas_dir(tmp_path / "dist" / "lgrc-graph.json") == tmp_path / "schemas"
    (tmp_path / "empty").mkdir()
    with pytest.raises(ServerSetupError, match="does not contain mcp-query.schema.json"):
        find_schemas_dir(GRAPH, tmp_path / "empty")


def test_schemas_beside_a_graph_outside_a_dist_directory_are_not_used(tmp_path):
    (tmp_path / "anydir").mkdir()
    shutil.copy(GRAPH, tmp_path / "anydir" / "lgrc-graph.json")
    shutil.copytree(ROOT / "schemas", tmp_path / "schemas")
    # Only the source checkout this module runs from is left to look in.
    assert find_schemas_dir(tmp_path / "anydir" / "lgrc-graph.json") == ROOT / "schemas"


def test_a_schema_that_is_not_the_published_one_is_refused(tmp_path):
    shutil.copytree(ROOT / "schemas", tmp_path / "schemas")
    path = tmp_path / "schemas" / "mcp-query.schema.json"
    doc = json.loads(path.read_text())
    doc["$id"] = "anything:0.1"
    path.write_text(json.dumps(doc))
    with pytest.raises(ServerSetupError, match=r"its \$id is 'anything:0.1', expected 'urn:open-lgrc:schema:mcp-query:0.1'"):
        load_tools(GRAPH, schemas_dir=tmp_path / "schemas")


# CLI and SDK adapter -------------------------------------------------------------------------------------


def test_cli_mcp_parses_its_options():
    args = cli.build_parser().parse_args(["mcp", "--graph", "g.json", "--overlay", "o.yaml", "--schemas", "s"])
    assert args.func is cmd_mcp
    assert (args.graph, args.overlay, args.schemas) == ("g.json", "o.yaml", "s")


def test_cli_mcp_reports_setup_errors_without_starting(tmp_path, capsys):
    assert cli.main(["mcp", "--graph", str(tmp_path / "missing.json")]) == 2
    assert "FAILED: cannot read the compiled graph" in capsys.readouterr().err


def test_core_package_imports_without_the_mcp_extra():
    code = "import sys; sys.modules['mcp'] = None; from open_lgrc import cli, mcp_server; cli.build_parser(); print('ok')"
    completed = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT, timeout=60)
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "ok"


def test_build_server_explains_how_to_install_the_extra(tools, monkeypatch):
    try:
        importlib.import_module("mcp.server.mcpserver")  # load it first, so the patch below hides an imported module
    except ImportError:
        pass
    monkeypatch.setitem(sys.modules, "mcp.server.mcpserver", None)
    with pytest.raises(ServerSetupError, match=r"pip install 'open-lgrc\[mcp\]'"):
        build_server(tools)


def test_server_registers_six_read_only_tools_and_the_about_resource(server, tools):
    async def scenario():
        return await server.list_tools(), await server.list_resources(), list(await server.read_resource("lgrc://about"))

    listed, resources, [about] = run_async(scenario)
    assert [tool.name for tool in listed] == list(TOOL_NAMES)
    for tool in listed:
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True
        assert tool.annotations.open_world_hint is False
        assert tool.output_schema["type"] == "object"
        assert tool.input_schema == tools.input_schemas[tool.name]
        assert tool.input_schema["additionalProperties"] is False
    evaluate_tool = next(tool for tool in listed if tool.name == "lgrc_evaluate_context")
    assert evaluate_tool.input_schema["properties"]["context"]["properties"] == tools.context_schema["properties"]
    assert evaluate_tool.input_schema["required"] == ["context"]
    assert [str(resource.uri) for resource in resources] == ["lgrc://about"]
    assert about.mime_type == "application/json"
    assert json.loads(about.content) == tools.about()


def test_server_returns_answers_as_structured_content(server):
    async def scenario():
        return await server.call_tool("lgrc_list_principles", {"domain": "privacy"})

    result = run_async(scenario)
    assert result.is_error is False
    assert result.structured_content["count"] == 2
    assert json.loads(result.content[0].text) == result.structured_content


def test_server_reports_refusals_as_is_error_results_with_every_problem(server):
    async def scenario():
        return await server.call_tool(
            "lgrc_evaluate_context", {"context": {"jurisdictions": ["DE"], "actor_roles": ["controler"], "triggers": ["x"]}}
        )

    result = run_async(scenario)
    assert result.is_error is True
    payload = json.loads(result.content[0].text)
    assert payload == result.structured_content
    assert payload["error"] == "invalid_context"
    assert payload["graph_digest"].startswith("sha256:") and payload["disclaimer"] == DISCLAIMER
    assert any("did you mean 'controller'" in problem for problem in payload["problems"])
    assert any("context.triggers[0]: 'x' does not match" in problem for problem in payload["problems"])


def test_server_hands_the_raw_arguments_to_the_tools(server):
    async def scenario():
        context = hr_context()
        return [
            await server.call_tool("lgrc_evaluate_context", {"context": context, "systemId": "hr-screening-ai"}),
            await server.call_tool("lgrc_evaluate_context", {"context": context, "system_id": "null"}),
            await server.call_tool("lgrc_check_conflict", {"principle_ids": "priv.data-minimization"}),
            await server.call_tool("lgrc_get_principle", {}),
            await server.call_tool("lgrc_nope", {}),
        ]

    results = run_async(scenario)
    for result in results:
        assert result.is_error is True
        assert json.loads(result.content[0].text) == result.structured_content
        assert ENVELOPE <= set(result.structured_content)
    assert "did you mean 'system_id'?" in results[0].structured_content["problems"][0]
    assert "unknown system 'null'" in results[1].structured_content["problems"][0]
    assert [result.structured_content["error"] for result in results[2:]] == ["invalid_argument", "invalid_argument", "unknown_tool"]


def test_end_to_end_over_stdio_with_the_sdk_client(tmp_path):
    pytest.importorskip("mcp.client.stdio")
    import anyio
    from mcp import Client, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "open_lgrc", "mcp", "--graph", "dist/lgrc-graph.json", "--overlay", "examples/overlays/org-overlay.example.yaml"],
        cwd=ROOT,
    )
    log_path = tmp_path / "server-stderr.log"
    arguments = {"context": hr_context(), "system_id": "hr-screening-ai"}

    async def scenario():
        with anyio.fail_after(60), log_path.open("w") as errlog:
            async with Client(stdio_client(params, errlog=errlog)) as client:
                listed = await client.list_tools()
                result = await client.call_tool("lgrc_evaluate_context", arguments)
                refusals = [
                    await client.call_tool("lgrc_evaluate_context", {"context": hr_context(), "systemId": "hr-screening-ai"}),
                    await client.call_tool("lgrc_evaluate_context", {"context": hr_context(), "system_id": "null"}),
                    await client.call_tool("lgrc_get_principle", {}),
                ]
                about = await client.read_resource("lgrc://about")
        return listed, result, refusals, about

    listed, result, refusals, about = anyio.run(scenario)
    server_log = log_path.read_text()
    assert [tool.name for tool in listed.tools] == list(TOOL_NAMES), server_log
    assert all(tool.input_schema["additionalProperties"] is False for tool in listed.tools)
    assert result.is_error is False, (result.content, server_log)
    payload = result.structured_content
    assert payload["evaluation"]["escalation_required"] is True
    assert payload["evaluation"]["matched_conflicts"][0]["selected_paths"] == ["conservative-synthetic-only-hold"]
    assert payload["graph_digest"] == cli.load_graph(GRAPH).digest
    assert payload["package_version"] == __version__
    for refused in refusals:
        assert refused.is_error is True, refused.content
        assert refused.structured_content["graph_digest"] == payload["graph_digest"]
        assert refused.structured_content["package_version"] == __version__
    assert [refused.structured_content["error"] for refused in refusals] == ["invalid_argument", "invalid_context", "invalid_argument"]
    assert json.loads(about.contents[0].text)["graph_digest"] == payload["graph_digest"]
    assert f"open-lgrc MCP server {__version__}: graph sha256:" in server_log
    assert f"schemas {ROOT / 'schemas'}" in server_log


def raw_stdio_session(lines: list[str], log_path: Path, timeout: float = 60) -> dict[int, dict]:
    """Send JSON-RPC lines to ``lgrc mcp`` one at a time and collect the answer to each request, by id."""
    with log_path.open("w") as errlog:
        process = subprocess.Popen(
            [sys.executable, "-m", "open_lgrc", "mcp", "--graph", str(GRAPH)],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=errlog,
            text=True,
        )
        answers: dict[int, dict] = {}

        def talk() -> None:
            for line in lines:
                process.stdin.write(line + "\n")
                process.stdin.flush()
                request_id = json.loads(line).get("id")
                while request_id is not None:
                    reply = process.stdout.readline()
                    if not reply:
                        return
                    message = json.loads(reply)
                    if message.get("id") == request_id:
                        answers[request_id] = message
                        break

        worker = threading.Thread(target=talk, daemon=True)
        worker.start()
        worker.join(timeout)
        finished = not worker.is_alive()
        process.kill()
        process.wait(timeout=10)
    assert finished, f"the server did not answer within {timeout} s: {log_path.read_text()}"
    return answers


def test_non_finite_json_numbers_sent_over_stdio_are_refused(tmp_path):
    pytest.importorskip("mcp.server.mcpserver")
    initialize = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}}
    lines = [
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": initialize}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
    ]
    literals = {2: ("NaN", "nan"), 3: ("Infinity", "inf"), 4: ("-Infinity", "-inf")}
    for request_id, (literal, _) in literals.items():
        context = {**hr_context(), "metrics": {"authorized_users_count": "__VALUE__"}}
        call = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {"name": "lgrc_evaluate_context", "arguments": {"context": context}},
        }
        lines.append(json.dumps(call).replace('"__VALUE__"', literal))
    answers = raw_stdio_session(lines, tmp_path / "server-stderr.log")
    for request_id, (_, shown) in literals.items():
        result = answers[request_id]["result"]
        assert result["isError"] is True, result
        payload = result["structuredContent"]
        assert payload["error"] == "invalid_context"
        assert payload["problems"][0].startswith(f"context.metrics.authorized_users_count: {shown} is not a finite number")
