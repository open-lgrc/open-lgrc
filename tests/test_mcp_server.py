from __future__ import annotations

import datetime as dt
import hashlib
import importlib
import io
import json
import logging
import math
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from conftest import REF_DATE, ROOT, read_yaml, write_yaml
from open_lgrc import __version__, cli
from open_lgrc.constants import AI_RISK_TIERS, APPETITES, DOMAINS, SCHEMA_VERSION, Layout
from open_lgrc.engine import DEFAULT_APPETITE, NEXUS_KINDS, evaluate, review_status
from open_lgrc.engine import context_problems as engine_context_problems
from open_lgrc.jurisdictions import jurisdiction_matches
from open_lgrc.mcp_server import (
    ATTRIBUTION,
    CONTENT_LICENSE,
    DISCLAIMER,
    LICENSES,
    REPEATED_KEY_LIMIT,
    TOOL_ARGUMENTS,
    TOOL_NAMES,
    LgrcTools,
    ScreenedStdin,
    ServerSetupError,
    ToolInputError,
    build_server,
    cited_text,
    cmd_mcp,
    find_schemas_dir,
    load_tools,
    screen_jsonrpc_line,
    suggest,
)

GRAPH = ROOT / Layout.DIST_GRAPH
OVERLAY = ROOT / "examples/overlays/org-overlay.example.yaml"
EVAL = ROOT / "evals/eval.saas-llm-eu-il.yaml"
PAIR = ["priv.data-minimization", "ai.special-category-bias-detection"]
ENVELOPE = {"tool", "package_version", "graph_digest", "graph_schema_version", "reference_date", "disclaimer", "content_license", "attribution"}
# Python refuses to convert integer text longer than this (0: no limit, as before Python 3.10.7); so does the MCP SDK.
INT_DIGIT_LIMIT = sys.get_int_max_str_digits() if hasattr(sys, "get_int_max_str_digits") else 0
# The evaluation date on which ai.special-category-bias-detection is upcoming: its AI Act anchors (Article 4a) apply from 2026-07-27.
BEFORE_ART_4A = "2026-06-01"


def schema(name: str) -> dict:
    return json.loads((ROOT / "schemas" / f"{name}.schema.json").read_text())


def response_errors(evaluation: dict) -> list[str]:
    """Problems of an evaluation against the response part of schemas/mcp-query.schema.json."""
    contract = schema("mcp-query")
    validator = Draft202012Validator({"$schema": contract["$schema"], **contract["properties"]["response"]}, format_checker=FormatChecker())
    return [f"{list(error.absolute_path)}: {error.message}" for error in validator.iter_errors(evaluation)]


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
    # federal_prefixes no longer decide matching, so the vocabulary does not offer them.
    assert set(vocabulary["jurisdictions"]) == {"code_format", "aliases", "covered", "wildcard", "blocs", "matching", "coverage"}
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
    assert "subdivision of a covered country is covered too" in jurisdictions["coverage"]
    assert "DE-BY matches EU and EEA" in jurisdictions["matching"]

    def notices(code: str) -> list[str]:
        context = {
            "as_of_date": REF_DATE.isoformat(),
            "jurisdictions": [code],
            "actor_roles": ["controller"],
            "triggers": ["personal_data_collection"],
        }
        return bare_tools.evaluate_context(context)["evaluation"]["jurisdiction_notices"]

    # The list says what the engine says: no notice for a covered code or a subdivision of one, a notice for any other.
    for code in [*covered, "US-CA", "GB-SCT", "DE-BY", "NO-03"]:
        assert not any(notice.startswith("No principle in this graph is scoped to") for notice in notices(code)), code
        assert bare_tools.is_covered(code), code
    for code in ("JP", "CA", "CA-ON", "JP-13"):
        expected = f"No principle in this graph is scoped to {code}; an empty result for {code} does not mean there are no obligations there"
        assert expected in notices(code), code
        assert not bare_tools.is_covered(code), code
    assert "context.jurisdictions: 'UK-SCT' was read as 'GB-SCT' (ISO 3166-2)" in notices("UK-SCT")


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
        assert (
            result["disclaimer"] == "Informational only, not legal advice. Provided as is, without warranty. Verify against the cited official texts."
        )
        assert result["content_license"] == "CC-BY-4.0"
        assert result["attribution"] == "Open LGRC contributors, https://github.com/open-lgrc/open-lgrc"


def test_refusals_carry_the_same_envelope(tools):
    with pytest.raises(ToolInputError) as info:
        tools.get_principle("priv.nope")
    payload = tools.error_payload("lgrc_get_principle", info.value)
    assert payload["error"] == "unknown_id"
    assert payload["problems"] == info.value.problems
    assert payload["package_version"] == __version__
    assert payload["graph_digest"] == tools.graph.digest and payload["disclaimer"] == DISCLAIMER
    assert (payload["content_license"], payload["attribution"]) == (CONTENT_LICENSE, ATTRIBUTION)


def test_the_license_fields_state_the_maintainers_licensing(tools):
    # Principles, conflicts, evals and the compiled graph: CC BY 4.0; sources, taxonomies, examples: CC0; code: Apache-2.0.
    assert CONTENT_LICENSE == "CC-BY-4.0"
    assert ATTRIBUTION == "Open LGRC contributors, https://github.com/open-lgrc/open-lgrc"
    assert LICENSES == {"code_and_schemas": "Apache-2.0", "principles_conflicts_evals": "CC-BY-4.0", "sources_taxonomy_examples": "CC0-1.0"}
    reuse = (ROOT / "REUSE.toml").read_text(encoding="utf-8")
    for line in ('SPDX-License-Identifier = "Apache-2.0"', 'SPDX-License-Identifier = "CC-BY-4.0"', 'SPDX-License-Identifier = "CC0-1.0"'):
        assert line in reuse
    assert '"library/principles/**", "library/conflicts/**", "evals/**", "dist/**"' in reuse  # the graph the answers come from
    about = tools.about()
    assert about["licenses"] == LICENSES and about["attribution"] == ATTRIBUTION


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
    assert not response_errors(result["evaluation"])


