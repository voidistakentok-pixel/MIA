"""The sixteen research agents.

Each agent reads only its declared evidence kinds, states claims that cite keys it read, and says
plainly what it could not cover. Agents are pure functions of the evidence view: they never touch
the database, so they can run in worker threads. Trading or allocation language is not produced
here and would be rejected by the validator if it appeared.
"""

from __future__ import annotations

from typing import ClassVar

from mia.agents.base import Agent, AgentSpec, make_claim
from mia.agents.evidence import EvidenceView
from mia.agents.schemas import (
    SIGNED_FIELDS,
    VALIDATED_STATUS,
    AnalysisOutput,
    Claim,
    Direction,
    EvidenceItem,
    fmt,
)

# Asset families used to decide whether a pair crosses asset classes. Codes are matched by prefix.
FAMILIES: dict[str, tuple[str, ...]] = {
    "oil": ("FRED.DCOILWTICO", "FRED.DCOILBRENTEU"),
    "fx": ("FRED.DTWEXBGS", "FRED.DEXUSEU"),
    "volatility": ("FRED.VIXCLS",),
    "credit": ("FRED.BAMLH0A0", "FRED.BAMLC0A0"),
    "rates": ("UST.", "FRED.DGS", "FRED.DFF"),
    "labour": ("BLS.PAYEMS", "BLS.UNRATE", "FRED.UNRATE"),
    "inflation": ("BLS.CPI", "FRED.CPIAUCSL"),
}


def family_of(code: str | None) -> str:
    if not code:
        return "unknown"
    for family, prefixes in FAMILIES.items():
        if any(code.startswith(p) for p in prefixes):
            return family
    return "other"


def direction_of(value: float | None) -> Direction:
    if value is None:
        return "none"
    if value > 0:
        return "up"
    if value < 0:
        return "down"
    return "flat"


def _items(view: EvidenceView, kind: str, gaps: list[str]) -> list[EvidenceItem]:
    items = view.items(kind)
    if not items:
        gaps.extend(view.gaps(kind) or [f"No {kind.replace('_', ' ')} evidence was available."])
    return items


def _cite(
    view: EvidenceView,
    out: list[Claim],
    *,
    text: str,
    subject: str,
    keys: list[str],
    confidence: str,
    uncertainty: str,
    direction: Direction = "none",
) -> None:
    claim = make_claim(
        view,
        text=text,
        subject=subject[:96],
        direction=direction,
        evidence_keys=keys,
        confidence=confidence,
        uncertainty=uncertainty,
    )
    if claim is not None:
        out.append(claim)


def _summary_claims(
    view: EvidenceView,
    items: list[EvidenceItem],
    out: list[Claim],
    *,
    confidence: str,
    uncertainty: str,
    limit: int = 6,
) -> None:
    """One claim per item, stating the item's own summary. The summary is the only text allowed,
    so every number in the claim already appears in the cited evidence."""
    for item in items[:limit]:
        _cite(
            view,
            out,
            text=item.summary,
            subject=item.key,
            keys=[item.key],
            confidence=confidence,
            uncertainty=uncertainty,
            direction=_signed_direction(item),
        )


def _signed_direction(item: EvidenceItem) -> Direction:
    for field in SIGNED_FIELDS:
        if field in item.values and item.values[field] is not None:
            return direction_of(float(item.values[field]))
    return "none"


def _series_claims(
    view: EvidenceView, items: list[EvidenceItem], out: list[Claim], *, uncertainty: str
) -> None:
    def relative_move(item: EvidenceItem) -> float:
        v = item.values
        if v.get("change") is None or not v.get("previous"):
            return 0.0
        return abs(v["change"] / v["previous"])

    for item in sorted(items, key=relative_move, reverse=True)[:6]:
        v = item.values
        digits = int(v.get("digits", 2))
        text = f"{v['name']} was {fmt(v['value'], digits)} on {v['obs_date']}"
        if v.get("change") is not None:
            text += f", a change of {fmt(v['change'], digits)} from the previous observation"
        _cite(
            view,
            out,
            text=text + ".",
            subject=item.key,
            keys=[item.key],
            confidence="established",
            uncertainty=uncertainty,
            direction=direction_of(v.get("change")),
        )


