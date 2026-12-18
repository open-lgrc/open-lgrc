"""Upcoming principles and conflicts: what passes every check except the in-force check, and from when it applies."""

from __future__ import annotations

import copy

import pytest

from test_engine_workspace import MiniWorkspace, context, run

LAW = "test.act.2024"
LATER = "2027-08-02"


@pytest.fixture
def mini(tmp_path):
    return MiniWorkspace(tmp_path)


def phased(mini, *, status="in_force", anchor_date=LATER, **source):
    """A source in force since 2024 whose cited provision applies from ``anchor_date``."""
    anchors = [{"anchor_id": "art-1", "ref": "Art. 1", "summary": "A provision that applies later.", "effective_date": anchor_date}]
    return mini.source(LAW, "EEA", effective_from="2024-08-01", status=status, anchors=anchors, **source)


def upcoming(result):
    return result["upcoming_principles"]


def test_a_principle_whose_provision_applies_later_is_upcoming(mini):
    phased(mini)
    mini.principle("ai.later-duty", ["EEA"], [{"source_id": LAW}])
    graph = mini.compiled()
    result = run(graph, context("DE"))
    assert upcoming(result) == [{"principle_id": "ai.later-duty", "applies_from": LATER, "needs_more_information": False}]
    assert result["matched_principles"] == [] and result["required_controls"] == [] and result["citations"] == []
    assert result["needs_more_information"] is False and result["escalation_required"] is False
    assert set(result["principle_review"]) == {"ai.later-duty"}
    on_the_day = run(graph, context("DE", as_of=LATER))
    assert on_the_day["matched_principles"] == ["ai.later-duty"] and on_the_day["upcoming_principles"] == []


def test_applies_from_is_the_earliest_future_date_of_the_entries_the_check_uses(mini):
    phased(mini)
    mini.source("test.other-act.2025", "EEA", effective_from="2028-01-01")
    mini.source("test.us-act.2025", "US", effective_from="2027-01-01")  # not relevant in Germany
    mini.principle(
        "ai.later-duty",
        ["EEA", "US"],
        [{"source_id": "test.other-act.2025"}, {"source_id": LAW}, {"source_id": "test.us-act.2025"}],
    )
    assert upcoming(run(mini.compiled(), context("DE"))) == [
        {"principle_id": "ai.later-duty", "applies_from": LATER, "needs_more_information": False}
    ]
    assert upcoming(run(mini.compiled(), context("US"))) == [
        {"principle_id": "ai.later-duty", "applies_from": "2027-01-01", "needs_more_information": False}
    ]


def test_the_later_of_the_source_date_and_every_cited_anchor_date_counts(mini):
    anchors = [
        {"anchor_id": "art-1", "ref": "Art. 1", "summary": "A provision in force already.", "effective_date": "2024-08-01"},
        {"anchor_id": "art-2", "ref": "Art. 2", "summary": "A provision that applies later.", "effective_date": "2027-02-02"},
        {"anchor_id": "art-3", "ref": "Art. 3", "summary": "A provision without its own effective date."},
    ]
    mini.source(LAW, "EEA", effective_from="2027-01-01", anchors=anchors)
    mini.principle("priv.both", ["EEA"], [{"source_id": LAW, "anchor_ids": ["art-1", "art-2"]}])
    mini.principle("priv.dateless", ["EEA"], [{"source_id": LAW, "anchor_ids": ["art-3"]}])
    assert upcoming(run(mini.compiled(), context("DE"))) == [
        {"principle_id": "priv.both", "applies_from": "2027-02-02", "needs_more_information": False},
        {"principle_id": "priv.dateless", "applies_from": "2027-01-01", "needs_more_information": False},
    ]


@pytest.mark.parametrize(
    ("status", "is_upcoming"),
    [("in_force", True), ("enacted", True), ("current", True), ("amended", True), ("proposed", False), ("repealed", False), ("superseded", False)],
)
def test_only_sources_that_can_take_effect_make_a_principle_upcoming(mini, status, is_upcoming):
    mini.source(LAW, "EEA", effective_from="2027-03-01")
    mini.principle("priv.later", ["EEA"], [{"source_id": LAW}])
    graph = copy.deepcopy(mini.compiled())
    graph["sources"][LAW]["status"] = status
    result = run(graph, context("DE"))
    assert bool(result["upcoming_principles"]) is is_upcoming
    assert result["matched_principles"] == []


