"""Agent roster, routing, validation and synthesis on hand-built evidence. No database needed."""

from __future__ import annotations

import pytest

from mia.agents.base import Agent, AgentSpec, execute
from mia.agents.classifier import classify
from mia.agents.evidence import EvidenceStore, EvidenceView
from mia.agents.memory import tokens
from mia.agents.retrieval import LOADERS
from mia.agents.roster import AGENTS, ROSTER
from mia.agents.schemas import EVIDENCE_KINDS, AnalysisOutput, Claim, EvidenceItem, make_item
from mia.agents.synthesis import DISCLAIMER, contradictions, synthesise
from mia.agents.validation import review, validate_claims


def _store(*items: EvidenceItem) -> EvidenceStore:
    store = EvidenceStore()
    by_kind: dict[str, list[EvidenceItem]] = {}
    for item in items:
        by_kind.setdefault(item.kind, []).append(item)
    for kind, group in by_kind.items():
        store.add(kind, group, [])
    return store


def _price(change: float = 1.2) -> EvidenceItem:
    return make_item(
        "price_bar",
        "SPY:2024-01-02",
        source="test",
        summary=f"SPY close 470.25, change {change:.2f}",
        values={"change": change},
    )


def _claim(**overrides) -> Claim:
    base = dict(
        text="SPY rose by 1.20 on the day.",
        subject="SPY",
        direction="up",
        evidence_keys=["price_bar:SPY:2024-01-02"],
        confidence="exploratory",
        uncertainty="One session is a single observation.",
    )
    base.update(overrides)
    return Claim(**base)


class _Fake(Agent):
    spec = AgentSpec(
        code="fake",
        name="Fake",
        responsibility="test double",
        data_access=("price_bar",),
        primary=("price_bar",),
        max_claims=8,
    )

    def __init__(self, fn, max_evidence: int = 60) -> None:
        self._fn = fn
        self.spec = AgentSpec(
            code=self.spec.code,
            name=self.spec.name,
            responsibility=self.spec.responsibility,
            data_access=self.spec.data_access,
            primary=self.spec.primary,
            max_claims=self.spec.max_claims,
            max_evidence=max_evidence,
        )

    def analyse(self, view: EvidenceView) -> AnalysisOutput:
        return self._fn(view)


# Routing


def test_macro_question_routes_to_macro_and_always_ends_with_validation():
    plan = classify("What is the inflation trend in CPI?")
    assert "macro" in plan.topics
    assert "macro_researcher" in plan.agents
    assert "risk_researcher" in plan.agents
    assert plan.agents[-1] == "independent_validation"


def test_latest_economic_data_routes_to_macro():
    plan = classify("What changed in the latest economic data?")
    assert "macro" in plan.topics
    assert "macro_researcher" in plan.agents


def test_industries_question_routes_to_market_and_relationship():
    plan = classify("Which industries have strong relationships with rate changes?")
    assert "market" in plan.topics
    assert "relationship" in plan.topics


def test_historical_analog_question_routes_to_analogs():
    plan = classify("What historical market conditions resemble the current environment?")
    assert "analogs" in plan.topics
    assert "market_historian" in plan.agents


def test_evidence_and_alternative_explanation_questions_route_to_explanations():
    plan = classify("What evidence supports this finding and what alternative explanations exist?")
    assert "explanations" in plan.topics
    assert "risk_researcher" in plan.agents
    assert plan.agents[-1] == "independent_validation"


def test_question_without_keywords_uses_general_roster():
    plan = classify("Tell me something useful")
    assert plan.topics == ("general",)
    assert "market_historian" in plan.agents
    assert "general" in plan.reasons


# Validation


def test_accepted_claim_with_matching_numbers_and_sign():
    result = review(_claim(), _store(_price(1.2)))
    assert result.verdict == "accepted"
    assert result.reasons == []


def test_unknown_evidence_key_is_rejected():
    result = review(_claim(evidence_keys=["price_bar:NOPE"]), _store(_price()))
    assert result.verdict == "rejected"
    assert "not in the store" in result.reasons[0]


def test_number_absent_from_cited_evidence_is_rejected():
    result = review(_claim(text="SPY closed at 999.99 today."), _store(_price()))
    assert result.verdict == "rejected"
    assert "999.99" in result.reasons[0]


def test_direction_contradicting_signed_value_is_rejected():
    result = review(_claim(text="SPY fell by 1.20 today.", direction="down"), _store(_price(1.2)))
    assert result.verdict == "rejected"
    assert "contradicts" in result.reasons[0]


def test_flat_direction_needs_a_zero_change():
    result = review(_claim(text="SPY was flat on the day.", direction="flat"), _store(_price(1.2)))
    assert result.verdict == "rejected"


def test_trade_language_is_rejected():
    claim = _claim(text="Investors should buy SPY on the dip today.", direction="none")
    assert review(claim, _store(_price())).verdict == "rejected"


def test_trade_language_in_uncertainty_is_rejected():
    claim = _claim(uncertainty="Consider a stop-loss below the open.")
    assert review(claim, _store(_price())).verdict == "rejected"


def test_established_claim_on_failed_forecast_is_downgraded():
    forecast = make_item(
        "forecast_evaluation",
        "gdp-1",
        source="test",
        summary="GDP model skill 0.10",
        values={"status": "failed", "skill": 0.1},
    )
    claim = _claim(
        text="The GDP model shows skill of 0.10.",
        evidence_keys=[forecast.key],
        confidence="established",
    )
    result = review(claim, _store(forecast))
    assert result.verdict == "accepted"
    assert result.claim.confidence == "exploratory"
    assert "not passed" in result.reasons[0]


