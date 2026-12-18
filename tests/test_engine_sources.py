"""Source statuses: `current` guidance and standards, and supersession."""

from __future__ import annotations

import pytest

from open_lgrc.constants import ACTIVE_SOURCE_STATUSES
from test_engine_workspace import MiniWorkspace, context, run


@pytest.fixture
def mini(tmp_path):
    return MiniWorkspace(tmp_path)


@pytest.mark.parametrize(("source_type", "authority"), [("guidance", "persuasive"), ("standard", "standard")])
def test_current_is_accepted_for_guidance_and_standards(mini, source_type, authority):
    mini.source("test.law.2020", "EEA")
    mini.source("test.guide.2024", "EEA", type=source_type, authority_level=authority, status="current")
    mini.principle("priv.guided", ["EEA"], [{"source_id": "test.law.2020"}, {"source_id": "test.guide.2024", "relation": "implements"}])
    assert "test.guide.2024" in mini.compiled()["sources"]


@pytest.mark.parametrize("source_type", ["legislation", "regulation", "case-law"])
def test_current_is_refused_for_texts_with_force_of_law(mini, source_type):
    mini.source("test.law.2020", "EEA", type=source_type, status="current")
    _, errors = mini.compile()
    assert any("status 'current' is only for a guidance document or a standard" in e and repr(source_type) in e for e in errors), errors


def test_the_engine_treats_current_like_in_force(mini):
    assert "current" in ACTIVE_SOURCE_STATUSES
    mini.source("test.guide.2024", "EEA", type="guidance", authority_level="persuasive", status="current", effective_from="2024-01-01")
    mini.principle("priv.guided", ["EEA"], [{"source_id": "test.guide.2024"}])
    graph = mini.compiled()
    assert run(graph, context("DE"))["matched_principles"] == ["priv.guided"]
    assert run(graph, context("DE", as_of="2023-12-31"))["upcoming_principles"] == [
        {"principle_id": "priv.guided", "applies_from": "2024-01-01", "needs_more_information": False}
    ]


def test_a_principle_may_mandate_a_current_source(mini):
    mini.source("test.standard.2024", "EEA", type="standard", authority_level="standard", status="current")
    mini.source("test.law.2020", "EEA")
    mini.principle("priv.guided", ["EEA"], [{"source_id": "test.law.2020"}, {"source_id": "test.standard.2024"}])
    _, errors = mini.compile()
    assert not any("non-active source" in e for e in errors), errors


def test_a_superseded_source_must_name_its_successor(mini):
    mini.source("test.old.2010", "EEA", status="superseded")
    _, errors = mini.compile()
    assert any("Schema error" in e and "'superseded_by' is a required property" in e for e in errors), errors


def test_a_superseded_source_must_name_an_existing_successor(mini):
    mini.source("test.old.2010", "EEA", status="superseded", superseded_by="test.missing.2020")
    _, errors = mini.compile()
    assert any("superseded_by references unknown source: test.missing.2020" in e for e in errors), errors


def test_a_superseded_source_with_an_existing_successor_compiles(mini):
    mini.source("test.new.2020", "EEA", supersedes=["test.old.2010"])
    mini.source("test.old.2010", "EEA", status="superseded", superseded_by="test.new.2020")
    mini.principle("priv.base", ["EEA"], [{"source_id": "test.new.2020"}])
    mini.compiled()