class MarketHistorian(Agent):
    spec: ClassVar[AgentSpec] = AgentSpec(
        code="market_historian",
        name="Market Historian",
        responsibility=(
            "Describes regime labels, how long the current regime has persisted, and past "
            "windows that resemble the latest price behaviour."
        ),
        data_access=("market_regime", "regime_history", "price_bar", "historical_analog"),
        primary=("market_regime", "regime_history", "historical_analog"),
    )

    def analyse(self, view: EvidenceView) -> AnalysisOutput:
        gaps: list[str] = []
        out: list[Claim] = []
        regimes = _items(view, "market_regime", gaps)
        history = _items(view, "regime_history", gaps)
        uncertainty = "Regime labels are fitted-model outputs and are not out-of-sample validated."
        _summary_claims(
            view, regimes, out, confidence="exploratory", uncertainty=uncertainty, limit=3
        )
        _summary_claims(
            view, history, out, confidence="exploratory", uncertainty=uncertainty, limit=3
        )
        analogs = view.items("historical_analog")
        _summary_claims(
            view,
            analogs,
            out,
            confidence="exploratory",
            uncertainty=(
                "Analogs are past resemblances in one price series. They are not a forecast and "
                "do not show that history repeats."
            ),
            limit=3,
        )
        if regimes and not view.loaded("price_bar"):
            view.request(
                "price_bar", "check whether the current regime label agrees with recent prices"
            )
        elif view.loaded("price_bar"):
            prices = _items(view, "price_bar", gaps)
            _summary_claims(
                view,
                prices,
                out,
                confidence="exploratory",
                uncertainty="A single bar move is context for a regime label, not evidence of one.",
                limit=3,
            )
        return AnalysisOutput(claims=out, gaps=gaps, payload={"regime_models": len(regimes)})


class TechnicalResearcher(Agent):
    spec: ClassVar[AgentSpec] = AgentSpec(
        code="technical_researcher",
        name="Technical Researcher",
        responsibility="Reports the latest raw price bars and their recent changes.",
        data_access=("price_bar", "market_regime"),
        primary=("price_bar",),
    )

    def analyse(self, view: EvidenceView) -> AnalysisOutput:
        gaps: list[str] = []
        out: list[Claim] = []
        bars = _items(view, "price_bar", gaps)
        _summary_claims(
            view,
            bars,
            out,
            confidence="established",
            uncertainty="Raw closes are unadjusted for splits or dividends; read changes with "
            "care.",
        )
        return AnalysisOutput(claims=out, gaps=gaps, payload={"symbols": len(bars)})


class QuantitativeResearcher(Agent):
    spec: ClassVar[AgentSpec] = AgentSpec(
        code="quantitative_researcher",
        name="Quantitative Researcher",
        responsibility="Reports pre-specified pair relationships and their out-of-sample status.",
        data_access=("asset_relationship", "data_quality_check"),
        primary=("asset_relationship",),
    )

    def analyse(self, view: EvidenceView) -> AnalysisOutput:
        gaps: list[str] = []
        out: list[Claim] = []
        rels = [
            i
            for i in _items(view, "asset_relationship", gaps)
            if i.values["relation_kind"] == "pair"
        ]
        if not rels and not gaps:
            gaps.append("The latest relationship run has no pre-specified pair relationships.")
        for item in rels[:6]:
            confirmed = item.values["status"] == VALIDATED_STATUS["asset_relationship"]
            _cite(
                view,
                out,
                text=item.summary,
                subject=item.key,
                keys=[item.key],
                confidence="established" if confirmed else "exploratory",
                uncertainty=(
                    f"Correlation in the stored window does not establish causation; status is "
                    f"{item.values['status']}."
                ),
                direction=direction_of(item.values["correlation"]),
            )
        return AnalysisOutput(
            claims=out,
            gaps=gaps,
            payload={
                "pairs": len(rels),
                "confirmed": sum(
                    1 for r in rels if r.values["status"] == "confirmed_out_of_sample"
                ),
            },
        )


class MacroResearcher(Agent):
    spec: ClassVar[AgentSpec] = AgentSpec(
        code="macro_researcher",
        name="Macro Researcher",
        responsibility="Reports the newest known macro observations and their changes.",
        data_access=("economic_observation", "data_quality_check"),
        primary=("economic_observation",),
    )

    def analyse(self, view: EvidenceView) -> AnalysisOutput:
        gaps: list[str] = []
        out: list[Claim] = []
        series = _items(view, "economic_observation", gaps)
        _series_claims(
            view,
            series,
            out,
            uncertainty="Macro values can be revised; the claim covers the newest known vintage "
            "only.",
        )
        return AnalysisOutput(claims=out, gaps=gaps, payload={"series": len(series)})


