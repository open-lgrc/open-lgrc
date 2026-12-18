"""Applicability: conditions AND (one of any_of_groups) AND thresholds, in three-valued logic."""

from __future__ import annotations

import copy

import pytest

from open_lgrc.engine import FALSE, TRUE, UNKNOWN, eval_applicability, kleene_and, kleene_or
from open_lgrc.identity import canonicalize_condition_block, canonicalize_condition_group, canonicalize_principle, compute_uuidv5
from test_engine_workspace import MiniWorkspace, context, run

EMPLOYEES_250 = {"metric": "employee_count", "op": "gte", "value": 250}
USERS_100 = {"metric": "user_count", "op": "gte", "value": 100}


@pytest.fixture
def mini(tmp_path):
    return MiniWorkspace(tmp_path)


def app(**fields):
    return {"jurisdictions": ["EEA"], "conditions": {"all_of": ["data_collection"]}, **fields}


# Kleene logic ---------------------------------------------------------------------------------------


def test_kleene_and_and_or_follow_the_three_valued_truth_tables():
    t, f, u = (TRUE, []), (FALSE, []), (UNKNOWN, ["user_count"])
    assert kleene_and([]) == (TRUE, [])
    assert kleene_and([t, t]) == (TRUE, [])
    assert kleene_and([t, u]) == (UNKNOWN, ["user_count"])
    assert kleene_and([u, f]) == (FALSE, [])
    assert kleene_or([]) == (FALSE, [])
    assert kleene_or([f, f]) == (FALSE, [])
    assert kleene_or([f, u]) == (UNKNOWN, ["user_count"])
    assert kleene_or([u, t]) == (TRUE, [])


def test_unknown_parts_list_their_metrics_once_and_sorted():
    parts = [(UNKNOWN, ["user_count", "employee_count"]), (UNKNOWN, ["employee_count"]), (FALSE, [])]
    assert kleene_or(parts) == (UNKNOWN, ["employee_count", "user_count"])
    assert kleene_and(parts[:2]) == (UNKNOWN, ["employee_count", "user_count"])


# Groups -----------------------------------------------------------------------------------------------

GROUPS = [{"all_of": ["sensitive_data"]}, {"thresholds": [EMPLOYEES_250]}]


@pytest.mark.parametrize(
    ("triggers", "metrics", "expected"),
    [
        ({"data_collection", "sensitive_data"}, {}, (TRUE, [])),  # the first group holds; the second is not needed
        ({"data_collection"}, {"employee_count": 300}, (TRUE, [])),  # the second group holds
        ({"data_collection"}, {"employee_count": 10}, (FALSE, [])),  # no group holds
        ({"data_collection"}, {}, (UNKNOWN, ["employee_count"])),  # only the missing metric could make a group hold
        ({"sensitive_data"}, {"employee_count": 300}, (FALSE, [])),  # conditions fail: groups never replace them
    ],
)
def test_conditions_must_hold_and_one_group_must_hold(triggers, metrics, expected):
    assert eval_applicability(app(any_of_groups=GROUPS), triggers, metrics) == expected


def test_a_group_whose_triggers_fail_is_false_even_if_its_metric_is_missing():
    groups = [{"all_of": ["sensitive_data"], "thresholds": [EMPLOYEES_250]}]
    assert eval_applicability(app(any_of_groups=groups), {"data_collection"}, {}) == (FALSE, [])
    assert eval_applicability(app(any_of_groups=groups), {"data_collection", "sensitive_data"}, {}) == (UNKNOWN, ["employee_count"])
    assert eval_applicability(app(any_of_groups=groups), {"data_collection", "sensitive_data"}, {"employee_count": 250}) == (TRUE, [])


def test_top_level_thresholds_are_anded_with_the_groups():
    rules = app(any_of_groups=[{"thresholds": [EMPLOYEES_250]}], thresholds=[USERS_100])
    triggers = {"data_collection"}
    assert eval_applicability(rules, triggers, {}) == (UNKNOWN, ["employee_count", "user_count"])
    assert eval_applicability(rules, triggers, {"user_count": 150}) == (UNKNOWN, ["employee_count"])  # decided part not listed
    assert eval_applicability(rules, triggers, {"employee_count": 300}) == (UNKNOWN, ["user_count"])
    assert eval_applicability(rules, triggers, {"user_count": 50}) == (FALSE, [])  # false wins over unknown
    assert eval_applicability(rules, triggers, {"employee_count": 10}) == (FALSE, [])
    assert eval_applicability(rules, triggers, {"user_count": 150, "employee_count": 300}) == (TRUE, [])


def test_missing_metrics_are_sorted_whatever_the_declared_order():
    rules = app(thresholds=[USERS_100, EMPLOYEES_250])
    assert eval_applicability(rules, {"data_collection"}, {}) == (UNKNOWN, ["employee_count", "user_count"])


# End to end in a compiled workspace -------------------------------------------------------------------


@pytest.fixture
def grouped(mini):
    mini.source("test.law.2020", "EEA")
    mini.principle(
        "priv.grouped",
        ["EEA"],
        [{"source_id": "test.law.2020"}],
        any_of_groups=[{"all_of": ["sensitive_data"]}, {"thresholds": [EMPLOYEES_250]}],
        thresholds=[USERS_100],
    )
    return mini.compiled()


