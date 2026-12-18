from __future__ import annotations

import hashlib
import importlib
import json
import shutil
import subprocess
import sys

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from conftest import REF_DATE, ROOT, read_yaml, write_yaml
from open_lgrc import cli
from open_lgrc.constants import APPETITES, DOMAINS, SCHEMA_VERSION, Layout
from open_lgrc.engine import evaluate
from open_lgrc.mcp_server import (
    DISCLAIMER,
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


def schema(name: str) -> dict:
    return json.loads((ROOT / "schemas" / f"{name}.schema.json").read_text())


def hr_context() -> dict:
    return read_yaml(EVAL)["system_context"]


def run_async(scenario):
    anyio = pytest.importorskip("anyio")
    return anyio.run(scenario)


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


# lgrc_vocabulary -----------------------------------------------------------------------------------


def test_vocabulary_lists_the_exact_ids_agents_must_use(tools, baseline):
    vocabulary = tools.vocabulary()
    assert [t["id"] for t in vocabulary["triggers"]] == [t["id"] for t in baseline["taxonomy"]["triggers"]]
    assert set(vocabulary["triggers"][0]) == {"id", "domain", "description", "synonyms", "positive_examples", "excludes"}
    assert {m["id"]: m["unit"] for m in vocabulary["metrics"]}["authorized_users_count"] == "count"
    assert vocabulary["actor_roles"] == schema("principle")["$defs"]["actorRole"]["enum"]
    assert "DE" in vocabulary["jurisdictions"]["blocs"]["EU"]
    assert vocabulary["jurisdictions"]["federal_prefixes"] == ["US", "CA"]
    assert vocabulary["risk_appetites"] == list(APPETITES)
    assert vocabulary["domains"] == list(DOMAINS)
    assert vocabulary["ai_risk_tiers"] == schema("mcp-query")["properties"]["request"]["properties"]["context"]["properties"]["ai_risk_tier"]["enum"]
    assert [s["system_id"] for s in vocabulary["overlay"]["systems"]] == ["hr-screening-ai", "enterprise-billing-kyb"]
    assert vocabulary["context_schema"]["required"] == ["jurisdictions", "actor_roles", "triggers"]


def test_documented_default_risk_appetite_is_what_the_engine_uses(bare_tools):
    context = hr_context()
    del context["risk_appetite"], context["domain_overrides"]
    implicit = bare_tools.evaluate_context(context)["evaluation"]
    explicit = bare_tools.evaluate_context({**context, "risk_appetite": bare_tools.vocabulary()["default_risk_appetite"]})["evaluation"]
    assert implicit == explicit
    assert implicit["matched_conflicts"], "the scenario must reach a conflict, or the default appetite is not exercised"


# Envelope and determinism ----------------------------------------------------------------------------


def test_every_tool_result_carries_digest_version_and_disclaimer(tools):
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
        assert result["graph_digest"] == digest
        assert result["graph_schema_version"] == SCHEMA_VERSION
        assert result["disclaimer"] == "Informational only, not legal advice. Verify against the cited official texts."


def test_refusals_carry_the_same_envelope(tools):
    with pytest.raises(ToolInputError) as info:
        tools.get_principle("priv.nope")
    payload = tools.error_payload("lgrc_get_principle", info.value)
    assert payload["error"] == "unknown_id"
    assert payload["problems"] == info.value.problems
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


def test_evaluate_context_matches_the_cli(tools, capsys):
    code = cli.main(["evaluate", "--graph", str(GRAPH), "--context", str(EVAL), "--overlay", str(OVERLAY), "--system-id", "hr-screening-ai"])
    assert code == 0
    assert json.loads(capsys.readouterr().out) == tools.evaluate_context(hr_context(), "hr-screening-ai")["evaluation"]


def test_evaluation_notes_explain_what_shaped_the_answer(tools):
    notes = tools.evaluate_context(hr_context(), "hr-screening-ai")["notes"]
    assert any("Overlay system 'hr-screening-ai' supplied actor_roles, jurisdiction_nexus, ai_risk_tier" in note for note in notes)
    assert any("ethics-trade-sanctions (overlay conservative, context balanced)" in note for note in notes)
    assert any(note.startswith("escalation_required is true") for note in notes)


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
    assert "context.jurisdictions[0]" in text
    assert "context.ai_risk_tier" in text
    assert "context.metrics.authorized_users_count: -1 is below the minimum 0" in text


def test_context_must_be_an_object(tools):
    with pytest.raises(ToolInputError, match="context must be a JSON object, not list"):
        tools.evaluate_context(["DE"])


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


def test_missing_as_of_date_uses_the_server_clock_and_says_so(tools):
    context = hr_context()
    del context["as_of_date"]
    result = tools.evaluate_context(context, "hr-screening-ai")
    assert result["evaluation"]["evaluated_as_of_date"] == REF_DATE.isoformat()
    assert result["as_of_date_source"] == "server_clock"
    assert any("as_of_date was not given" in note for note in result["notes"])


def test_missing_nexus_is_flagged_instead_of_passing_silently(bare_tools):
    context = hr_context()
    del context["jurisdiction_nexus"]
    result = bare_tools.evaluate_context(context)
    assert "priv.data-minimization" not in result["evaluation"]["matched_principles"]
    note = next(note for note in result["notes"] if "jurisdiction_nexus was not given" in note)
    assert "ai.bias-monitoring" in note and "priv.data-minimization" in note


def test_missing_metric_is_reported_as_undetermined(bare_tools):
    context = read_yaml(ROOT / "evals/eval.unknown-threshold-and-sanctions.yaml")["system_context"]
    result = bare_tools.evaluate_context(context)
    assert result["evaluation"]["unknown_threshold_principles"] == [
        {"principle_id": "priv.il-sensitive-minimization", "missing_metrics": ["authorized_users_count"]}
    ]
    assert any("undetermined because a metric is missing" in note for note in result["notes"])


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
    with pytest.raises(ToolInputError, match="principle_id must be a string"):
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
        "jurisdictions": ["EEA", "UK"],
        "deontic": "obligation",
        "maturity": "beta",
        "status": "active",
    }

    def ids(**filters):
        return [row["id"] for row in tools.list_principles(**filters)["principles"]]

    assert ids(domain="privacy") == ["priv.data-minimization", "priv.il-sensitive-minimization"]
    assert ids(jurisdiction="DE") == ["ai.bias-monitoring", "priv.data-minimization"]  # EEA-scoped principles cover DE
    assert ids(jurisdiction="US-CA") == ["ets.sanctions-50pct-screening"]  # US-scoped principles cover US-CA
    assert ids(domain="privacy", jurisdiction="IL") == ["priv.il-sensitive-minimization"]
    assert ids(jurisdiction="GLOBAL") == []