class CompanyAnalyst(Agent):
    spec: ClassVar[AgentSpec] = AgentSpec(
        code="company_analyst",
        name="Company Analyst",
        responsibility="Reports what SEC company facts are known and how far they reach.",
        data_access=("company_statement",),
        primary=("company_statement",),
    )

    def analyse(self, view: EvidenceView) -> AnalysisOutput:
        gaps: list[str] = []
        out: list[Claim] = []
        companies = _items(view, "company_statement", gaps)
        _summary_claims(
            view,
            companies,
            out,
            confidence="established",
            uncertainty="Facts reflect filings known at the origin; no valuation or forecast is "
            "implied.",
        )
        return AnalysisOutput(claims=out, gaps=gaps, payload={"companies": len(companies)})


class NewsIntelligence(Agent):
    spec: ClassVar[AgentSpec] = AgentSpec(
        code="news_intelligence",
        name="News Intelligence",
        responsibility="Summarises stored news items known at the origin.",
        data_access=("news_item",),
        primary=("news_item",),
    )

    def analyse(self, view: EvidenceView) -> AnalysisOutput:
        gaps: list[str] = []
        out: list[Claim] = []
        items = _items(view, "news_item", gaps)
        _summary_claims(
            view, items, out, confidence="exploratory", uncertainty="News reports are unverified."
        )
        return AnalysisOutput(claims=out, gaps=gaps)


class GeopoliticalIntelligence(Agent):
    spec: ClassVar[AgentSpec] = AgentSpec(
        code="geopolitical_intelligence",
        name="Geopolitical Intelligence",
        responsibility="Summarises stored geopolitical items known at the origin.",
        data_access=("geopolitical_item",),
        primary=("geopolitical_item",),
    )

    def analyse(self, view: EvidenceView) -> AnalysisOutput:
        gaps: list[str] = []
        out: list[Claim] = []
        items = _items(view, "geopolitical_item", gaps)
        _summary_claims(
            view,
            items,
            out,
            confidence="exploratory",
            uncertainty="Geopolitical items are unverified and carry no market-impact estimate.",
        )
        return AnalysisOutput(claims=out, gaps=gaps)


class CrossAssetResearcher(Agent):
    spec: ClassVar[AgentSpec] = AgentSpec(
        code="cross_asset_researcher",
        name="Cross-Asset Researcher",
        responsibility="Reports pair relationships whose two legs belong to different asset "
        "families.",
        data_access=("asset_relationship", "economic_observation"),
        primary=("asset_relationship",),
    )

    def analyse(self, view: EvidenceView) -> AnalysisOutput:
        gaps: list[str] = []
        out: list[Claim] = []
        rels = _items(view, "asset_relationship", gaps)
        crossing = []
        for item in rels:
            left = family_of(item.values["left_code"])
            right = family_of(item.values["right_code"])
            if left != right and "other" not in (left, right) and "unknown" not in (left, right):
                crossing.append((item, left, right))
        if rels and not crossing:
            gaps.append("No stored relationship links two different asset families.")
        for item, left, right in crossing[:6]:
            confirmed = item.values["status"] == VALIDATED_STATUS["asset_relationship"]
            _cite(
                view,
                out,
                text=f"{item.summary} The legs are {left} and {right}.",
                subject=item.key,
                keys=[item.key],
                confidence="established" if confirmed else "exploratory",
                uncertainty="Cross-asset correlation shifts with regime; the window is short.",
                direction=direction_of(item.values["correlation"]),
            )
        return AnalysisOutput(claims=out, gaps=gaps, payload={"crossing": len(crossing)})


class OptionsResearcher(Agent):
    spec: ClassVar[AgentSpec] = AgentSpec(
        code="options_researcher",
        name="Options Researcher",
        responsibility="Summarises stored options snapshots known at the origin.",
        data_access=("options_snapshot",),
        primary=("options_snapshot",),
    )

    def analyse(self, view: EvidenceView) -> AnalysisOutput:
        gaps: list[str] = []
        out: list[Claim] = []
        items = _items(view, "options_snapshot", gaps)
        _summary_claims(
            view,
            items,
            out,
            confidence="established",
            uncertainty="Snapshots are point-in-time; implied measures are not forecasts.",
        )
        return AnalysisOutput(claims=out, gaps=gaps)