def _without_nexus(context: dict) -> dict:
    return {key: value for key, value in context.items() if key != "jurisdiction_nexus"}


# (context, system_id, with the overlay): golden evals, upcoming principles and conflicts, undetermined ones, aliases.
EVALUATION_CASES = {
    **{
        path.stem: (read_yaml(path)["system_context"], read_yaml(path).get("system_id"), "overlay_ref" in read_yaml(path))
        for path in sorted((ROOT / "evals").glob("*.yaml"))
    },
    "upcoming principle and conflict": ({**hr_context(), "as_of_date": BEFORE_ART_4A}, "hr-screening-ai", True),
    "several upcoming principles": ({**hr_context(), "as_of_date": "2024-06-01"}, "hr-screening-ai", True),
    "upcoming and undetermined": (_without_nexus({**hr_context(), "as_of_date": BEFORE_ART_4A}), None, False),
    "no as_of_date": ({key: value for key, value in hr_context().items() if key != "as_of_date"}, "hr-screening-ai", True),
    "aliases and a subdivision": ({**_without_nexus(hr_context()), "jurisdictions": ["UK", "EL", "DE-BY", "JP"]}, None, False),
}


@pytest.mark.parametrize(("context", "system_id", "with_overlay"), EVALUATION_CASES.values(), ids=EVALUATION_CASES)
def test_the_evaluation_is_the_engine_output_unchanged_and_valid_against_the_response_schema(tools, bare_tools, context, system_id, with_overlay):
    server = tools if with_overlay else bare_tools
    evaluation = server.evaluate_context(context, system_id)["evaluation"]
    overlay = read_yaml(OVERLAY) if with_overlay else None
    expected = evaluate(cli.load_graph(GRAPH), context, overlay=overlay, system_id=system_id, default_as_of=REF_DATE)
    # Equal as values and as JSON text: the same fields, in the same order, with nothing added, dropped or renamed.
    assert json.dumps(evaluation) == json.dumps(expected)
    assert {"upcoming_principles", "upcoming_conflicts"} <= set(evaluation)
    assert not response_errors(evaluation)


def test_upcoming_principles_and_conflicts_reach_the_agent_unchanged(tools, bare_tools):
    evaluation = tools.evaluate_context({**hr_context(), "as_of_date": BEFORE_ART_4A}, "hr-screening-ai")["evaluation"]
    assert evaluation["upcoming_principles"] == [
        {"principle_id": "ai.high-risk-bias-examination", "applies_from": "2027-12-02", "needs_more_information": False},
        {"principle_id": "ai.special-category-bias-detection", "applies_from": "2026-07-27", "needs_more_information": False},
    ]
    assert evaluation["upcoming_conflicts"] == [{"conflict_id": "conflict.priv-vs-ai-bias", "applies_from": "2026-07-27"}]
    assert "ai.special-category-bias-detection" not in evaluation["matched_principles"]
    assert evaluation["needs_more_information"] is False
    assert "ai.special-category-bias-detection" in evaluation["principle_review"]  # its review status comes with it
    # Without nexus data the upcoming principle carries its own needs_more_information; the top-level flag follows only
    # the principles undetermined on the evaluation date, and here there are none.
    context = {
        "as_of_date": BEFORE_ART_4A,
        "jurisdictions": ["DE"],
        "actor_roles": ["controller", "ai_provider"],
        "triggers": ["high_risk_ai_deployment", "bias_testing", "special_category_data"],
        "ai_risk_tier": "high",
    }
    undetermined = bare_tools.evaluate_context(context)["evaluation"]
    assert undetermined["upcoming_principles"] == [
        {"principle_id": "ai.high-risk-bias-examination", "applies_from": "2027-12-02", "needs_more_information": True},
        {"principle_id": "ai.special-category-bias-detection", "applies_from": "2026-07-27", "needs_more_information": True},
    ]
    assert (undetermined["unknown_nexus_principles"], undetermined["unknown_threshold_principles"]) == ([], [])
    assert undetermined["needs_more_information"] is False


@pytest.mark.parametrize("as_of_date", [REF_DATE.isoformat(), BEFORE_ART_4A], ids=["reference date", "upcoming"])
def test_evaluate_context_matches_the_cli_byte_for_byte(tools, capsys, tmp_path, as_of_date):
    context = {**hr_context(), "as_of_date": as_of_date}
    context_path = tmp_path / "context.json"
    context_path.write_text(json.dumps(context), encoding="utf-8")
    command = ["evaluate", "--graph", str(GRAPH), "--context", str(context_path), "--overlay", str(OVERLAY), "--system-id", "hr-screening-ai"]
    assert cli.main(command) == 0
    printed = capsys.readouterr().out
    evaluation = tools.evaluate_context(context, "hr-screening-ai")["evaluation"]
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
        {"principle_id": "ai.special-category-bias-detection", "missing_nexus": missing},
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
        {"principle_id": "priv.il-high-security-level", "missing_metrics": ["authorized_users_count", "records_count"]}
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
            "as_of_date": REF_DATE.isoformat(),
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
    expected_prefix = f"The evaluation date 2030-01-01 is {days} days after the graph's reference date {REF_DATE.isoformat()}."
    assert len(gap) == 1 and gap[0].startswith(expected_prefix)
    assert (
        "principle ai.special-category-bias-detection: review was due on 2027-03-18; re-verify before relying on it"
        in result["evaluation"]["review_warnings"]
    )
    assert not any("reference date" in note for note in tools.evaluate_context(hr_context(), "hr-screening-ai")["notes"])


