"""Jurisdiction-relevant grounding: a principle is checked and cited against the sources of the codes that matched it."""

from __future__ import annotations

import copy

import pytest

from test_engine_workspace import MiniWorkspace, context, run

EEA_LAW, GB_LAW = "test.eea-law.2018", "test.gb-law.2021"


@pytest.fixture
def mini(tmp_path):
    return MiniWorkspace(tmp_path)


@pytest.fixture
def two_laws(mini):
    """A principle scoped to [EEA, GB], grounded in one EEA law and one GB law."""
    mini.source(EEA_LAW, "EEA", effective_from="2018-05-25")
    mini.source(GB_LAW, "GB", effective_from="2021-01-01")
    mini.principle("priv.minimize", ["EEA", "GB"], [{"source_id": EEA_LAW}, {"source_id": GB_LAW}])
    return mini.compiled()


def cited(result):
    return [(c["principle_id"], c["source_id"]) for c in result["citations"]]


def test_a_de_only_context_cites_only_the_eea_source(two_laws):
    result = run(two_laws, context("DE"))
    assert result["matched_principles"] == ["priv.minimize"]
    assert cited(result) == [("priv.minimize", EEA_LAW)]
    assert result["sources_used"] == [EEA_LAW]


def test_a_gb_only_context_cites_only_the_gb_source(two_laws):
    result = run(two_laws, context("GB"))
    assert result["matched_principles"] == ["priv.minimize"]
    assert cited(result) == [("priv.minimize", GB_LAW)]
    assert result["sources_used"] == [GB_LAW]


def test_a_context_in_both_cites_both(two_laws):
    result = run(two_laws, context("DE", "GB"))
    assert cited(result) == [("priv.minimize", EEA_LAW), ("priv.minimize", GB_LAW)]


def test_a_repealed_gb_source_ends_the_principle_in_gb_only(two_laws):
    repealed = copy.deepcopy(two_laws)
    repealed["sources"][GB_LAW]["status"] = "repealed"
    assert run(repealed, context("GB"))["matched_principles"] == []
    assert run(repealed, context("GB"))["upcoming_principles"] == []
    # The EEA source is still in force, but it is not relevant in GB. In Germany nothing changes.
    assert run(repealed, context("DE"))["matched_principles"] == ["priv.minimize"]
    assert cited(run(repealed, context("DE", "GB"))) == [("priv.minimize", EEA_LAW), ("priv.minimize", GB_LAW)]


def test_a_gb_source_past_its_sunset_date_ends_the_principle_in_gb_only(mini):
    mini.source(EEA_LAW, "EEA", effective_from="2018-05-25")
    mini.source(GB_LAW, "GB", effective_from="2021-01-01", sunset_date="2025-12-31")
    mini.principle("priv.minimize", ["EEA", "GB"], [{"source_id": EEA_LAW}, {"source_id": GB_LAW}])
    graph = mini.compiled()
    assert run(graph, context("GB"))["matched_principles"] == []
    assert run(graph, context("GB", as_of="2025-12-31"))["matched_principles"] == ["priv.minimize"]
    assert run(graph, context("DE"))["matched_principles"] == ["priv.minimize"]


def test_mandating_sources_decide_and_others_count_only_without_them(mini):
    mini.source(EEA_LAW, "EEA", effective_from="2018-05-25")
    mini.source("test.gb-guidance.2020", "GB", type="guidance", authority_level="persuasive", effective_from="2020-01-01")
    mini.principle(
        "priv.minimize",
        ["EEA", "GB"],
        [{"source_id": EEA_LAW}, {"source_id": "test.gb-guidance.2020", "relation": "interprets"}],
    )
    graph = mini.compiled()
    # In GB no mandating source is relevant, so the relevant interpreting source decides and is cited.
    result = run(graph, context("GB"))
    assert result["matched_principles"] == ["priv.minimize"]
    assert cited(result) == [("priv.minimize", "test.gb-guidance.2020")]
    withdrawn = copy.deepcopy(graph)
    withdrawn["sources"]["test.gb-guidance.2020"]["status"] = "repealed"
    assert run(withdrawn, context("GB"))["matched_principles"] == []
    # In Germany the mandating EEA source decides; the GB guidance is neither checked nor cited.
    assert run(withdrawn, context("DE"))["matched_principles"] == ["priv.minimize"]
    assert cited(run(withdrawn, context("DE"))) == [("priv.minimize", EEA_LAW)]


@pytest.mark.parametrize(("relation", "authority", "relevant"), [("implements", "standard", True), ("recommends", "best_practice", True)])
def test_voluntary_frameworks_are_cited_whatever_their_country(mini, relation, authority, relevant):
    mini.source(EEA_LAW, "EEA", effective_from="2018-05-25")
    mini.source("test.us-framework.2020", "US", type="standard", authority_level=authority)
    mini.principle("priv.minimize", ["EEA"], [{"source_id": EEA_LAW}, {"source_id": "test.us-framework.2020", "relation": relation}])
    result = run(mini.compiled(), context("DE"))
    assert (("priv.minimize", "test.us-framework.2020") in cited(result)) is relevant