def test_an_enacted_law_cited_without_mandates_compiles_and_is_upcoming(mini):
    mini.source(LAW, "EEA", effective_from="2027-03-01", status="enacted")
    mini.principle("priv.later", ["EEA"], [{"source_id": LAW, "relation": "interprets"}])
    assert upcoming(run(mini.compiled(), context("DE"))) == [
        {"principle_id": "priv.later", "applies_from": "2027-03-01", "needs_more_information": False}
    ]


def test_an_entry_that_is_sunset_before_it_takes_effect_never_applies(mini):
    phased(mini, sunset_date="2027-06-30")
    mini.principle("ai.later-duty", ["EEA"], [{"source_id": LAW}])
    result = run(mini.compiled(), context("DE"))
    assert result["upcoming_principles"] == [] and result["matched_principles"] == []


def test_a_sunset_on_the_effective_date_still_counts(mini):
    phased(mini, sunset_date=LATER)
    mini.principle("ai.later-duty", ["EEA"], [{"source_id": LAW}])
    assert upcoming(run(mini.compiled(), context("DE")))[0]["applies_from"] == LATER


def test_an_upcoming_principle_with_a_missing_metric_or_nexus_needs_more_information(mini):
    phased(mini)
    mini.principle("ai.metric-duty", ["EEA"], [{"source_id": LAW}], thresholds=[{"metric": "employee_count", "op": "gte", "value": 250}])
    mini.principle("ai.nexus-duty", ["EEA"], [{"source_id": LAW}], required_nexus=["customer_markets"])
    result = run(mini.compiled(), context("DE"))
    assert upcoming(result) == [
        {"principle_id": "ai.metric-duty", "applies_from": LATER, "needs_more_information": True},
        {"principle_id": "ai.nexus-duty", "applies_from": LATER, "needs_more_information": True},
    ]
    # They are not undetermined today, so the answer for today is complete.
    assert result["unknown_threshold_principles"] == result["unknown_nexus_principles"] == []
    assert result["needs_more_information"] is False
    known = run(mini.compiled(), context("DE", metrics={"employee_count": 300}, jurisdiction_nexus={"customer_markets": ["DE"]}))
    assert [u["needs_more_information"] for u in upcoming(known)] == [False, False]


def test_a_principle_that_fails_another_check_is_not_upcoming(mini):
    phased(mini)
    mini.principle("ai.metric-duty", ["EEA"], [{"source_id": LAW}], thresholds=[{"metric": "employee_count", "op": "gte", "value": 250}])
    graph = mini.compiled()
    assert upcoming(run(graph, context("DE", metrics={"employee_count": 10}))) == []
    assert upcoming(run(graph, context("DE", triggers=["sensitive_data"]))) == []
    assert upcoming(run(graph, context("US"))) == []


def test_upcoming_conflicts_start_when_their_last_upcoming_principle_applies(mini):
    phased(mini)
    mini.source("test.now-act.2020", "EEA")
    mini.source("test.later-act.2025", "EEA", effective_from="2029-01-01")
    mini.principle("priv.now", ["EEA"], [{"source_id": "test.now-act.2020"}])
    mini.principle("ai.later-duty", ["EEA"], [{"source_id": LAW}])
    mini.principle("ai.much-later", ["EEA"], [{"source_id": "test.later-act.2025"}])
    mini.conflict("conflict.now-vs-later", ["priv.now", "ai.later-duty"])
    mini.conflict("conflict.two-later", ["ai.later-duty", "ai.much-later"], when_triggers={"all_of": ["data_collection"]})
    mini.conflict("conflict.guarded", ["priv.now", "ai.later-duty"], when_triggers={"all_of": ["model_testing"]})
    result = run(mini.compiled(), context("DE"))
    assert result["upcoming_conflicts"] == [
        {"conflict_id": "conflict.now-vs-later", "applies_from": LATER},
        {"conflict_id": "conflict.two-later", "applies_from": "2029-01-01"},
    ]
    assert result["matched_conflicts"] == [] and result["potential_conflicts"] == []
    # Not resolved: no safeguard is required and nothing escalates.
    assert result["required_controls"] == ["test.now.control"]
    assert result["matched_resolution_modes"] == [] and result["escalation_required"] is False


