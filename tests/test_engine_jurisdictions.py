"""Subdivision roll-up: an ISO 3166-2 code rolls up to its country and from there to the country's blocs."""

from __future__ import annotations

import pytest

from open_lgrc.jurisdictions import expand_jurisdictions, jurisdiction_covered_by_source, jurisdiction_matches, normalize_alias, parent_country
from test_engine_workspace import HIERARCHY, MiniWorkspace, context, run


@pytest.fixture
def mini(tmp_path):
    return MiniWorkspace(tmp_path)


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("DE-BY", {"DE-BY", "DE", "EU", "EEA", "GLOBAL"}),
        ("NO-03", {"NO-03", "NO", "EEA", "GLOBAL"}),
        ("GB-SCT", {"GB-SCT", "GB", "GLOBAL"}),
        ("US-CA", {"US-CA", "US", "GLOBAL"}),
        ("JP-13", {"JP-13", "JP", "GLOBAL"}),
        ("US", {"US", "GLOBAL"}),
        ("DE", {"DE", "EU", "EEA", "GLOBAL"}),
        ("EU", {"EU", "EEA", "GLOBAL"}),
    ],
)
def test_codes_expand_upward_only(code, expected):
    assert expand_jurisdictions([code], HIERARCHY) == expected


def test_the_roll_up_does_not_depend_on_federal_prefixes():
    hierarchy = {**HIERARCHY, "federal_prefixes": []}
    assert expand_jurisdictions(["US-CA"], hierarchy) == {"US-CA", "US", "GLOBAL"}
    assert expand_jurisdictions(["DE-BY"], hierarchy) == {"DE-BY", "DE", "EU", "EEA", "GLOBAL"}


def test_parent_country_and_aliases():
    assert parent_country("DE-BY") == "DE" and parent_country("ES-A") == "ES"
    assert parent_country("DE") is None and parent_country("EEA") is None and parent_country("DE-") is None
    assert normalize_alias("UK", HIERARCHY["aliases"]) == "GB"
    assert normalize_alias("UK-SCT", HIERARCHY["aliases"]) == "GB-SCT"
    assert normalize_alias("EL-I", HIERARCHY["aliases"]) == "GR-I"
    assert normalize_alias("GB-SCT", HIERARCHY["aliases"]) == "GB-SCT"


@pytest.mark.parametrize(
    ("rule", "code", "matches"),
    [
        (["EU"], "DE-BY", True),
        (["EEA"], "NO-03", True),
        (["GB"], "GB-SCT", True),
        (["US"], "US-CA", True),
        (["US-CA"], "US-CA", True),
        (["US-CA"], "US", False),  # a whole country does not match a rule for one of its subdivisions
        (["US-CA"], "US-NY", False),
        (["DE-BY"], "DE", False),
        (["EU"], "NO-03", False),
        (["GLOBAL"], "JP-13", True),
    ],
)
def test_matching_follows_the_roll_up(rule, code, matches):
    assert jurisdiction_matches(rule, [code], HIERARCHY) is matches


def test_a_national_or_bloc_source_covers_a_principle_scoped_to_a_subdivision():
    assert jurisdiction_covered_by_source("DE-BY", {"EEA"}, HIERARCHY)
    assert jurisdiction_covered_by_source("GB-SCT", {"GB"}, HIERARCHY)
    assert not jurisdiction_covered_by_source("GB", {"GB-SCT"}, HIERARCHY)


@pytest.fixture
def scoped(mini):
    mini.source("test.eu-law.2020", "EEA")
    mini.source("test.gb-law.2021", "GB")
    mini.source("test.ca-law.2020", "US-CA")
    mini.principle("priv.eu-rule", ["EU"], [{"source_id": "test.eu-law.2020"}])
    mini.principle("priv.gb-rule", ["GB"], [{"source_id": "test.gb-law.2021"}])
    mini.principle("priv.ca-rule", ["US-CA"], [{"source_id": "test.ca-law.2020"}])
    return mini.compiled()