def test_review_status_comes_with_every_principle(tools):
    evaluation = tools.evaluate_context(hr_context(), "hr-screening-ai")["evaluation"]
    upcoming = {item["principle_id"] for item in evaluation["upcoming_principles"]}
    assert upcoming == {"ai.high-risk-bias-examination"}
    assert set(evaluation["principle_review"]) == set(evaluation["matched_principles"]) | upcoming
    assert all(review["verified"] is False for review in evaluation["principle_review"].values())
    for row in tools.list_principles()["principles"]:
        review = {key: row[key] for key in ("maturity", "review_method", "ai_assisted", "verified")}
        assert review == review_status(tools.graph.principles[row["id"]]), row["id"]
    assert tools.get_principle("ai.special-category-bias-detection")["verification"] == review_status(
        tools.graph.principles["ai.special-category-bias-detection"]
    )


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
    assert [anchor["anchor_id"] for anchor in gdpr["anchors"]] == ["art-5-1-b", "art-5-1-c", "art-5-1-e"]
    assert gdpr["verification_method"] == "ai_assisted_draft"
    assert citations["nist.privacy.1.1"]["cited_text"]["status"] == "not_declared"
    assert result["conflicts"] == ["conflict.priv-vs-ai-bias"]
    assert any("Treat this principle as unverified" in note for note in result["notes"])


def test_cited_text_distinguishes_authoritative_texts_from_translations(tools):
    israel = tools.get_principle("priv.il-purpose-limitation")["citations"][0]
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
    assert result["cited_by_principles"] == ["priv.il-dpo-appointment", "priv.il-purpose-limitation"]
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
    result = tools.check_conflict(["ai.special-category-bias-detection", "priv.data-minimization", "ai.special-category-bias-detection"])
    assert result["principle_ids"] == ["ai.special-category-bias-detection", "priv.data-minimization"]
    [conflict] = result["conflicts"]
    assert conflict["conflict_id"] == "conflict.priv-vs-ai-bias"
    assert conflict["tension"].startswith("GDPR Art. 5(1)(c)")
    assert len(conflict["precedence_logic"]) == 4
    paths = {path["path_id"]: path for path in conflict["resolution_paths"]}
    assert set(paths) == {"conservative-synthetic-only-hold", "eu-high-risk-provider-art4a-1", "eu-other-systems-art4a-2"}
    hold = paths["conservative-synthetic-only-hold"]
    assert hold["risk_appetite_match"] == ["conservative"]
    assert [s["safeguard_id"] for s in hold["required_safeguards"]] == ["conflict.bias.counsel-hold-gate", "conflict.bias.synthetic-baseline"]
    assert {c["source_id"]: c["relation"] for c in conflict["citations"]} == {
        "eu.gdpr.2016": "mandates",
        "eu.ai-act.2024": "carveout",
        "eu.ai-act-amendment.2026": "interprets",
    }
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
        tools.check_conflict(["priv.data-minimization", "ai.special-category-bias-detecton"])
    assert info.value.code == "unknown_id"
    assert "did you mean 'ai.special-category-bias-detection'" in info.value.problems[0]


