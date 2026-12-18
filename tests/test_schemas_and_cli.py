from __future__ import annotations

import json
import subprocess

import pytest
from jsonschema import Draft202012Validator

from conftest import ROOT, read_yaml
from open_lgrc import cli
from open_lgrc.constants import DOMAINS, SCHEMA_VERSION
from open_lgrc.diff import RevisionError, export_revision

SCHEMAS = sorted((ROOT / "schemas").glob("*.schema.json"))


def load(name: str) -> dict:
    return json.loads((ROOT / "schemas" / f"{name}.schema.json").read_text())


@pytest.mark.parametrize("path", SCHEMAS, ids=lambda p: p.name)
def test_every_schema_is_valid_draft_2020_12(path):
    Draft202012Validator.check_schema(json.loads(path.read_text()))


@pytest.mark.parametrize("path", SCHEMAS, ids=lambda p: p.name)
def test_schema_ids_carry_the_spec_version(path):
    doc = json.loads(path.read_text())
    assert doc["$id"].startswith("urn:open-lgrc:schema:")
    assert doc["$id"].endswith(f":{SCHEMA_VERSION}")


def test_actor_role_vocabulary_is_identical_across_schemas():
    principle = load("principle")["$defs"]["actorRole"]["enum"]
    overlay = load("overlay")["$defs"]["actorRole"]["enum"]
    eval_roles = load("eval")["properties"]["system_context"]["properties"]["actor_roles"]["items"]["enum"]
    assert principle == overlay == eval_roles


def test_domain_vocabulary_is_identical_across_schemas_and_code():
    assert tuple(load("principle")["properties"]["domain"]["enum"]) == DOMAINS
    assert tuple(load("overlay")["properties"]["domain_overrides"]["propertyNames"]["enum"]) == DOMAINS
    assert tuple(load("eval")["properties"]["system_context"]["properties"]["domain_overrides"]["propertyNames"]["enum"]) == DOMAINS
    taxonomy = load("taxonomy")["$defs"]
    assert tuple(taxonomy["triggersTaxonomy"]["properties"]["triggers"]["items"]["properties"]["domain"]["enum"]) == DOMAINS
    assert tuple(taxonomy["metricsTaxonomy"]["properties"]["metrics"]["items"]["properties"]["domain"]["enum"]) == DOMAINS


def test_every_content_file_declares_the_current_spec_version():
    for folder in ("library/sources", "library/principles", "library/conflicts", "examples/overlays", "evals", "taxonomy"):
        for path in (ROOT / folder).glob("*.yaml"):
            assert read_yaml(path).get("schema_version") == SCHEMA_VERSION, path


def test_cli_check_passes_on_the_committed_graph(capsys):
    assert cli.main(["check", "--root", str(ROOT)]) == 0
    assert "up to date" in capsys.readouterr().out


def test_cli_evaluate_accepts_an_eval_file(capsys):
    code = cli.main(
        [
            "evaluate",
            "--graph",
            str(ROOT / "dist/lgrc-graph.json"),
            "--context",
            str(ROOT / "evals/eval.saas-llm-eu-il.yaml"),
            "--overlay",
            str(ROOT / "examples/overlays/org-overlay.example.yaml"),
            "--system-id",
            "hr-screening-ai",
        ]
    )
    assert code == 0
    result = json.loads(capsys.readouterr().out)
    assert result["graph_digest"].startswith("sha256:")
    assert result["escalation_required"] is True


def test_cli_evaluate_reports_bad_context(tmp_path, capsys):
    ctx = tmp_path / "ctx.yaml"
    ctx.write_text('jurisdictions: ["DE"]\nactor_roles: ["controller"]\ntriggers: ["not_a_trigger"]\n')
    assert cli.main(["evaluate", "--graph", str(ROOT / "dist/lgrc-graph.json"), "--context", str(ctx)]) == 2
    assert "invalid_context" in capsys.readouterr().err


def test_scaffolded_principle_cannot_pass_validation_until_completed(workspace, capsys):
    assert cli.main(["new", "principle", "--root", str(workspace), "--id", "priv.cookie-consent", "--maintainer", "@octocat"]) == 0
    assert cli.main(["validate", "--root", str(workspace)]) == 1
    out = capsys.readouterr().out
    assert "Unfinished placeholder (TODO)" in out


def test_diff_refuses_non_sha_revisions(tmp_path):
    with pytest.raises(RevisionError):
        export_revision(ROOT, "main; rm -rf /", tmp_path)


def test_diff_reports_all_jurisdictions_against_an_empty_base(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git = ["git", "-c", "user.email=t@example.org", "-c", "user.name=t", "-c", "commit.gpgsign=false"]
    subprocess.run(git + ["init", "-q"], cwd=repo, check=True)
    (repo / "README.md").write_text("empty base\n")
    subprocess.run(git + ["add", "."], cwd=repo, check=True)
    subprocess.run(git + ["commit", "-qm", "base"], cwd=repo, check=True)
    base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
    import shutil

    for name in ("schemas", "taxonomy", "library", "examples", "evals", "runtime", "dist"):
        shutil.copytree(ROOT / name, repo / name, ignore=shutil.ignore_patterns(".DS_Store"))
    subprocess.run(git + ["add", "."], cwd=repo, check=True)
    subprocess.run(git + ["commit", "-qm", "head"], cwd=repo, check=True)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

    from conftest import REF_DATE
    from open_lgrc.diff import impacted_between

    report, errors = impacted_between(repo, base, head, REF_DATE)
    assert not errors, errors
    assert set(report["impacted_jurisdictions"]) >= {"EEA", "GB", "IL", "US"}