def uncovered(result, code):
    return (
        f"No principle in this graph is scoped to {code}; an empty result for {code} does not mean there are no obligations there"
        in (result["jurisdiction_notices"])
    )


def test_a_de_by_context_matches_an_eu_principle_and_gets_no_coverage_notice(scoped):
    result = run(scoped, context("DE-BY"))
    assert result["matched_principles"] == ["priv.eu-rule"]
    assert [c["source_id"] for c in result["citations"]] == ["test.eu-law.2020"]
    assert not uncovered(result, "DE-BY")


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("DE", ["priv.eu-rule"]),
        ("DE-BY", ["priv.eu-rule"]),
        ("FR-75", ["priv.eu-rule"]),
        ("GB-SCT", ["priv.gb-rule"]),
        ("US-CA", ["priv.ca-rule"]),
        ("US", []),
        ("US-NY", []),
        ("NO", []),
        ("NO-03", []),
        ("JP-13", []),
    ],
)
def test_the_coverage_notice_agrees_with_matching(scoped, code, expected):
    result = run(scoped, context(code))
    assert result["matched_principles"] == expected
    assert uncovered(result, code) is (not expected)


def test_a_subdivision_alias_is_read_as_its_iso_code(scoped):
    result = run(scoped, context("UK-SCT"))
    assert result["matched_principles"] == ["priv.gb-rule"]
    assert "context.jurisdictions: 'UK-SCT' was read as 'GB-SCT' (ISO 3166-2)" in result["jurisdiction_notices"]
    plain = run(scoped, context("UK"))
    assert "context.jurisdictions: 'UK' was read as 'GB' (ISO 3166-1)" in plain["jurisdiction_notices"]


def test_a_subdivision_in_a_data_flow_rolls_up_for_transfer_scope(mini):
    mini.source("test.eu-law.2020", "EEA")
    mini.principle("priv.transfer", ["EEA"], [{"source_id": "test.eu-law.2020"}], transfer_scope="cross_border_outbound")
    graph = mini.compiled()
    assert run(graph, context("DE-BY", data_flows=[{"from": "DE-BY", "to": "US"}]))["matched_principles"] == ["priv.transfer"]
    assert run(graph, context("DE-BY", data_flows=[{"from": "US", "to": "DE-BY"}]))["matched_principles"] == []


# Compiler callers -------------------------------------------------------------------------------------


def test_a_principle_scoped_to_a_subdivision_can_rest_on_national_law(mini):
    mini.source("test.de-law.2020", "DE")
    mini.principle("priv.bavaria", ["DE-BY"], [{"source_id": "test.de-law.2020"}])
    graph = mini.compiled()
    assert run(graph, context("DE-BY"))["matched_principles"] == ["priv.bavaria"]
    assert run(graph, context("DE"))["matched_principles"] == []


def test_records_must_not_use_an_alias_as_the_country_of_a_subdivision(mini):
    mini.source("test.gb-law.2021", "GB")
    mini.principle("priv.scotland", ["UK-SCT"], [{"source_id": "test.gb-law.2021"}])
    _, errors = mini.compile()
    assert any("Jurisdiction code 'UK-SCT' is an alias; use the ISO 3166-2 code 'GB-SCT'" in e for e in errors), errors


def test_an_overlay_nexus_may_name_a_subdivision_of_an_active_jurisdiction(mini):
    mini.source("test.eu-law.2020", "EEA")
    mini.principle("priv.eu-rule", ["EU"], [{"source_id": "test.eu-law.2020"}])
    mini.overlay("org.yaml", ["DE", "IL"], jurisdiction_nexus={"corporate_establishment": ["IL"], "compute_regions": ["DE-BY"]})
    mini.compiled()
    mini.overlay("org.yaml", ["DE", "IL"], jurisdiction_nexus={"compute_regions": ["FR-75"]})
    _, errors = mini.compile()
    assert any("jurisdiction_nexus.compute_regions contains 'FR-75' not present in active_jurisdictions" in e for e in errors), errors