def test_list_principles_filters_like_the_engine(tools, baseline):
    listed = tools.list_principles()
    assert [row["id"] for row in listed["principles"]] == sorted(baseline["principles"])
    assert listed["count"] == len(baseline["principles"])
    row = next(row for row in listed["principles"] if row["id"] == "priv.data-minimization")
    assert row == {
        "id": "priv.data-minimization",
        "title": "Keep personal data adequate, relevant and limited to what is necessary for its purposes",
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

    expected_privacy = sorted(pid for pid, p in baseline["principles"].items() if p["domain"] == "privacy")
    assert ids(domain="privacy") == expected_privacy
    assert {"priv.data-minimization", "priv.il-dpo-appointment", "priv.cn-large-scale-network-data", "priv.kr-pipa-potential-breach-notice"} <= set(
        expected_privacy
    )
    # EU- and EEA-scoped principles cover DE; Norway gets only the EEA ones, because the AI Act is EU law only.
    assert ids(jurisdiction="DE") == [
        "ai.eu-synthetic-content-marking",
        "ai.eu-transparency-disclosure",
        "ai.high-risk-bias-examination",
        "ai.special-category-bias-detection",
        "priv.data-minimization",
    ]
    assert ids(jurisdiction="NO") == ["priv.data-minimization"]
    assert ids(jurisdiction="US-CA") == ["ets.sanctions-50pct-screening"]  # US-scoped principles cover US-CA
    assert ids(jurisdiction="DE-BY") == ids(jurisdiction="DE")  # every subdivision rolls up to its country and its blocs
    assert ids(jurisdiction="GB-SCT") == ["priv.data-minimization"]
    assert ids(domain="privacy", jurisdiction="IL") == ["priv.il-dpo-appointment", "priv.il-high-security-level", "priv.il-purpose-limitation"]
    assert ids(domain="commercial", jurisdiction="VN") == ["comm.vn-ai-deployer-reimbursement"]
    assert ids(jurisdiction="GLOBAL") == []
    for code in ("DE", "DE-BY", "US-CA", "GB-SCT", "EU"):  # the filter is the engine's own test
        expected = [
            pid
            for pid, p in sorted(tools.graph.principles.items())
            if jurisdiction_matches(p["applicability"]["jurisdictions"], [code], tools.graph.hierarchy)
        ]
        assert ids(jurisdiction=code) == expected, code


def test_list_principles_reads_aliases_and_flags_uncovered_codes(tools):
    def listing(code: str) -> tuple[list[str], list[str]]:
        result = tools.list_principles(jurisdiction=code)
        return [row["id"] for row in result["principles"]], result["jurisdiction_notices"]

    assert listing("GB") == (["priv.data-minimization"], [])
    assert listing("UK") == (["priv.data-minimization"], ["jurisdiction: 'UK' was read as 'GB' (ISO 3166-1)"])
    assert listing("EL") == (
        [
            "ai.eu-synthetic-content-marking",
            "ai.eu-transparency-disclosure",
            "ai.high-risk-bias-examination",
            "ai.special-category-bias-detection",
            "priv.data-minimization",
        ],
        ["jurisdiction: 'EL' was read as 'GR' (ISO 3166-1)"],
    )
    assert listing("JP") == ([], ["No principle in this graph is scoped to JP; an empty result for JP does not mean there are no obligations there"])
    assert listing("GLOBAL") == ([], [])
    assert tools.list_principles(jurisdiction="UK")["filters"] == {"domain": None, "jurisdiction": "UK"}
    # An alias as the country of a subdivision is read the way the engine reads it, with the engine's notice.
    assert listing("UK-SCT") == (["priv.data-minimization"], ["jurisdiction: 'UK-SCT' was read as 'GB-SCT' (ISO 3166-2)"])
    engine_notices = tools.evaluate_context({**_without_nexus(hr_context()), "jurisdictions": ["UK-SCT"]})["evaluation"]["jurisdiction_notices"]
    assert "context.jurisdictions: 'UK-SCT' was read as 'GB-SCT' (ISO 3166-2)" in engine_notices
    assert listing("JP-13") == (
        [],
        ["No principle in this graph is scoped to JP-13; an empty result for JP-13 does not mean there are no obligations there"],
    )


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
    # Only JSON text of the declared type is decoded.
    for text in (json.dumps(["DE"]), "DE, IL", '{"jurisdictions": ["DE"], "jurisdictions": ["IL"]'):
        assert refusal(tools, "lgrc_evaluate_context", {"context": text})["problems"] == ["context must be a JSON object, not a string"]
    # String arguments are never decoded: the JSON text for null stays the string 'null'.
    assert refusal(tools, "lgrc_get_principle", {"principle_id": "null"})["error"] == "unknown_id"


def test_json_text_that_repeats_a_key_is_refused_with_the_key_and_where_it_repeats(tools):
    # Decoding would keep the last value of a repeated key, so risk_appetite would silently become pragmatic.
    repeated = json.dumps(hr_context())[:-1] + ', "risk_appetite": "pragmatic"}'
    payload = refusal(tools, "lgrc_evaluate_context", {"context": repeated, "system_id": "hr-screening-ai"})
    assert (payload["error"], payload["problems"]) == (
        "invalid_context",
        ["context: the JSON text repeats the key 'risk_appetite'; send each key once"],
    )
    # Nested objects and arrays give the path, and every other problem of the call is reported too.
    nested = (
        '{"jurisdictions": ["DE"], "actor_roles": ["controller"], "triggers": ["bias_testing"], '
        '"domain_overrides": {"privacy": "balanced", "privacy": "conservative"}, "data_flows": [{"from": "IL", "to": "DE", "to": "US"}]}'
    )
    payload = refusal(tools, "lgrc_evaluate_context", {"context": nested, "system_id": "hr-screening", "systemId": "x"})
    assert payload["error"] == "invalid_argument"
    assert payload["problems"] == [
        "unexpected argument 'systemId'; did you mean 'system_id'? (lgrc_evaluate_context takes context, system_id)",
        "context: the JSON text repeats the key 'privacy' in context.domain_overrides; send each key once",
        "context: the JSON text repeats the key 'to' in context.data_flows[0]; send each key once",
        "system_id: unknown system 'hr-screening' in overlay 'Acme AI SaaS Ltd.'; did you mean 'hr-screening-ai'?",
    ]
    payload = refusal(tools, "lgrc_check_conflict", {"principle_ids": '["priv.data-minimization", {"id": "a", "id": "b"}]'})
    assert (payload["error"], payload["problems"]) == (
        "invalid_argument",
        ["principle_ids: the JSON text repeats the key 'id' in principle_ids[1]; send each key once"],
    )
    # An escaped key is the same key: "a" is "a".
    payload = refusal(tools, "lgrc_evaluate_context", {"context": '{"jurisdictions": ["DE"], "\\u006aurisdictions": ["IL"]}'})
    assert payload["problems"] == ["context: the JSON text repeats the key 'jurisdictions'; send each key once"]
    # A key that is not a plain name is quoted in the path, and the list of repeated keys is capped.
    many = "{" + ", ".join(f'"k{i}": {{"a b": 1, "a b": 2}}' for i in range(REPEATED_KEY_LIMIT + 2)) + "}"
    problems = refusal(tools, "lgrc_evaluate_context", {"context": many})["problems"]
    assert problems[0] == "context: the JSON text repeats the key 'a b' in context.k0; send each key once"
    assert problems[REPEATED_KEY_LIMIT:] == ["and 2 more repeated keys; send each key once"]
    weird = '{"x y": {"z": 1, "z": 2}}'
    assert refusal(tools, "lgrc_evaluate_context", {"context": weird})["problems"] == [
        "context: the JSON text repeats the key 'z' in context['x y']; send each key once"
    ]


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


def test_server_returns_answers_as_structured_content(server, baseline):
    async def scenario():
        return await server.call_tool("lgrc_list_principles", {"domain": "privacy"})

    result = run_async(scenario)
    assert result.is_error is False
    expected_count = sum(1 for p in baseline["principles"].values() if p["domain"] == "privacy")
    assert result.structured_content["count"] == expected_count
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
    upcoming_context = {**hr_context(), "as_of_date": BEFORE_ART_4A}

    async def scenario():
        with anyio.fail_after(60), log_path.open("w") as errlog:
            async with Client(stdio_client(params, errlog=errlog)) as client:
                listed = await client.list_tools()
                results = [
                    await client.call_tool("lgrc_evaluate_context", arguments),
                    await client.call_tool("lgrc_evaluate_context", {"context": upcoming_context, "system_id": "hr-screening-ai"}),
                ]
                refusals = [
                    await client.call_tool("lgrc_evaluate_context", {"context": hr_context(), "systemId": "hr-screening-ai"}),
                    await client.call_tool("lgrc_evaluate_context", {"context": hr_context(), "system_id": "null"}),
                    await client.call_tool("lgrc_get_principle", {}),
                ]
                about = await client.read_resource("lgrc://about")
        return listed, results, refusals, about

    listed, results, refusals, about = anyio.run(scenario)
    server_log = log_path.read_text()
    assert [tool.name for tool in listed.tools] == list(TOOL_NAMES), server_log
    assert all(tool.input_schema["additionalProperties"] is False for tool in listed.tools)
    graph, overlay = cli.load_graph(GRAPH), read_yaml(OVERLAY)
    for result, context in zip(results, (hr_context(), upcoming_context), strict=True):
        assert result.is_error is False, (result.content, server_log)
        evaluation = result.structured_content["evaluation"]
        # What the agent receives over the wire is the engine's output, field for field and in the same order.
        expected = evaluate(graph, context, overlay=overlay, system_id="hr-screening-ai", default_as_of=REF_DATE)
        assert json.dumps(evaluation) == json.dumps(json.loads(json.dumps(expected)))
        assert not response_errors(evaluation)
        assert json.loads(result.content[0].text) == result.structured_content
    payload = results[0].structured_content
    assert payload["evaluation"]["escalation_required"] is True
    assert payload["evaluation"]["matched_conflicts"][0]["selected_paths"] == ["conservative-synthetic-only-hold"]
    assert results[1].structured_content["evaluation"]["upcoming_conflicts"] == [
        {"conflict_id": "conflict.priv-vs-ai-bias", "applies_from": "2026-07-27"}
    ]
    assert payload["graph_digest"] == cli.load_graph(GRAPH).digest
    assert payload["package_version"] == __version__
    assert (payload["content_license"], payload["attribution"]) == (CONTENT_LICENSE, ATTRIBUTION)
    for refused in refusals:
        assert refused.is_error is True, refused.content
        assert ENVELOPE <= set(refused.structured_content)
        assert refused.structured_content["graph_digest"] == payload["graph_digest"]
        assert refused.structured_content["package_version"] == __version__
    assert [refused.structured_content["error"] for refused in refusals] == ["invalid_argument", "invalid_context", "invalid_argument"]
    about_document = json.loads(about.contents[0].text)
    assert about_document["graph_digest"] == payload["graph_digest"]
    assert (about_document["licenses"], about_document["attribution"]) == (LICENSES, ATTRIBUTION)
    assert f"open-lgrc MCP server {__version__}: graph sha256:" in server_log
    assert f"schemas {ROOT / 'schemas'}" in server_log


INITIALIZE = json.dumps(
    {
        "jsonrpc": "2.0",
        "id": "init",
        "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}},
    }
)
INITIALIZED = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})


