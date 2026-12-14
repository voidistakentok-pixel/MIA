"""Event intelligence: classification, entity resolution, graph and event-study arithmetic.

All inputs are synthetic. These tests check logic, not market behaviour.
"""

import uuid

import numpy as np
import pytest

from mia.events.classify import CLASSIFICATIONS, classify
from mia.events.entities import EntityIndex, normalise_name
from mia.events.graph import build_graph
from mia.events.study import MIN_EVENTS, _summary, _window_changes

APPLE = uuid.UUID(int=1)
MSFT = uuid.UUID(int=2)
XYZ_A = uuid.UUID(int=3)
XYZ_B = uuid.UUID(int=4)


def test_every_classification_is_a_hypothesis_not_a_direction():
    for event_type in CLASSIFICATIONS:
        out = classify(event_type)
        assert out["direction"] == "not_assigned"
        assert out["category"] != "unclassified"
        assert isinstance(out["channels"], list)


def test_unknown_event_type_is_unclassified_not_guessed():
    out = classify("something_new")
    assert out["category"] == "unclassified"
    assert out["channels"] == []
    assert out["direction"] == "not_assigned"


def test_normalise_name_drops_legal_forms_and_punctuation():
    assert normalise_name("Apple Inc.") == "APPLE"
    assert normalise_name("Alphabet, Inc. (Class A)") == "ALPHABET CLASS A"
    assert normalise_name("   ") == ""


@pytest.fixture
def index():
    return EntityIndex.build(
        assets=[
            (APPLE, "AAPL", "Apple Inc."),
            (MSFT, "MSFT", "Microsoft Corporation"),
            (XYZ_A, "XYZ", "X Corp"),
            (XYZ_B, "XYZ", "X Holdings"),
        ],
        identifiers=[(APPLE, "cik", "0000320193")],
    )


def test_identifier_resolves_first(index):
    res = index.resolve("0000320193")
    assert res.status == "resolved"
    assert res.asset_id == APPLE
    assert res.match == "identifier"


def test_unique_ticker_resolves(index):
    res = index.resolve("msft")
    assert (res.status, res.asset_id, res.match) == ("resolved", MSFT, "ticker")


def test_name_resolves_after_normalisation(index):
    res = index.resolve("Apple")
    assert (res.status, res.asset_id, res.match) == ("resolved", APPLE, "name")


def test_ambiguous_ticker_returns_all_candidates_and_no_asset(index):
    res = index.resolve("XYZ")
    assert res.status == "ambiguous"
    assert res.asset_id is None
    assert {c.asset_id for c in res.candidates} == {XYZ_A, XYZ_B}


def test_unknown_or_blank_query_is_unresolved(index):
    assert index.resolve("NOSUCH").status == "unresolved"
    assert index.resolve("   ").status == "unresolved"


def test_identifier_for_unknown_asset_is_ignored():
    idx = EntityIndex.build(
        assets=[(APPLE, "AAPL", "Apple Inc.")],
        identifiers=[(uuid.UUID(int=99), "cik", "0000999999")],
    )
    assert idx.resolve("0000999999").status == "unresolved"


def test_graph_links_event_type_category_channel_source_and_asset():
    events = [
        {
            "id": "e1",
            "title": "FOMC meeting",
            "event_type": "fomc_meeting",
            "source_code": "FED",
            "asset_id": None,
            "cik": None,
            "classification": classify("fomc_meeting"),
        },
        {
            "id": "e2",
            "title": "Earnings",
            "event_type": "earnings_release",
            "source_code": "SEC",
            "asset_id": None,
            "cik": "0000320193",
            "classification": classify("earnings_release"),
        },
        {
            "id": "e3",
            "title": "Earnings 2",
            "event_type": "earnings_release",
            "source_code": "SEC",
            "asset_id": str(APPLE),
            "cik": None,
            "classification": classify("earnings_release"),
        },
    ]
    graph = build_graph(events)
    kinds = [e["kind"] for e in graph["edges"]]
    assert "candidate_channel" in kinds
    assert "about_asset" in kinds and "about_cik" in kinds
    assert graph["counts"]["event"] == 3
    assert graph["counts"]["events"] == 3
    ids = {n["id"] for n in graph["nodes"]}
    assert f"asset:{APPLE}" in ids
    assert "channel:rates" in ids
    assert "hypotheses" in graph["note"]


def test_graph_on_no_events_is_empty():
    graph = build_graph([])
    assert graph["nodes"] == [] and graph["edges"] == []
    assert graph["counts"]["events"] == 0


def test_window_change_uses_last_obs_before_event_to_last_obs_within_horizon():
    days = np.arange(0, 100, dtype=np.int64)
    vals = days.astype(float)  # value equals ordinal, so change equals day span
    out = _window_changes(days, vals, np.array([50]), horizon=5, stale=7)
    # base = last obs <= 49, end = last obs <= 55
    assert out[0] == pytest.approx(6.0)


def test_window_is_nan_when_base_is_stale():
    # Observations stop at 40 and resume at 52: the base (49) is stale, the end (55) is not.
    days = np.concatenate([np.arange(0, 41), np.arange(52, 101)]).astype(np.int64)
    vals = days.astype(float)
    stale = _window_changes(days, vals, np.array([50]), horizon=5, stale=7)
    assert np.isnan(stale[0])
    loose = _window_changes(days, vals, np.array([50]), horizon=5, stale=10)
    assert np.isfinite(loose[0])


def test_window_is_nan_without_history_before_the_event():
    days = np.arange(10, 40, dtype=np.int64)
    out = _window_changes(days, days.astype(float), np.array([5]), horizon=3, stale=7)
    assert np.isnan(out[0])


def test_summary_reports_insufficient_events_without_hiding_numbers():
    event = np.array([0.2, 0.3, np.nan, 0.1])
    baseline = np.linspace(-0.1, 0.1, 40)
    out = _summary(event, baseline)
    assert out["events_usable"] == 3
    assert out["sufficient"] is False
    assert out["mean_event_change"] == pytest.approx(0.2)
    assert out["share_event_positive"] == pytest.approx(1.0)
    assert out["difference"] is not None


def test_summary_sufficient_with_enough_events():
    rng = np.random.default_rng(0)
    event = rng.normal(0.5, 0.1, MIN_EVENTS + 5)
    baseline = rng.normal(0.0, 0.1, 200)
    out = _summary(event, baseline)
    assert out["sufficient"] is True
    assert out["t_stat"] > 0
    assert 0 <= out["p_value"] <= 1


def test_summary_with_no_usable_windows_returns_nulls():
    out = _summary(np.array([np.nan]), np.array([np.nan]))
    assert out["events_usable"] == 0
    assert out["mean_event_change"] is None
    assert out["t_stat"] is None