class FuturesResearcher(Agent):
    spec: ClassVar[AgentSpec] = AgentSpec(
        code="futures_researcher",
        name="Futures Researcher",
        responsibility="Reports CFTC positioning series known at the origin.",
        data_access=("futures_position",),
        primary=("futures_position",),
    )

    def analyse(self, view: EvidenceView) -> AnalysisOutput:
        gaps: list[str] = []
        out: list[Claim] = []
        items = _items(view, "futures_position", gaps)
        _series_claims(
            view,
            items,
            out,
            uncertainty="Commitment-of-traders data is weekly and lagged; it does not show intent.",
        )
        return AnalysisOutput(claims=out, gaps=gaps)


class EventIntelligence(Agent):
    spec: ClassVar[AgentSpec] = AgentSpec(
        code="event_intelligence",
        name="Event Intelligence",
        responsibility="Reports recorded market events near the origin.",
        data_access=("market_event",),
        primary=("market_event",),
    )

    def analyse(self, view: EvidenceView) -> AnalysisOutput:
        gaps: list[str] = []
        out: list[Claim] = []
        items = _items(view, "market_event", gaps)
        _summary_claims(
            view,
            items,
            out,
            confidence="established",
            uncertainty="Event dates can move; the status shown is as recorded at the origin.",
        )
        return AnalysisOutput(claims=out, gaps=gaps, payload={"events": len(items)})


class PatternDiscovery(Agent):
    spec: ClassVar[AgentSpec] = AgentSpec(
        code="pattern_discovery",
        name="Pattern Discovery",
        responsibility="Reports discovered relationships, always as exploratory findings.",
        data_access=("asset_relationship", "market_regime"),
        primary=("asset_relationship",),
    )

    def analyse(self, view: EvidenceView) -> AnalysisOutput:
        gaps: list[str] = []
        out: list[Claim] = []
        rels = [
            i
            for i in _items(view, "asset_relationship", gaps)
            if i.values["relation_kind"] == "discovery"
        ]
        if not rels and not gaps:
            gaps.append("The latest relationship run has no discovered relationships.")
        for item in rels[:6]:
            _cite(
                view,
                out,
                text=item.summary,
                subject=item.key,
                keys=[item.key],
                confidence="exploratory",
                uncertainty=(
                    "Discovered relationships are selected from many candidates; "
                    "read as hypotheses "
                    f"until confirmed out of sample (status {item.values['status']})."
                ),
                direction=direction_of(item.values["correlation"]),
            )
        return AnalysisOutput(claims=out, gaps=gaps, payload={"discovered": len(rels)})


class ForecastResearcher(Agent):
    spec: ClassVar[AgentSpec] = AgentSpec(
        code="forecast_researcher",
        name="Forecast Researcher",
        responsibility="Reports holdout forecast skill against the benchmark and the gate status.",
        data_access=("forecast_evaluation",),
        primary=("forecast_evaluation",),
    )

    def analyse(self, view: EvidenceView) -> AnalysisOutput:
        gaps: list[str] = []
        out: list[Claim] = []
        items = [
            i for i in _items(view, "forecast_evaluation", gaps) if not i.values["is_benchmark"]
        ]
        for item in items[:6]:
            passed = item.values["status"] == VALIDATED_STATUS["forecast_evaluation"]
            _cite(
                view,
                out,
                text=item.summary,
                subject=item.key,
                keys=[item.key],
                confidence="established" if passed else "exploratory",
                uncertainty="Skill is measured on a limited holdout; the gate status governs use.",
                direction=_signed_direction(item),
            )
        return AnalysisOutput(claims=out, gaps=gaps, payload={"models": len(items)})


class RiskResearcher(Agent):
    spec: ClassVar[AgentSpec] = AgentSpec(
        code="risk_researcher",
        name="Risk Researcher",
        responsibility="Reports data quality failures and what is missing from the record.",
        data_access=("data_quality_check", "price_bar", "market_regime"),
        primary=("data_quality_check",),
    )

    def analyse(self, view: EvidenceView) -> AnalysisOutput:
        gaps: list[str] = []
        out: list[Claim] = []
        checks = _items(view, "data_quality_check", gaps)
        _summary_claims(
            view,
            checks,
            out,
            confidence="established",
            uncertainty="A failed or missing check limits every claim about the affected scope.",
        )
        return AnalysisOutput(claims=out, gaps=gaps, payload={"checks": len(checks)})


