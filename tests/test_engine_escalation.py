"""Escalation: which conflicts and principles send a decision to a person, and the reasons given."""

from __future__ import annotations

import pytest

from conftest import write_yaml
from test_engine_workspace import MiniWorkspace, context, run

LAW = "test.sanctions-act.2020"
PID = "ets.blocked-party"


@pytest.fixture
def mini(tmp_path):
    return MiniWorkspace(tmp_path)


def blocked_party(mini, escalate):
    """A US principle; ``escalate`` sets rule.escalate_when_applicable (None leaves it out)."""
    mini.source(LAW, "US")
    doc = mini.principle(PID, ["US"], [{"source_id": LAW}])
    if escalate is not None:
        doc["rule"]["escalate_when_applicable"] = escalate
        write_yaml(mini.root / "library/principles" / f"{PID}.yaml", doc)
    return doc


def test_a_principle_that_requires_a_person_escalates_when_it_applies(mini):
    blocked_party(mini, True)
    result = run(mini.graph(), context("US"))
    assert result["matched_principles"] == [PID]
    assert result["escalation_required"] is True
    assert result["escalation_reasons"] == [f"principle {PID}: a person must decide whenever it applies"]


def test_it_does_not_escalate_where_it_does_not_apply(mini):
    blocked_party(mini, True)
    result = run(mini.graph(), context("DE"))
    assert result["matched_principles"] == []
    assert result["escalation_required"] is False
    assert result["escalation_reasons"] == []


@pytest.mark.parametrize("escalate", [False, None])
def test_without_the_flag_a_matched_principle_does_not_escalate(mini, escalate):
    blocked_party(mini, escalate)
    result = run(mini.graph(), context("US"))
    assert result["matched_principles"] == [PID]
    assert result["escalation_required"] is False
    assert result["escalation_reasons"] == []


def test_the_flag_is_part_of_the_principle_identity(tmp_path):
    uuids = []
    for escalate in (None, True):
        mini = MiniWorkspace(tmp_path / str(escalate))
        blocked_party(mini, escalate)
        uuids.append(mini.compiled()["principles"][PID]["uuid"])
    assert uuids[0] != uuids[1]


def test_an_unresolved_conflict_gives_its_reason(mini):
    mini.source(LAW, "US")
    mini.principle("ets.first-rule", ["US"], [{"source_id": LAW}])
    mini.principle("ets.second-rule", ["US"], [{"source_id": LAW}])
    doc = mini.conflict("conflict.first-vs-second", ["ets.first-rule", "ets.second-rule"])
    for path in doc["resolution_paths"]:
        path["applies_to_jurisdictions"] = ["DE"]  # no path covers a US-only context
    write_yaml(mini.root / "library/conflicts" / "conflict.first-vs-second.yaml", doc)
    result = run(mini.graph(), context("US", risk_appetite="balanced"))
    assert [c["conflict_id"] for c in result["matched_conflicts"]] == ["conflict.first-vs-second"]
    assert result["escalation_required"] is True
    assert result["escalation_reasons"] == ["conflict conflict.first-vs-second: no resolution path matches this context"]