def test_established_claim_on_regime_output_is_downgraded_to_non_fact():
    regime = make_item(
        "market_regime",
        "2024-01-02",
        source="test",
        summary="regime label 2",
        values={"label": "calm"},
    )
    claim = _claim(
        text="The market was in regime 2 on that date.",
        direction="none",
        evidence_keys=[regime.key],
        confidence="established",
    )
    result = review(claim, _store(regime))
    assert result.claim.confidence == "exploratory"
    assert "not a fact" in result.reasons[0]


def test_independent_validation_states_gate_status_without_template_leaks():
    """Regression: gate notes were built from a string missing its f-prefix, so the raw
    '{item.key}' template reached the claim text."""
    from mia.agents.roster import IndependentValidation

    forecast = make_item(
        "forecast_evaluation",
        "oil_rvol_5d:ewma",
        source="test",
        summary="oil model skill 0.02",
        values={"status": "failed", "is_benchmark": False, "skill": 0.02},
    )
    store = _store(forecast)
    agent = IndependentValidation()
    view = EvidenceView(agent.spec.data_access, store, 60)
    output = agent.analyse(view)

    gate_claims = [c for c in output.claims if "Independent gate check" in c.text]
    assert gate_claims, "the failed forecast must produce a gate claim"
    text = gate_claims[0].text
    assert "{" not in text and "}" not in text
    assert forecast.key in text
    assert "does not pass" in text
    assert "failed" in text


def test_validate_claims_returns_one_review_per_claim():
    reviews = validate_claims(
        [_claim(), _claim(text="SPY fell by 1.20 today.", direction="down")],
        _store(_price()),
    )
    assert [r.verdict for r in reviews] == ["accepted", "rejected"]


# The execute wrapper


def test_claim_citing_unread_evidence_is_dropped():
    # max_evidence=1 means the view returns only the first price bar, so the second is never read.
    read = _price(1.2)
    unread = make_item(
        "price_bar",
        "QQQ:2024-01-02",
        source="test",
        summary="QQQ change 0.50",
        values={"change": 0.5},
    )
    store = _store(read, unread)

    def analyse(view):
        view.items("price_bar")
        return AnalysisOutput(
            claims=[_claim(evidence_keys=[unread.key], text="QQQ rose by 0.50 on the day.")]
        )

    result = execute(_Fake(analyse, max_evidence=1), store, round_no=1)
    assert result.claims == []
    assert result.evidence_used == [read.key]
    assert any("unread evidence" in line for line in result.log)


def test_claim_cap_is_enforced():
    def analyse(view):
        view.items("price_bar")
        return AnalysisOutput(claims=[_claim() for _ in range(12)])

    result = execute(_Fake(analyse), _store(_price()), round_no=1)
    assert len(result.claims) == 8
    assert result.claims[0].claim_id == "fake-r1-1"
    assert any("claim cap" in line for line in result.log)


def test_agent_exception_is_recorded_as_failed_not_raised():
    def analyse(view):
        raise RuntimeError("boom")

    result = execute(_Fake(analyse), _store(_price()), round_no=1)
    assert result.status == "failed"
    assert result.error is not None and result.error.startswith("RuntimeError")


def test_no_claims_with_gaps_is_blocked():
    def analyse(view):
        return AnalysisOutput(gaps=["price_bar: no rows for this window"])

    result = execute(_Fake(analyse), _store(_price()), round_no=1)
    assert result.status == "blocked"
    assert result.gaps == ["price_bar: no rows for this window"]


# Evidence access


def test_view_refuses_kinds_outside_data_access():
    view = EvidenceView(("price_bar",), _store(_price()), max_items=10)
    with pytest.raises(PermissionError):
        view.items("futures_position")


def test_request_rejects_unknown_kind():
    view = EvidenceView(("price_bar",), _store(_price()), max_items=10)
    with pytest.raises(ValueError):
        view.request("not_a_kind", "reason")


# Roster consistency


def test_roster_codes_are_unique_and_complete():
    codes = [agent.spec.code for agent in ROSTER]
    assert len(codes) == len(set(codes)) == 15
    assert set(AGENTS) == set(codes)


def test_every_agent_only_names_known_kinds():
    for agent in ROSTER:
        spec = agent.spec
        assert set(spec.data_access) <= set(EVIDENCE_KINDS), spec.code
        assert set(spec.primary) <= set(spec.data_access), spec.code
        assert spec.max_evidence > 0 and spec.max_claims > 0, spec.code


def test_every_evidence_kind_has_a_loader():
    assert set(EVIDENCE_KINDS) <= set(LOADERS)


# Synthesis and memory


def test_contradiction_is_found_when_opposite_directions_share_a_key():
    up = _claim(claim_id="a-1", direction="up")
    down = _claim(claim_id="b-1", direction="down", text="SPY fell by 1.20 on the day.")
    found = contradictions([up, down])
    assert found == [{"evidence_key": "price_bar:SPY:2024-01-02", "up": ["a-1"], "down": ["b-1"]}]


def test_no_contradiction_without_shared_key():
    up = _claim(claim_id="a-1", direction="up", evidence_keys=["price_bar:A:1"])
    down = _claim(claim_id="b-1", direction="down", evidence_keys=["price_bar:B:1"])
    assert contradictions([up, down]) == []


def test_synthesis_states_disclaimer_and_no_finding_when_nothing_accepted():
    question = "What is the inflation trend?"
    text = synthesise(question, classify(question), [], []).answer
    assert "No claim passed validation" in text
    assert text.rstrip().endswith(DISCLAIMER)


def test_memory_tokens_drop_short_and_stop_words():
    found = tokens("What did the FOMC say about rates?")
    assert {"fomc", "rates", "did"} <= found
    assert "about" not in found and "what" not in found
