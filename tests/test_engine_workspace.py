"""A small, self-contained Open LGRC workspace for engine tests.

It copies only the repository's JSON schemas and writes its own taxonomy, sources, principles,
conflicts, overlays and evals. The engine tests build on it instead of on the seed library, which a
later change rewrites, so they test the engine's rules and nothing else.
"""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from conftest import REF_DATE, ROOT, write_yaml
from open_lgrc.compiler import compile_workspace
from open_lgrc.engine import Graph, evaluate

AS_OF = REF_DATE.isoformat()

TRIGGERS = [
    {"id": "data_collection", "domain": "privacy", "description": "Collecting personal data about people."},
    {"id": "sensitive_data", "domain": "privacy", "description": "Processing special categories of personal data."},
    {"id": "model_testing", "domain": "ai-governance", "description": "Testing an AI model before or after release."},
    {"id": "export_sale", "domain": "ethics-trade-sanctions", "description": "Selling goods or services across a border."},
]

METRICS = [
    {"id": "employee_count", "domain": "corporate", "unit": "count", "minimum": 0, "description": "Full-time equivalent headcount."},
    {"id": "user_count", "domain": "privacy", "unit": "count", "minimum": 0, "description": "Number of users with access to the data."},
    {"id": "turnover_eur", "domain": "corporate", "unit": "eur", "minimum": 0, "description": "Annual turnover in euro."},
]

HIERARCHY = {
    "schema_version": "0.1",
    "wildcard": "GLOBAL",
    "blocs": {"EU": ["DE", "FR"], "EEA": ["DE", "FR", "NO"]},
    "aliases": {"UK": "GB", "EL": "GR"},
    "federal_prefixes": ["US"],
}

RESPONSE_SCHEMA = json.loads((ROOT / "schemas/mcp-query.schema.json").read_text(encoding="utf-8"))


def response_errors(result: dict[str, Any]) -> list[str]:
    """Problems of ``result`` against the evaluation response of schemas/mcp-query.schema.json."""
    schema = {"$schema": RESPONSE_SCHEMA["$schema"], **RESPONSE_SCHEMA["properties"]["response"]}
    return [error.message for error in Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(result)]