def tools_call(request_id, name: str, arguments_json: str) -> str:
    """A tools/call request written by hand, so that its JSON can say what json.dumps never writes."""
    return (
        f'{{"jsonrpc": "2.0", "id": {json.dumps(request_id)}, "method": "tools/call", "params": {{"name": "{name}", "arguments": {arguments_json}}}}}'
    )


def raw_stdio_session(exchanges: list[tuple[str, object]], log_path: Path, overlay: Path | None = None, timeout: float = 60) -> list[dict]:
    """Send lines to ``lgrc mcp`` one at a time and return every message the server wrote, in order.

    Each exchange is (line, id): after sending the line, wait for the answer with that id, or for nothing
    when the id is None. The session then ends at the end of stdin, and the server must exit with code 0.
    """
    command = [sys.executable, "-m", "open_lgrc", "mcp", "--graph", str(GRAPH)]
    if overlay is not None:
        command += ["--overlay", str(overlay)]
    received: list[dict] = []
    arrived = threading.Condition()
    with log_path.open("w") as errlog:
        process = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errlog, text=True, encoding="utf-8")

        def read() -> None:
            for raw in process.stdout:
                with arrived:
                    received.append(json.loads(raw))
                    arrived.notify_all()

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        deadline = time.monotonic() + timeout
        try:
            for line, reply_id in exchanges:
                process.stdin.write(line + "\n")
                process.stdin.flush()
                if reply_id is None:
                    continue
                with arrived:
                    answered = arrived.wait_for(
                        lambda wanted=reply_id: any(message.get("id") == wanted and "method" not in message for message in received),
                        timeout=max(0.0, deadline - time.monotonic()),
                    )
                assert answered, f"no answer to {reply_id!r} within {timeout} s: {log_path.read_text()}"
            process.stdin.close()
            assert process.wait(timeout=max(1.0, deadline - time.monotonic())) == 0, log_path.read_text()
            reader.join(timeout=10)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)
    return received


def answer_to(received: list[dict], request_id) -> dict:
    [message] = [message for message in received if message.get("id") == request_id and "method" not in message]
    return message