def test_a_conflict_with_an_undetermined_and_an_upcoming_member_is_neither_potential_nor_upcoming(mini):
    phased(mini)
    mini.source("test.now-act.2020", "EEA")
    mini.principle("priv.now", ["EEA"], [{"source_id": "test.now-act.2020"}], thresholds=[{"metric": "user_count", "op": "gte", "value": 10}])
    mini.principle("ai.later-duty", ["EEA"], [{"source_id": LAW}])
    mini.conflict("conflict.mixed", ["priv.now", "ai.later-duty"])
    result = run(mini.compiled(), context("DE"))
    assert [u["principle_id"] for u in result["unknown_threshold_principles"]] == ["priv.now"]
    assert result["potential_conflicts"] == [] and result["upcoming_conflicts"] == []


# Golden eval assertions -------------------------------------------------------------------------------


@pytest.fixture
def later_workspace(mini):
    phased(mini)
    mini.source("test.now-act.2020", "EEA")
    mini.principle("priv.now", ["EEA"], [{"source_id": "test.now-act.2020"}])
    mini.principle("ai.later-duty", ["EEA"], [{"source_id": LAW}])
    mini.conflict("conflict.now-vs-later", ["priv.now", "ai.later-duty"])
    return mini


CTX = {"as_of_date": "2026-12-15", "jurisdictions": ["DE"], "triggers": ["data_collection"]}
UPCOMING_P = [{"principle_id": "ai.later-duty", "applies_from": LATER}]
UPCOMING_C = [{"conflict_id": "conflict.now-vs-later", "applies_from": LATER}]


def test_evals_can_pin_upcoming_principles_and_conflicts(later_workspace):
    later_workspace.eval(
        "eval.later",
        CTX,
        {"expected_principles": ["priv.now"], "expected_upcoming_principles": UPCOMING_P, "expected_upcoming_conflicts": UPCOMING_C},
    )
    later_workspace.compiled()


@pytest.mark.parametrize(
    ("assertions", "message"),
    [
        ({"expected_upcoming_principles": [{"principle_id": "ai.later-duty", "applies_from": "2027-08-01"}]}, "Exact upcoming principle mismatch"),
        ({"expected_upcoming_principles": []}, "Exact upcoming principle mismatch: got=['ai.later-duty from 2027-08-02'] expected=[]"),
        ({"expected_upcoming_conflicts": []}, "Exact upcoming conflict mismatch: got=['conflict.now-vs-later from 2027-08-02'] expected=[]"),
        (
            {"allow_additional_matches": True, "expected_upcoming_principles": [{"principle_id": "priv.now", "applies_from": LATER}]},
            "Missing expected_upcoming_principles: ['priv.now from 2027-08-02']",
        ),
    ],
)
def test_eval_assertions_on_upcoming_records_are_checked(later_workspace, assertions, message):
    later_workspace.eval("eval.later", CTX, {"expected_principles": ["priv.now"], **assertions})
    _, errors = later_workspace.compile()
    assert any(message in error for error in errors), errors


def test_allow_additional_matches_accepts_a_subset_of_upcoming_records(later_workspace):
    later_workspace.eval("eval.later", CTX, {"allow_additional_matches": True, "expected_principles": [], "expected_upcoming_conflicts": []})
    later_workspace.compiled()


def test_upcoming_assertions_are_optional(later_workspace):
    later_workspace.eval("eval.later", CTX, {"expected_principles": ["priv.now"]})
    later_workspace.compiled()


def test_the_eval_schema_refuses_a_malformed_upcoming_assertion(later_workspace):
    later_workspace.eval(
        "eval.later", CTX, {"expected_principles": ["priv.now"], "expected_upcoming_principles": [{"principle_id": "ai.later-duty"}]}
    )
    _, errors = later_workspace.compile()
    assert any("Schema error at assertions.expected_upcoming_principles.0" in error and "applies_from" in error for error in errors), errors