class MiniWorkspace:
    """Writes records into a fresh workspace and compiles it. Every record gets valid defaults."""

    def __init__(self, root: Path):
        self.root = root
        shutil.copytree(ROOT / "schemas", root / "schemas")
        for name in ("taxonomy", "library/sources", "library/principles", "library/conflicts", "examples/overlays", "evals", "runtime/hooks/rules"):
            (root / name).mkdir(parents=True, exist_ok=True)
        (root / "runtime/hooks/opa-capabilities.json").write_text('{"builtins": []}\n', encoding="utf-8")
        write_yaml(root / "taxonomy/triggers.yaml", {"schema_version": "0.1", "triggers": TRIGGERS})
        write_yaml(root / "taxonomy/metrics.yaml", {"schema_version": "0.1", "metrics": METRICS})
        write_yaml(root / "taxonomy/jurisdictions.yaml", HIERARCHY)

    def source(
        self,
        sid: str,
        jurisdiction: str,
        *,
        effective_from: str = "2020-01-01",
        status: str = "in_force",
        type: str = "legislation",
        authority_level: str = "binding",
        anchors: list[dict[str, Any]] | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        doc: dict[str, Any] = {
            "id": sid,
            "schema_version": "0.1",
            "type": type,
            "authority_level": authority_level,
            "issuer": "Test issuer",
            "jurisdiction": jurisdiction,
            "title": f"Test source {sid}",
            "canonical_url": f"https://example.org/{sid}",
            "effective_from": effective_from,
            "anchors": anchors
            or [{"anchor_id": "art-1", "ref": "Art. 1", "summary": "The provision the test principles cite.", "effective_date": effective_from}],
            "status": status,
            "watch_feed": {"feed_type": "manual", "check_cadence_days": 90, "last_checked": AS_OF},
            "verification": {"verified_by": "@octocat", "verified_at": AS_OF, "method": "ai_assisted_draft"},
        }
        doc.update(extra)
        write_yaml(self.root / "library/sources" / f"{sid}.yaml", doc)
        return doc

    def principle(
        self,
        pid: str,
        jurisdictions: list[str],
        grounded_in: list[dict[str, Any]],
        *,
        conditions: dict[str, Any] | None = None,
        controls: list[dict[str, Any]] | None = None,
        **applicability: Any,
    ) -> dict[str, Any]:
        """Write a principle; ``controls`` are extra organizational controls next to the default one."""
        domain = {"priv": "privacy", "ai": "ai-governance", "ets": "ethics-trade-sanctions", "corp": "corporate"}[pid.split(".")[0]]
        stem = pid.split(".", 1)[1].replace("-", "")[:16]
        doc: dict[str, Any] = {
            "id": pid,
            "schema_version": "0.1",
            "domain": domain,
            "title": f"Test principle {pid}",
            "version": "0.1.0",
            "status": "active",
            "maturity": "beta",
            "consensus": "settled",
            "applicability": {"jurisdictions": jurisdictions, "conditions": conditions or {"all_of": ["data_collection"]}, **applicability},
            "rule": {"deontic": "obligation", "summary": f"A test obligation for the engine tests ({pid})."},
            "grounded_in": [{"anchor_ids": ["art-1"], "relation": "mandates", **entry} for entry in grounded_in],
            "counsel": {
                "organizational": [
                    {"control_id": f"test.{stem}.control", "control": "A test control.", "waivable": False, "evidence": ["Test evidence"]},
                    *(controls or []),
                ]
            },
            "risk_profile": {"severity": "low", "enforcement_priority": "baseline"},
            "provenance": {"ai_assisted": True},
            "lifecycle": {"volatility": "low", "last_verified": AS_OF, "maintainers": ["@octocat"]},
        }
        write_yaml(self.root / "library/principles" / f"{pid}.yaml", doc)
        return doc

    def conflict(self, cid: str, principles: list[str], *, when_triggers: dict[str, Any] | None = None) -> dict[str, Any]:
        stem = cid.split(".", 1)[1].replace("-", "")[:16]
        doc: dict[str, Any] = {
            "id": cid,
            "schema_version": "0.1",
            "principles_in_tension": principles,
            "tension": "The test principles pull in opposite directions.",
            "precedence_logic": ["The first principle prevails in every test."],
            "resolution_paths": [
                {
                    "path_id": "first-prevails",
                    "priority": 1,
                    "condition": "Always, in these tests.",
                    "resolution_mode": "override",
                    "prevailing_principles": [principles[0]],
                    "recommended_approach": "Follow the first principle.",
                    "required_safeguards": [{"safeguard_id": f"test.{stem}.safeguard", "safeguard": "A test safeguard.", "evidence": ["Test"]}],
                }
            ],
            "escalation_trigger": "Never, in these tests.",
            "lifecycle": {"volatility": "low", "last_verified": AS_OF, "maintainers": ["@octocat"]},
        }
        if when_triggers:
            doc["when_triggers"] = when_triggers
        write_yaml(self.root / "library/conflicts" / f"{cid}.yaml", doc)
        return doc

    def overlay(self, name: str, active_jurisdictions: list[str], **fields: Any) -> dict[str, Any]:
        doc: dict[str, Any] = {
            "schema_version": "0.1",
            "org_name": "Test organization",
            "upstream_version": "v0.1.0",
            "active_jurisdictions": active_jurisdictions,
            "actor_roles": ["controller"],
            "company_maturity_tier": "growth",
            "default_risk_appetite": "balanced",
            **fields,
        }
        write_yaml(self.root / "examples/overlays" / name, doc)
        return doc

    def eval(self, eval_id: str, context: dict[str, Any], assertions: dict[str, Any]) -> dict[str, Any]:
        doc = {
            "id": eval_id,
            "schema_version": "0.1",
            "title": f"Test eval {eval_id}",
            "scenario_prompt": "A scenario written for the engine tests.",
            "system_context": {"actor_roles": ["controller"], "risk_appetite": "balanced", **context},
            "assertions": {"max_source_drift_allowed": "clean_only", **assertions},
        }
        write_yaml(self.root / "evals" / f"{eval_id}.yaml", doc)
        return doc

    def compile(self) -> tuple[dict[str, Any], list[str]]:
        return compile_workspace(self.root, REF_DATE, deterministic=True)

    def compiled(self) -> dict[str, Any]:
        compiled, errors = self.compile()
        assert not errors, errors
        return compiled

    def graph(self) -> Graph:
        return Graph.from_compiled(self.compiled())


def context(*jurisdictions: str, as_of: str = AS_OF, **fields: Any) -> dict[str, Any]:
    """A context in ``jurisdictions`` for a controller that collects personal data."""
    return {"as_of_date": as_of, "jurisdictions": list(jurisdictions), "actor_roles": ["controller"], "triggers": ["data_collection"], **fields}


def run(graph: Graph | dict[str, Any], ctx: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    """Evaluate and check the result against the published response contract."""
    if isinstance(graph, dict):
        graph = Graph.from_compiled(copy.deepcopy(graph))
    result = evaluate(graph, ctx, default_as_of=REF_DATE, **kwargs)
    assert not response_errors(result), response_errors(result)
    return result


@pytest.fixture
def mini(tmp_path: Path) -> MiniWorkspace:
    return MiniWorkspace(tmp_path)


def test_an_empty_mini_workspace_compiles(mini):
    mini.source("test.law.2020", "EEA")
    mini.principle("priv.base", ["EEA"], [{"source_id": "test.law.2020"}])
    compiled = mini.compiled()
    assert sorted(compiled["principles"]) == ["priv.base"]
    assert compiled["taxonomy"]["jurisdictions"]["blocs"]["EU"] == ["DE", "FR"]


def test_the_mini_workspace_is_independent_of_the_seed_library(mini):
    assert not (mini.root / "library/sources/eu.gdpr.2016.yaml").exists()
    assert sorted(path.name for path in (mini.root / "taxonomy").iterdir()) == ["jurisdictions.yaml", "metrics.yaml", "triggers.yaml"]