def test_protocol_level_failures_over_stdio_are_json_rpc_errors_and_numbers_are_read_as_the_sdk_reads_them(tmp_path):
    pytest.importorskip("mcp.server.mcpserver")
    context_with = {**hr_context(), "metrics": {"authorized_users_count": "__VALUE__"}}
    literals = {2: "NaN", 3: "Infinity", 4: "-Infinity", 5: "1e400", 6: "-1e400", 7: "1" + "0" * 400, 8: "1e-400"}
    exchanges = [(INITIALIZE, "init"), (INITIALIZED, None)]
    for request_id, literal in literals.items():
        arguments = json.dumps({"context": context_with}).replace('"__VALUE__"', literal)
        exchanges.append((tools_call(request_id, "lgrc_evaluate_context", arguments), request_id))
    exchanges += [
        (tools_call(9, "lgrc_vocabulary", '"{}"'), 9),  # arguments that are not an object
        (tools_call(10, "lgrc_vocabulary", "[]"), 10),
        ('{"jsonrpc": "2.0", "id": 12, "method": "tools/call", "params": {"name": 5, "arguments": {}}}', 12),  # a name that is not a string
        ('{"jsonrpc": "2.0", "id": 13, "method": "tools/call"}', 13),  # no params
        ('{"jsonrpc": "2.0", "id": 14, "method": "lgrc/evaluate"}', 14),  # an unknown method
        # No answer: a line that is not JSON and a request whose id is neither a string nor an integer.
        ("this line is not JSON", None),
        ('{"jsonrpc": "2.0", "id": 15.5, "method": "tools/call", "params": {"name": "lgrc_vocabulary", "arguments": {}}}', None),
    ]
    if INT_DIGIT_LIMIT:  # nor an integer with more digits than Python converts, which the SDK cannot read
        too_long = "1" * (INT_DIGIT_LIMIT + 1)
        exchanges.append((tools_call(16, "lgrc_evaluate_context", json.dumps({"context": context_with}).replace('"__VALUE__"', too_long)), None))
    exchanges.append((tools_call(11, "lgrc_vocabulary", "{}"), 11))
    received = raw_stdio_session(exchanges, tmp_path / "server-stderr.log")
    shown = {2: "nan", 3: "inf", 4: "-inf", 5: "inf", 6: "-inf"}  # a number beyond the float range arrives as infinity
    for request_id, value in shown.items():
        payload = answer_to(received, request_id)["result"]["structuredContent"]
        assert payload["error"] == "invalid_context", payload
        assert payload["problems"][0].startswith(f"context.metrics.authorized_users_count: {value} is not a finite number")
    payload = answer_to(received, 7)["result"]["structuredContent"]
    assert payload["problems"] == ["context.metrics.authorized_users_count: the value (1329 bits) is too large to evaluate; give a finite number"]
    # A number too small for a float arrives as 0, and the server cannot tell it from 0: it evaluates it.
    underflow = answer_to(received, 8)["result"]
    assert underflow["isError"] is False
    zero = {**hr_context(), "metrics": {"authorized_users_count": 0.0}}
    assert underflow["structuredContent"]["evaluation"] == json.loads(json.dumps(evaluate(cli.load_graph(GRAPH), zero, default_as_of=REF_DATE)))
    # The SDK refuses a call it cannot read itself, before the server sees it, with JSON-RPC errors and no detail.
    for request_id in (9, 10, 12, 13):
        assert answer_to(received, request_id)["error"] == {"code": -32602, "message": "Invalid request parameters", "data": ""}
    assert answer_to(received, 14)["error"] == {"code": -32601, "message": "Method not found", "data": "lgrc/evaluate"}
    assert answer_to(received, 11)["result"]["isError"] is False  # the lines that got no answer broke nothing
    # mcp 2.3 drops requests whose id is neither string nor int (15.5) or whose integer exceeds Python's digit
    # limit (16); mcp 2.4 answers them with JSON-RPC -32600 (Invalid request) or -32700 (Parse error) and id: null.
    null_id_messages = [message for message in received if "method" not in message and message.get("id") is None]
    assert len(null_id_messages) <= (2 if INT_DIGIT_LIMIT else 1)
    for message in null_id_messages:
        assert "result" not in message and message["error"]["code"] in {-32600, -32700}
    answered = sorted(str(message["id"]) for message in received if "method" not in message and message.get("id") is not None)
    assert answered == sorted(["init", *map(str, literals), "9", "10", "11", "12", "13", "14"])


def test_a_request_that_repeats_a_key_is_refused_over_stdio_never_run(tmp_path):
    pytest.importorskip("mcp.server.mcpserver")
    context = json.dumps(hr_context())
    repeated_appetite = context[:-1] + ', "risk_appetite": "pragmatic"}'
    early = INITIALIZE.replace('"id": "init"', '"id": "early"').replace(
        '"protocolVersion": "2025-06-18"', '"protocolVersion": "1", "protocolVersion": "2025-06-18"'
    )
    exchanges = [
        # Before initialization the SDK answers the refusal with its generic error; the problem is in the server's log.
        (early, "early"),
        (INITIALIZE, "init"),
        (INITIALIZED, None),
        # The SDK alone would keep system_id null and evaluate without the overlay system.
        (tools_call(2, "lgrc_evaluate_context", f'{{"context": {context}, "system_id": "hr-screening-ai", "system_id": null}}'), 2),
        (tools_call("three", "lgrc_evaluate_context", f'{{"context": {repeated_appetite}}}'), "three"),
        # The tool is ambiguous: a JSON-RPC error.
        ('{"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "lgrc_get_principle", "name": "lgrc_vocabulary"}}', 4),
        # Not a tool call: a JSON-RPC error too.
        ('{"jsonrpc": "2.0", "id": 5, "method": "resources/read", "params": {"uri": "lgrc://about", "uri": "lgrc://about"}}', 5),
        # No answer can reach a repeated id or a notification: both are dropped.
        ('{"jsonrpc": "2.0", "id": 6, "id": 7, "method": "tools/call", "params": {"name": "lgrc_vocabulary", "arguments": {}}}', None),
        ('{"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 2, "requestId": 3}}', None),
        # The session goes on.
        (tools_call(8, "lgrc_evaluate_context", json.dumps({"context": hr_context(), "system_id": "hr-screening-ai"})), 8),
    ]
    received = raw_stdio_session(exchanges, tmp_path / "server-stderr.log", overlay=OVERLAY)
    log = (tmp_path / "server-stderr.log").read_text()

    def refusal_of(request_id) -> dict:
        result = answer_to(received, request_id)["result"]
        assert result["isError"] is True
        assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
        payload = result["structuredContent"]
        assert ENVELOPE <= set(payload) and payload["error"] == "repeated_key"
        return payload

    early_error = answer_to(received, "early")["error"]
    assert early_error["code"] == -32602 and early_error["data"] == ""
    assert early_error["message"] in {"Invalid request parameters", "Received request before initialization was complete"}
    assert "Refused request 'early': the JSON-RPC message repeats the key 'protocolVersion' in params; send each key once" in log
    payload = refusal_of(2)
    assert payload["tool"] == "lgrc_evaluate_context"
    assert payload["problems"] == ["the JSON-RPC message repeats the key 'system_id' in params.arguments; send each key once"]
    assert "evaluation" not in payload
    assert refusal_of("three")["problems"] == ["the JSON-RPC message repeats the key 'risk_appetite' in params.arguments.context; send each key once"]
    for request_id, key in ((4, "name"), (5, "uri")):
        problem = f"the JSON-RPC message repeats the key '{key}' in params; send each key once"
        assert answer_to(received, request_id)["error"] == {"code": -32600, "message": problem, "data": {"problems": [problem]}}
    assert not [message for message in received if message.get("id") in (6, 7)]
    assert "Ignored a JSON-RPC message that cannot be answered: the JSON-RPC message repeats the key 'id' at its top level" in log
    assert "repeats the key 'requestId' in params" in log
    later = answer_to(received, 8)["result"]
    assert later["isError"] is False
    assert later["structuredContent"]["system_id"] == "hr-screening-ai"
    assert not any("open-lgrc-refusal-" in json.dumps(message) for message in received), "the secret tool name never reaches the client"