class AlternativeExplanations(Agent):
    """Lists candidate causes from the stored evidence for a question about a move. It does not
    rank them or pick one: the record shows what happened near the origin, not what caused it."""

    spec: ClassVar[AgentSpec] = AgentSpec(
        code="alternative_explanations",
        name="Alternative Explanations",
        responsibility="Lists candidate causes with their evidence keys, without ranking them.",
        data_access=("economic_observation", "market_event"),
        primary=("economic_observation", "market_event"),
    )

    def analyse(self, view: EvidenceView) -> AnalysisOutput:
        gaps: list[str] = []
        out: list[Claim] = []
        macro = _items(view, "economic_observation", gaps)
        events = _items(view, "market_event", gaps)

        def relative_move(item: EvidenceItem) -> float:
            v = item.values
            if v.get("change") is None or not v.get("previous"):
                return 0.0
            return abs(v["change"] / v["previous"])

        candidates = sorted(macro, key=relative_move, reverse=True)[:3] + events[:3]
        for item in candidates:
            _cite(
                view,
                out,
                text=f"Candidate cause to weigh, not established: {item.summary}",
                subject=f"candidate {item.key}"[:96],
                keys=[item.key],
                confidence="exploratory",
                uncertainty=(
                    "Candidates are listed from the record without ranking. A recorded "
                    "change near the origin does not show that it caused a market move."
                ),
                direction=_signed_direction(item),
            )
        return AnalysisOutput(
            claims=out,
            gaps=gaps,
            payload={"candidates": len(candidates)},
        )


class IndependentValidation(Agent):
    """Reads the validation gates directly, not other agents' claims, and reports gate status per
    item. It runs last and its output is reviewed like any other agent's."""

    spec: ClassVar[AgentSpec] = AgentSpec(
        code="independent_validation",
        name="Independent Validation",
        responsibility="Checks out-of-sample gate status for relationships and forecasts directly.",
        data_access=("asset_relationship", "forecast_evaluation", "data_quality_check"),
        primary=("asset_relationship", "forecast_evaluation"),
    )

    def analyse(self, view: EvidenceView) -> AnalysisOutput:
        gaps: list[str] = []
        out: list[Claim] = []
        rels = _items(view, "asset_relationship", gaps)
        forecasts = _items(view, "forecast_evaluation", gaps)
        gate_items = [i for i in rels if i.values["relation_kind"] == "pair"]
        gate_items += [i for i in forecasts if not i.values["is_benchmark"]]
        for item in gate_items[:8]:
            if item.kind == "asset_relationship":
                passed = item.values["status"] == VALIDATED_STATUS["asset_relationship"]
            else:
                passed = item.values["status"] == VALIDATED_STATUS["forecast_evaluation"]
            verdict = "passes" if passed else "does not pass"
            _cite(
                view,
                out,
                text=f"Independent gate check: {item.key} {verdict}; status "
                f"{item.values['status']}.",
                subject=f"gate {item.key}"[:96],
                keys=[item.key],
                confidence="established" if passed else "exploratory",
                uncertainty="The gate reads the stored status only; it does not re-run the test.",
            )
        passed_gates = sum(
            1
            for i in gate_items
            if i.values["status"]
            in (VALIDATED_STATUS["asset_relationship"], VALIDATED_STATUS["forecast_evaluation"])
        )
        return AnalysisOutput(
            claims=out,
            gaps=gaps,
            payload={"gates_checked": len(gate_items), "gates_passed": passed_gates},
        )


ROSTER: tuple[Agent, ...] = (
    MarketHistorian(),
    TechnicalResearcher(),
    QuantitativeResearcher(),
    MacroResearcher(),
    CompanyAnalyst(),
    NewsIntelligence(),
    GeopoliticalIntelligence(),
    CrossAssetResearcher(),
    OptionsResearcher(),
    FuturesResearcher(),
    EventIntelligence(),
    PatternDiscovery(),
    ForecastResearcher(),
    RiskResearcher(),
    AlternativeExplanations(),
    IndependentValidation(),
)
AGENTS: dict[str, Agent] = {agent.spec.code: agent for agent in ROSTER}
