from __future__ import annotations

import json
import re
import subprocess

import pytest
from jsonschema import Draft202012Validator

from conftest import ROOT, read_yaml
from open_lgrc import cli
from open_lgrc.compiler import make_validator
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
    raw = capsys.readouterr().out
    result = json.loads(raw)
    assert result["graph_digest"].startswith("sha256:")
    assert result["escalation_required"] is True

    # Explicit --format json must match the default output byte-for-byte.
    code_json = cli.main(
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
            "--format",
            "json",
        ]
    )
    assert code_json == 0
    assert capsys.readouterr().out == raw


def test_cli_evaluate_markdown_renders_matched_upcoming_conflicts_and_disclaimer(capsys):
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
            "--format",
            "markdown",
        ]
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "# Open LGRC Evaluation Summary" in out
    assert "**Escalation required:** `yes`" in out
    assert "`priv.data-minimization`" in out
    assert "`ai.high-risk-bias-examination`" in out
    assert "`2027-12-02`" in out
    assert "`conflict.priv-vs-ai-bias`" in out
    assert "`priv.min.retention-ttl`" in out
    assert "`None`" not in out
    assert "Informational only, not legal advice." in out


def test_cli_evaluate_markdown_renders_undetermined_metrics_and_nexus(capsys):
    code = cli.main(
        [
            "evaluate",
            "--graph",
            str(ROOT / "dist/lgrc-graph.json"),
            "--context",
            str(ROOT / "evals/eval.unknown-threshold-and-sanctions.yaml"),
            "--format",
            "markdown",
        ]
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "## Undetermined Principles (More Information Needed)" in out
    assert "`priv.il-high-security-level`" in out
    assert "`authorized_users_count`" in out

    code_nexus = cli.main(
        [
            "evaluate",
            "--graph",
            str(ROOT / "dist/lgrc-graph.json"),
            "--context",
            str(ROOT / "evals/eval.missing-nexus-is-undetermined.yaml"),
            "--format",
            "markdown",
        ]
    )
    assert code_nexus == 0
    out_nexus = capsys.readouterr().out
    assert "missing nexus" in out_nexus
    assert "`corporate_establishment`" in out_nexus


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


def _source_validator():
    return make_validator(ROOT / "schemas", "source.schema.json")


def _with_url(url: str) -> dict:
    """A minimal valid source card whose canonical_url is ``url``."""
    return {
        "id": "test.url.2020",
        "type": "legislation",
        "authority_level": "binding",
        "issuer": "Test issuer",
        "jurisdiction": "DE",
        "title": "A source for the URL tests",
        "canonical_url": url,
        "effective_from": "2020-01-01",
        "status": "in_force",
        "watch_feed": {"feed_type": "manual", "check_cadence_days": 90, "last_checked": "2026-12-15"},
        "verification": {"verified_by": "@octocat", "verified_at": "2026-12-15", "method": "ai_assisted_draft"},
    }


def _source_urls(doc: dict):
    yield doc.get("canonical_url")
    for language in doc.get("languages", []):
        yield language.get("url")
    yield (doc.get("watch_feed") or {}).get("url")
    yield (doc.get("verification") or {}).get("archive_url")


@pytest.mark.parametrize(
    "url",
    [
        "https://eur-lex.europa.eu/eli/reg/2016/679/oj/eng",
        "https://main.knesset.gov.il/Activity/Legislation/Laws/Pages/LawPrimary.aspx?lawitemid=2000234",
        "https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:32016R0679#d1e1489-1-1",
        "https://example.org:8443/a%20b/c~d_e.f?x=[1]&y=(2)*3+4,5;6=7!@'$",
        "https://example.org",
    ],
)
def test_https_urls_may_use_every_character_rfc_3986_allows(url):
    assert not list(_source_validator().iter_errors(_with_url(url)))


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org/a|b",
        'https://example.org/"quoted"',
        "https://example.org/<tag>",
        "https://example.org/{x}",
        "https://example.org/a^b",
        "https://example.org/a`b",
        "https://example.org/a\\b",
        "https://example.org/a b",
        "https://example.org/café",
        "https://example.org/%zz",
        "https://example.org/a\tb",
        "https://example.org/\n",  # Python's $ matches before a final line break; the pattern must not
        "https://127.0.0.1/x",
        "https://localhost/x",
        "https://user@example.org/",
        "http://example.org/",
    ],
)
def test_https_urls_refuse_characters_rfc_3986_does_not_allow(url):
    errors = list(_source_validator().iter_errors(_with_url(url)))
    assert any(list(e.absolute_path) == ["canonical_url"] for e in errors), url


def test_every_url_in_the_library_still_validates():
    pattern = re.compile(load("source")["$defs"]["httpsUrl"]["pattern"])
    urls = [(path.name, url) for path in sorted((ROOT / "library/sources").glob("*.yaml")) for url in _source_urls(read_yaml(path)) if url]
    assert urls
    assert [item for item in urls if not pattern.search(item[1])] == []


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


def test_jira_intake_template_context_snippet_uses_valid_canonical_vocabulary():
    import yaml

    from open_lgrc.engine import evaluate

    text = (ROOT / "examples/templates/jira-grc-intake.md").read_text(encoding="utf-8")
    match = re.search(r"```yaml\n(.*?)```", text, flags=re.S)
    assert match, "expected a fenced YAML context block in jira-grc-intake.md"
    snippet = match.group(1)
    context = yaml.safe_load(snippet)
    graph = cli.load_graph(ROOT / "dist/lgrc-graph.json")
    result = evaluate(graph, context)
    assert result["matched_principles"]
    # Every commented optional trigger example in the template must also be a canonical trigger id.
    commented_triggers = re.findall(r'#\s*-\s*"([a-z0-9_]+)"', snippet)
    assert commented_triggers
    assert set(commented_triggers) <= graph.triggers