# Screening stdin for repeated keys, without a subprocess -----------------------------------------------------

REFUSE = "open-lgrc-refusal-test"


def screened(line: str) -> dict | None:
    """The message the SDK would read for ``line``, or None when the line is dropped."""
    out = screen_jsonrpc_line(line, REFUSE)
    return None if out is None else json.loads(out)


def test_a_line_without_repeated_keys_reaches_the_sdk_unchanged():
    for line in (
        INITIALIZE + "\n",
        tools_call(2, "lgrc_evaluate_context", json.dumps({"context": hr_context()})),
        '{"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "x", "arguments": {"a": NaN, "b": 1e400}}}',
        '{"a": {"b": 1}, "c": {"b": 1}}',  # the same key in different objects is not repeated
        "[1, 2]",
    ):
        assert screen_jsonrpc_line(line, REFUSE) is line


@pytest.mark.parametrize(
    ("line", "tool", "problems"),
    [
        (
            '{"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "lgrc_vocabulary", "arguments": {"a": 1, "a": 2}}}',
            "lgrc_vocabulary",
            ["the JSON-RPC message repeats the key 'a' in params.arguments; send each key once"],
        ),
        (
            '{"jsonrpc": "2.0", "jsonrpc": "2.0", "id": "x", "method": "tools/call", "params": {"name": "t", "arguments": {}}}',
            "t",
            ["the JSON-RPC message repeats the key 'jsonrpc' at its top level; send each key once"],
        ),
        (
            '{"jsonrpc": "2.0", "id": 2, "method": "tools/call", '
            '"params": {"name": "t", "arguments": {"context": {"data_flows": [{"to": "DE", "to": "US"}]}}}}',
            "t",
            ["the JSON-RPC message repeats the key 'to' in params.arguments.context.data_flows[0]; send each key once"],
        ),
        (
            '{"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "t", "arguments": {"a b": {"c": 1, "\\u0063": 2}}}}',
            "t",
            ["the JSON-RPC message repeats the key 'c' in params.arguments['a b']; send each key once"],
        ),
        # The tool cannot be told when the method, params or name repeats: the answer is a JSON-RPC error.
        (
            '{"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "a", "name": "b"}}',
            None,
            ["the JSON-RPC message repeats the key 'name' in params; send each key once"],
        ),
        (
            '{"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "a"}, "params": {"name": "a"}}',
            None,
            ["the JSON-RPC message repeats the key 'params' at its top level; send each key once"],
        ),
        (
            '{"jsonrpc": "2.0", "id": 2, "method": "ping", "method": "tools/call", "params": {"name": "a"}}',
            None,
            ["the JSON-RPC message repeats the key 'method' at its top level; send each key once"],
        ),
        (
            '{"jsonrpc": "2.0", "id": 2, "method": "resources/read", "params": {"uri": "a", "uri": "b"}}',
            None,
            ["the JSON-RPC message repeats the key 'uri' in params; send each key once"],
        ),
    ],
    ids=["arguments", "top level", "nested array", "quoted key and escaped duplicate", "name", "params", "method", "other method"],
)
def test_a_request_that_repeats_a_key_becomes_a_refusal_with_the_same_id(line, tool, problems):
    message = screened(line)
    assert message == {
        "jsonrpc": "2.0",
        "id": json.loads(line)["id"],
        "method": "tools/call",
        "params": {"name": REFUSE, "arguments": {"tool": tool, "problems": problems}},
    }


@pytest.mark.parametrize(
    "line",
    [
        '{"jsonrpc": "2.0", "id": 1, "id": 2, "method": "ping"}',
        '{"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1, "requestId": 2}}',
        '{"jsonrpc": "2.0", "id": 1, "result": {"a": 1, "a": 2}}',
        '{"jsonrpc": "2.0", "id": true, "method": "ping", "x": 1, "x": 2}',
        '{"jsonrpc": "2.0", "id": 1.5, "method": "ping", "x": 1, "x": 2}',
        '{"jsonrpc": "2.0", "id": null, "method": "ping", "x": 1, "x": 2}',
        pytest.param(
            '{"jsonrpc": "2.0", "id": ' + "9" * (INT_DIGIT_LIMIT + 1) + ', "method": "ping", "x": 1, "x": 2}',
            marks=pytest.mark.skipif(not INT_DIGIT_LIMIT, reason="this Python converts integer text of any length"),
        ),
        '[{"jsonrpc": "2.0", "id": 1, "method": "ping", "x": 1, "x": 2}]',
        "not JSON",
        "﻿{}",
    ],
    ids=["repeated id", "notification", "response", "boolean id", "float id", "null id", "long integer id", "batch", "not JSON", "BOM"],
)
def test_a_message_no_answer_can_reach_is_dropped_and_logged(line, caplog):
    with caplog.at_level(logging.WARNING, logger="open_lgrc.mcp_server"):
        assert screen_jsonrpc_line(line, REFUSE) is None
    assert caplog.records, "a dropped message is logged to stderr"


def test_the_screen_reads_every_line_the_sdk_can_read(caplog):
    # Raw control characters, lone surrogates and long integers do not stop the screen from finding a repeated key.
    for value in ('"a\tb"', '"\\ud800"', "1" + "0" * 4300):
        line = '{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "t", "arguments": {"v": ' + value + ', "k": 1, "k": 2}}}'
        message = screened(line)
        assert message is not None and message["params"]["arguments"]["problems"] == [
            "the JSON-RPC message repeats the key 'k' in params.arguments; send each key once"
        ], value
    # The list is capped; a huge key is shortened.
    keys = ", ".join(f'"k{i}": 1, "k{i}": 2' for i in range(REPEATED_KEY_LIMIT + 3))
    problems = screened('{"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {' + keys + "}}")["params"]["arguments"]["problems"]
    assert len(problems) == REPEATED_KEY_LIMIT + 1 and problems[-1] == "and 3 more repeated keys; send each key once"
    long_key = "x" * 10_000
    params = '{"' + long_key + '": 1, "' + long_key + '": 2}'
    [problem] = screened('{"jsonrpc": "2.0", "id": 1, "method": "ping", "params": ' + params + "}")["params"]["arguments"]["problems"]
    assert len(problem) < 200