def test_a_foreign_source_that_is_not_a_voluntary_framework_is_not_cited(mini):
    mini.source(EEA_LAW, "EEA", effective_from="2018-05-25")
    mini.source("test.us-guidance.2020", "US", type="guidance", authority_level="persuasive")
    mini.principle("priv.minimize", ["EEA"], [{"source_id": EEA_LAW}, {"source_id": "test.us-guidance.2020", "relation": "implements"}])
    assert cited(run(mini.compiled(), context("DE"))) == [("priv.minimize", EEA_LAW)]


def test_a_global_source_is_relevant_everywhere(mini):
    mini.source(EEA_LAW, "EEA", effective_from="2018-05-25")
    mini.source("test.global-treaty.2020", "GLOBAL", authority_level="persuasive", type="guidance")
    mini.principle("priv.minimize", ["EEA"], [{"source_id": EEA_LAW}, {"source_id": "test.global-treaty.2020", "relation": "interprets"}])
    assert cited(run(mini.compiled(), context("NO"))) == [("priv.minimize", EEA_LAW), ("priv.minimize", "test.global-treaty.2020")]


def test_without_a_relevant_source_all_sources_are_used_with_a_notice(two_laws):
    # The compiler would refuse this grounding; the engine must still fail closed on such a graph.
    moved = copy.deepcopy(two_laws)
    moved["sources"][GB_LAW]["jurisdiction"] = "JP"
    result = run(moved, context("GB"))
    assert result["matched_principles"] == ["priv.minimize"]
    assert cited(result) == [("priv.minimize", EEA_LAW), ("priv.minimize", GB_LAW)]
    assert (
        "principle priv.minimize: none of its sources is scoped to GB; its in-force check and citations use all of its sources"
        in result["jurisdiction_notices"]
    )
    # In the fallback the mandating entries still decide: with both repealed, nothing applies.
    for sid in (EEA_LAW, GB_LAW):
        moved["sources"][sid]["status"] = "repealed"
    result = run(moved, context("GB"))
    assert result["matched_principles"] == []
    assert any("none of its sources is scoped to GB" in notice for notice in result["jurisdiction_notices"])


def test_no_notice_when_a_source_is_relevant(two_laws):
    for code in ("DE", "GB", "NO"):
        notices = run(two_laws, context(code))["jurisdiction_notices"]
        assert not any("none of its sources" in notice for notice in notices), code


def test_drift_translation_and_review_warnings_follow_the_cited_sources(two_laws):
    graph = copy.deepcopy(two_laws)
    gb = graph["sources"][GB_LAW]
    gb["_compiled"]["drift_status"] = "drift"
    gb["_compiled"]["has_unofficial_translation"] = True
    gb["watch_feed"]["last_checked"] = "2020-01-01"
    de, uk = run(graph, context("DE")), run(graph, context("GB"))
    assert de["source_drift_warnings"] == de["translation_notices"] == []
    assert not any(GB_LAW in warning for warning in de["review_warnings"])
    assert uk["source_drift_warnings"] == [f"{GB_LAW}: the source watch reported drift; re-verify before relying on it"]
    assert uk["translation_notices"] == [f"{GB_LAW}: an unofficial translation is listed; only the authoritative-language text is legally binding"]
    assert f"source {GB_LAW}: last checked 2020-01-01, check was due on 2020-03-31" in uk["review_warnings"]


def test_specific_nexus_kinds_use_the_codes_of_those_kinds(mini):
    mini.source(EEA_LAW, "EEA", effective_from="2018-05-25")
    mini.source(GB_LAW, "GB", effective_from="2021-01-01")
    mini.principle("priv.minimize", ["EEA", "GB"], [{"source_id": EEA_LAW}, {"source_id": GB_LAW}], required_nexus=["customer_markets"])
    graph = mini.compiled()
    # Established in Germany, selling in GB: the GB market establishes the nexus, so the GB source is cited.
    result = run(graph, context("DE", "GB", jurisdiction_nexus={"corporate_establishment": ["DE"], "customer_markets": ["GB"]}))
    assert cited(result) == [("priv.minimize", GB_LAW)]
    # Undetermined nexus: the context codes that fall under the principle decide what is relevant.
    unknown = run(graph, context("GB", jurisdiction_nexus={"corporate_establishment": ["GB"]}))
    assert unknown["unknown_nexus_principles"] == [{"principle_id": "priv.minimize", "missing_nexus": ["customer_markets"]}]
    repealed = copy.deepcopy(graph)
    repealed["sources"][GB_LAW]["status"] = "repealed"
    assert run(repealed, context("GB", jurisdiction_nexus={"corporate_establishment": ["GB"]}))["unknown_nexus_principles"] == []