def test_an_unknown_group_puts_the_principle_in_unknown_threshold_principles(grouped):
    result = run(grouped, context("DE", metrics={"user_count": 150}))
    assert result["matched_principles"] == []
    assert result["unknown_threshold_principles"] == [{"principle_id": "priv.grouped", "missing_metrics": ["employee_count"]}]
    assert result["needs_more_information"] is True


def test_a_group_that_holds_on_triggers_needs_no_metric(grouped):
    result = run(grouped, context("DE", triggers=["data_collection", "sensitive_data"], metrics={"user_count": 150}))
    assert result["matched_principles"] == ["priv.grouped"]
    assert result["unknown_threshold_principles"] == []


def test_a_false_part_excludes_the_principle(grouped):
    for metrics in ({"user_count": 150, "employee_count": 10}, {"user_count": 5}):
        result = run(grouped, context("DE", metrics=metrics))
        assert result["matched_principles"] == [] and result["unknown_threshold_principles"] == [], metrics


def test_groups_no_longer_replace_the_conditions(grouped):
    # Before 0.1 groups were an alternative to the conditions. Now the conditions always apply.
    result = run(grouped, context("DE", triggers=["sensitive_data"], metrics={"user_count": 150, "employee_count": 300}))
    assert result["matched_principles"] == [] and result["unknown_threshold_principles"] == []


# Compiler checks --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("threshold", "message"),
    [
        ({"metric": "no_such_metric", "op": "gte", "value": 1}, "any_of_groups[0].thresholds[0]: Unknown threshold metric 'no_such_metric'"),
        ({"metric": "employee_count", "op": "gte", "value": -1}, "any_of_groups[0].thresholds[0]: Threshold value -1 < metric minimum 0"),
        ({"metric": "employee_count", "op": "gte", "value": float("nan")}, "any_of_groups[0].thresholds[0]: threshold value nan"),
        ({"metric": "employee_count", "op": "gte", "value": float("inf")}, "any_of_groups[0].thresholds[0]: threshold value inf"),
        ({"metric": "employee_count", "op": "about", "value": 1}, "Schema error at applicability.any_of_groups.0.thresholds.0.op"),
    ],
)
def test_group_thresholds_are_checked_like_top_level_ones(mini, threshold, message):
    mini.source("test.law.2020", "EEA")
    mini.principle("priv.grouped", ["EEA"], [{"source_id": "test.law.2020"}], any_of_groups=[{"thresholds": [threshold]}])
    _, errors = mini.compile()
    assert any(message in e for e in errors), errors


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf"), 10**400], ids=["nan", "inf", "-inf", "10**400"])
def test_top_level_threshold_values_must_be_finite(mini, value):
    mini.source("test.law.2020", "EEA")
    mini.principle("priv.limit", ["EEA"], [{"source_id": "test.law.2020"}], thresholds=[{"metric": "employee_count", "op": "gte", "value": value}])
    _, errors = mini.compile()
    assert any("applicability.thresholds[0]: threshold value" in e and "is not a finite number" in e for e in errors), errors


def test_a_group_with_unknown_triggers_is_refused(mini):
    mini.source("test.law.2020", "EEA")
    mini.principle("priv.grouped", ["EEA"], [{"source_id": "test.law.2020"}], any_of_groups=[{"all_of": ["no_such_trigger"]}])
    _, errors = mini.compile()
    assert any("Unknown trigger in applicability: 'no_such_trigger'" in e for e in errors), errors


# Identity ---------------------------------------------------------------------------------------------


def _uuid(doc):
    return compute_uuidv5("principle", canonicalize_principle(doc, {}, {}))


def test_group_thresholds_are_canonicalized_set_order_invariantly(mini):
    mini.source("test.law.2020", "EEA")
    doc = mini.principle(
        "priv.grouped",
        ["EEA"],
        [{"source_id": "test.law.2020"}],
        any_of_groups=[{"all_of": ["sensitive_data"]}, {"any_of": ["model_testing", "export_sale"], "thresholds": [EMPLOYEES_250, USERS_100]}],
    )
    reordered = copy.deepcopy(doc)
    reordered["applicability"]["any_of_groups"].reverse()
    reordered["applicability"]["any_of_groups"][0]["thresholds"].reverse()
    reordered["applicability"]["any_of_groups"][0]["any_of"].reverse()
    assert _uuid(reordered) == _uuid(doc)

    changed = copy.deepcopy(doc)
    changed["applicability"]["any_of_groups"][1]["thresholds"][0]["value"] = 251
    assert _uuid(changed) != _uuid(doc)
    dropped = copy.deepcopy(doc)
    dropped["applicability"]["any_of_groups"][1].pop("thresholds")
    assert _uuid(dropped) != _uuid(doc)


def test_a_group_without_thresholds_canonicalizes_as_before():
    group = {"none_of": ["b_trigger", "a_trigger"], "all_of": ["c_trigger"]}
    assert (
        canonicalize_condition_group(group) == canonicalize_condition_block(group) == {"all_of": ["c_trigger"], "none_of": ["a_trigger", "b_trigger"]}
    )