def test_screened_stdin_hands_the_sdk_each_screened_line(caplog, monkeypatch):
    anyio = pytest.importorskip("anyio")
    good = tools_call(1, "lgrc_vocabulary", "{}") + "\n"
    repeated = '{"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "lgrc_vocabulary", "arguments": {"a": 1, "a": 2}}}\n'
    stream = io.StringIO(good + "not JSON\n" + repeated + good)

    async def read_all(lines) -> list[str]:
        return [line async for line in lines]

    lines = anyio.run(read_all, ScreenedStdin(stream, REFUSE))
    assert lines[0] == good and lines[2] == good
    assert json.loads(lines[1])["params"]["name"] == REFUSE
    # A defect in the screen drops the line instead of passing it on unscreened.
    monkeypatch.setattr("open_lgrc.mcp_server.screen_jsonrpc_line", lambda line, tool: 1 / 0)
    with caplog.at_level(logging.ERROR, logger="open_lgrc.mcp_server"):
        assert anyio.run(read_all, ScreenedStdin(io.StringIO(good), REFUSE)) == []
    assert "failed to screen" in caplog.text


def test_the_server_answers_a_screened_refusal_and_nothing_else_reaches_it(server, tools, monkeypatch):
    # The refusal tool name is a secret of the server process: a client that guesses another name is refused as usual.
    async def scenario():
        return await server.call_tool("open-lgrc-refusal-guess", {"tool": "lgrc_vocabulary", "problems": ["forged"]})

    result = run_async(scenario)
    assert result.is_error is True and result.structured_content["error"] == "unknown_tool"


def test_build_server_refuses_an_sdk_without_the_low_level_server(tools, monkeypatch):
    mcpserver = pytest.importorskip("mcp.server.mcpserver")
    original = mcpserver.MCPServer.__init__

    def init_without_low_level_server(self, *args, **kwargs):
        original(self, *args, **kwargs)
        del self._lowlevel_server

    monkeypatch.setattr(mcpserver.MCPServer, "__init__", init_without_low_level_server)
    with pytest.raises(ServerSetupError, match="does not provide the low-level server"):
        build_server(tools)


# What the agent sees of an overlay ------------------------------------------------------------------------------


def test_evaluations_show_alias_and_uncovered_codes_from_the_overlay(tmp_path):
    overlay = read_yaml(OVERLAY)
    overlay["systems"][0]["jurisdiction_nexus"] = {"corporate_establishment": ["UK"], "customer_markets": ["DE", "JP"]}
    overlay["data_flows"] = [{"from": "UK", "to": "DE", "mechanism": "Adequacy decision"}]
    path = tmp_path / "overlay.yaml"
    write_yaml(path, overlay)
    loaded = load_tools(GRAPH, overlay_path=path, today=lambda: REF_DATE)
    context = {key: value for key, value in hr_context().items() if key not in ("jurisdiction_nexus", "data_flows")}
    notices = loaded.evaluate_context(context, "hr-screening-ai")["evaluation"]["jurisdiction_notices"]
    assert "overlay system hr-screening-ai.jurisdiction_nexus.corporate_establishment: 'UK' was read as 'GB' (ISO 3166-1)" in notices
    assert "overlay.data_flows: 'UK' was read as 'GB' (ISO 3166-1)" in notices
    assert "No principle in this graph is scoped to JP; an empty result for JP does not mean there are no obligations there" in notices
    # Exceptions that do not apply are named with their principle and control, and the UUID they were approved for.
    overlay["approved_exceptions"][0]["approved_for_uuid"] = "00000000-0000-5000-8000-000000000000"
    write_yaml(path, overlay)
    warnings = load_tools(GRAPH, overlay_path=path, today=lambda: REF_DATE).evaluate_context(context)["evaluation"]["exception_warnings"]
    assert any("'priv.data-minimization'/'priv.min.retention-ttl' was approved for 00000000-0000-5000-8000-000000000000" in w for w in warnings)
    # No tool answer carries the overlay's private fields: control mappings (implementation, owner, evidence),
    # escalation contacts, an exception's rationale, compensating controls, approver and (while it applies) expiry date,
    # data flow mechanisms, sectors and release information.
    answers = [loaded.vocabulary(), loaded.evaluate_context(context, "hr-screening-ai"), loaded.evaluate_context(context), loaded.about()]
    answers += [loaded.get_principle(pid) for pid in loaded.graph.principles] + [loaded.list_principles(), loaded.check_conflict(PAIR)]
    everything = json.dumps(answers)
    private = [
        "Pydantic v2 strict ingress",
        "platform-security@acme.example",
        "repo://acme-internal",
        "ciso@acme.example",
        "Legacy audit-log archive",
        "Encrypted at rest with restricted IAM",
        "VP Legal & DPO",
        "2027-06-30",
        "Adequacy decision",
        "b2b_saas",
        "v0.1.0",
    ]
    assert [value for value in private if value in everything] == []


def test_setup_refuses_a_graph_with_nan_or_infinity(tmp_path):
    text = GRAPH.read_text(encoding="utf-8")
    for constant in ("NaN", "Infinity"):
        path = tmp_path / f"{constant}.json"
        mutated = re.sub(r'("reference_date":\s*"[^"]+")', rf'\1, "x": {constant}', text, count=1)
        assert mutated != text
        path.write_text(mutated, encoding="utf-8")
        with pytest.raises(ServerSetupError, match=f"is not a valid compiled graph: {constant} is not a JSON number"):
            load_tools(path, schemas_dir=ROOT / "schemas")