def test_list_principles_rejects_unknown_filters_with_suggestions(tools):
    with pytest.raises(ToolInputError) as info:
        tools.list_principles(domain="privcy", jurisdiction="de")
    assert info.value.code == "invalid_argument"
    first, second = info.value.problems
    assert "did you mean 'privacy'?" in first
    assert "did you mean 'DE'?" in second


def test_suggestions_ignore_case_and_separators_and_resolve_aliases():
    assert suggest("High Risk AI Deployment", ["high_risk_ai_deployment", "bias_testing"]) == ["high_risk_ai_deployment"]
    aliases = {"pii_collection": ["personal_data_collection"]}
    assert suggest("pii_colection", ["personal_data_collection"], aliases=aliases) == ["personal_data_collection"]
    assert suggest("zzz", ["bias_testing"]) == []


# lgrc://about ------------------------------------------------------------------------------------------


def test_about_reports_counts_reference_date_digest_and_disclaimer(tools, baseline):
    about = tools.about()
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


def test_schemas_are_found_next_to_the_graph_or_named_explicitly(tmp_path):
    (tmp_path / "dist").mkdir()
    shutil.copy(GRAPH, tmp_path / "dist" / "lgrc-graph.json")
    shutil.copytree(ROOT / "schemas", tmp_path / "schemas")
    assert find_schemas_dir(tmp_path / "dist" / "lgrc-graph.json") == tmp_path / "schemas"
    (tmp_path / "empty").mkdir()
    with pytest.raises(ServerSetupError, match="does not contain mcp-query.schema.json"):
        find_schemas_dir(GRAPH, tmp_path / "empty")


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
                about = await client.read_resource("lgrc://about")
        return listed, result, about

    listed, result, about = anyio.run(scenario)
    server_log = log_path.read_text()
    assert [tool.name for tool in listed.tools] == list(TOOL_NAMES), server_log
    assert result.is_error is False, (result.content, server_log)
    payload = result.structured_content
    assert payload["evaluation"]["escalation_required"] is True
    assert payload["evaluation"]["matched_conflicts"][0]["selected_paths"] == ["conservative-synthetic-only-hold"]
    assert payload["graph_digest"] == cli.load_graph(GRAPH).digest
    assert json.loads(about.contents[0].text)["graph_digest"] == payload["graph_digest"]
    assert "open-lgrc MCP server: graph sha256:" in server_log
