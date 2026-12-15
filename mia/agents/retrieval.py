"""Load evidence items for one kind as of one ``known_at`` instant.

Everything here is point-in-time: a row is visible only if its ``first_available`` (or creation /
ingestion time for derived tables) is at or before ``known_at``. A kind with no stored data returns
an explicit gap, never an empty success. Sessions are used sequentially by the caller.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta

from sqlalchemy import and_, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from mia.agents.analogs import find_analogs
from mia.agents.schemas import EvidenceItem, fmt, make_item
from mia.db.models import (
    Asset,
    AssetRelationship,
    DataQualityCheck,
    EconomicObservation,
    EconomicSeries,
    ForecastEvaluation,
    ForecastModel,
    MarketPrice,
    MarketRegime,
)
from mia.events.store import latest_events
from mia.fundamentals.store import company_statements, known_companies

MACRO_SOURCES = ("FRED_CSV", "BLS", "UST")
FUTURES_SOURCES = ("CFTC",)
LOOKBACK_DAYS = 730
PRICE_LOOKBACK_DAYS = 400
ANALOG_SYMBOL = "SPY"
ANALOG_WINDOW = 20
ANALOG_HORIZON = 20
MAX_COMPANIES = 10

Loader = Callable[[AsyncSession, datetime], Awaitable[tuple[list[EvidenceItem], list[str]]]]


def _iso(value: date | datetime | None) -> str | None:
    if value is None:
        return None
    return value.date().isoformat() if isinstance(value, datetime) else value.isoformat()


def _none_gap(kind: str, known_at: datetime) -> str:
    label = kind.replace("_", " ")
    return f"No stored {label} records are available as of {known_at:%Y-%m-%d %H:%M} UTC."


async def _economic(
    session: AsyncSession, known_at: datetime, sources: tuple[str, ...], kind: str
) -> tuple[list[EvidenceItem], list[str]]:
    since = known_at.date() - timedelta(days=LOOKBACK_DAYS)
    stmt = (
        select(
            EconomicSeries.code,
            EconomicSeries.name,
            EconomicSeries.unit,
            EconomicSeries.source_code,
            EconomicObservation.obs_date,
            EconomicObservation.value,
            EconomicObservation.first_available,
        )
        .join(EconomicSeries, EconomicSeries.id == EconomicObservation.series_id)
        .where(
            EconomicSeries.source_code.in_(sources),
            EconomicObservation.obs_date >= since,
            EconomicObservation.first_available <= known_at,
        )
        .order_by(
            EconomicSeries.code,
            EconomicObservation.obs_date,
            EconomicObservation.first_available.desc(),
        )
    )
    rows = (await session.execute(stmt)).all()
    # newest known version of each observation date
    latest: dict[tuple[str, date], object] = {}
    for r in rows:  # newest first_available first, so the first row seen per date is the newest
        latest.setdefault((r.code, r.obs_date), r)
    by_code: dict[str, list[object]] = defaultdict(list)
    for (code, _), r in sorted(latest.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        by_code[code].append(r)

    items: list[EvidenceItem] = []
    for code, series in sorted(by_code.items()):
        last = series[-1]
        prev = series[-2] if len(series) >= 2 else None
        digits = 0 if kind == "futures_position" else 2
        value = float(last.value)
        change = value - float(prev.value) if prev is not None else None
        summary = (
            f"{last.name} ({code}, unit {last.unit}): {fmt(value, digits)} "
            f"on {last.obs_date.isoformat()}"
            + (
                f"; previous {fmt(float(prev.value), digits)} on {prev.obs_date.isoformat()}; "
                f"change {fmt(change, digits)}"
                if prev is not None
                else "; no earlier observation in the window"
            )
            + f"; first available {last.first_available:%Y-%m-%d}."
        )
        items.append(
            make_item(
                kind,
                code,
                source=last.source_code,
                summary=summary,
                values={
                    "value": value,
                    "previous": float(prev.value) if prev is not None else None,
                    "change": change,
                    "digits": digits,
                    "unit": last.unit,
                    "name": last.name,
                    "obs_date": last.obs_date.isoformat(),
                },
                observed_at=_iso(last.obs_date),
                first_available=last.first_available.isoformat(),
            )
        )
    if not items:
        return [], [_none_gap(kind, known_at)]
    return items, []


async def _macro(session: AsyncSession, known_at: datetime):
    return await _economic(session, known_at, MACRO_SOURCES, "economic_observation")


async def _futures(session: AsyncSession, known_at: datetime):
    return await _economic(session, known_at, FUTURES_SOURCES, "futures_position")


async def _prices(session: AsyncSession, known_at: datetime):
    since = known_at.date() - timedelta(days=PRICE_LOOKBACK_DAYS)
    stmt = (
        select(
            Asset.symbol,
            Asset.name,
            Asset.status,
            MarketPrice.price_date,
            MarketPrice.close,
            MarketPrice.source_code,
            MarketPrice.first_available,
        )
        .join(Asset, Asset.id == MarketPrice.asset_id)
        .where(
            MarketPrice.adjustment == "raw",
            MarketPrice.price_date >= since,
            MarketPrice.price_date <= known_at.date(),
            MarketPrice.first_available <= known_at,
        )
        .order_by(
            Asset.symbol,
            MarketPrice.price_date,
            MarketPrice.first_available.desc(),
        )
    )
    rows = (await session.execute(stmt)).all()
    latest: dict[tuple[str, date], object] = {}
    for r in rows:
        latest.setdefault((r.symbol, r.price_date), r)
    by_symbol: dict[str, list[object]] = defaultdict(list)
    for (symbol, _), r in sorted(latest.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        by_symbol[symbol].append(r)

    items: list[EvidenceItem] = []
    for symbol, bars in sorted(by_symbol.items()):
        last = bars[-1]
        prev = bars[-2] if len(bars) >= 2 else None
        close = float(last.close)
        change = close - float(prev.close) if prev is not None else None
        change_pct = (change / float(prev.close) * 100) if prev is not None else None
        summary = (
            f"{last.name} ({symbol}) raw close {fmt(close)} on {last.price_date.isoformat()}"
            + (
                f"; previous close {fmt(float(prev.close))} on {prev.price_date.isoformat()}; "
                f"change {fmt(change)} ({fmt(change_pct)}%)"
                if prev is not None
                else "; no earlier bar in the window"
            )
            + f"; {len(bars)} bars in the window; source {last.source_code}."
        )
        items.append(
            make_item(
                "price_bar",
                symbol,
                source=last.source_code,
                summary=summary,
                values={
                    "close": close,
                    "change": change,
                    "change_pct": change_pct,
                    "bars": len(bars),
                    "status": last.status,
                    "obs_date": last.price_date.isoformat(),
                },
                observed_at=last.price_date.isoformat(),
                first_available=last.first_available.isoformat(),
            )
        )
    if not items:
        return [], [_none_gap("price_bar", known_at)]
    return items, []


async def _analogs(session: AsyncSession, known_at: datetime):
    """The nearest past windows of the analog symbol's raw closes, known at ``known_at``."""
    stmt = (
        select(
            MarketPrice.price_date,
            MarketPrice.close,
            MarketPrice.source_code,
            MarketPrice.first_available,
        )
        .join(Asset, Asset.id == MarketPrice.asset_id)
        .where(
            Asset.symbol == ANALOG_SYMBOL,
            MarketPrice.adjustment == "raw",
            MarketPrice.price_date <= known_at.date(),
            MarketPrice.first_available <= known_at,
        )
        .order_by(MarketPrice.price_date, MarketPrice.first_available.desc())
    )
    rows = (await session.execute(stmt)).all()
    latest: dict[date, object] = {}
    for r in rows:
        latest.setdefault(r.price_date, r)
    if not latest:
        return [], [_none_gap("historical analog", known_at)]
    bars = [(d, float(r.close)) for d, r in sorted(latest.items())]
    source = latest[max(latest)].source_code
    analogs, gaps = find_analogs(bars, window=ANALOG_WINDOW, horizon=ANALOG_HORIZON, top=3)
    if gaps:
        return [], gaps
    items: list[EvidenceItem] = []
    for rank, a in enumerate(analogs, start=1):
        items.append(
            make_item(
                "historical_analog",
                f"{ANALOG_SYMBOL}-{a.end.isoformat()}",
                source=source,
                summary=(
                    f"{ANALOG_SYMBOL} rank {rank}: the latest {ANALOG_WINDOW} daily returns are "
                    f"closest in shape to {a.start.isoformat()} to {a.end.isoformat()} "
                    f"(distance {fmt(a.distance)}). {ANALOG_HORIZON} daily closes after that "
                    f"window the close moved {fmt(a.forward_return_pct)}%."
                ),
                values={
                    "rank": rank,
                    "distance": a.distance,
                    "forward_return_pct": a.forward_return_pct,
                    "window": ANALOG_WINDOW,
                    "horizon": ANALOG_HORIZON,
                    "obs_date": a.end.isoformat(),
                },
                observed_at=a.end.isoformat(),
            )
        )
    return items, []


async def _regimes(session: AsyncSession, known_at: datetime):
    """The latest regime run per model known at ``known_at``, with its dated labels."""
    latest_run = (
        select(MarketRegime.model_code, MarketRegime.run_id)
        .where(MarketRegime.created_at <= known_at)
        .ext(distinct_on(MarketRegime.model_code))
        .order_by(MarketRegime.model_code, MarketRegime.created_at.desc())
    ).subquery()
    stmt = (
        select(
            MarketRegime.model_code,
            MarketRegime.run_id,
            MarketRegime.obs_date,
            MarketRegime.label,
            MarketRegime.probability,
        )
        .join(
            latest_run,
            and_(
                MarketRegime.model_code == latest_run.c.model_code,
                MarketRegime.run_id == latest_run.c.run_id,
            ),
        )
        .where(MarketRegime.obs_date <= known_at.date())
        .order_by(MarketRegime.model_code, MarketRegime.obs_date)
    )
    rows = (await session.execute(stmt)).all()
    grouped: dict[str, list[object]] = defaultdict(list)
    for r in rows:
        grouped[r.model_code].append(r)
    if not grouped:
        return [], [_none_gap("market regime", known_at)]

    items: list[EvidenceItem] = []
    for model, seq in sorted(grouped.items()):
        last = seq[-1]
        streak_start = last.obs_date
        for r in reversed(seq):
            if r.label != last.label:
                break
            streak_start = r.obs_date
        streak = sum(1 for r in seq if r.obs_date >= streak_start and r.label == last.label)
        counts = Counter(r.label for r in seq)
        share_pct = counts[last.label] / len(seq) * 100
        probability = float(last.probability) if last.probability is not None else None
        run_short = str(last.run_id)[:8]
        items.append(
            make_item(
                "market_regime",
                model,
                source="mia.regimes",
                summary=(
                    f"Regime model {model} (run {run_short}) labels {last.obs_date.isoformat()} as "
                    f"'{last.label}'"
                    + (f" with probability {fmt(probability)}" if probability is not None else "")
                    + "."
                ),
                values={
                    "label": last.label,
                    "probability": probability,
                    "obs_date": last.obs_date.isoformat(),
                    "run": run_short,
                },
                observed_at=last.obs_date.isoformat(),
            )
        )
        items.append(
            make_item(
                "regime_history",
                model,
                source="mia.regimes",
                summary=(
                    f"Regime history for {model}: {len(seq)} dated labels from "
                    f"{seq[0].obs_date.isoformat()} to {last.obs_date.isoformat()}; current label "
                    f"'{last.label}' has held for {streak} observation(s) since "
                    f"{streak_start.isoformat()} and covers {fmt(share_pct, 1)}% of all labels."
                ),
                values={
                    "n": len(seq),
                    "label": last.label,
                    "streak": streak,
                    "share_pct": share_pct,
                    "obs_date": last.obs_date.isoformat(),
                },
                observed_at=last.obs_date.isoformat(),
            )
        )
    return items, []


async def _relationships(session: AsyncSession, known_at: datetime):
    latest_run = (
        select(AssetRelationship.run_id)
        .where(AssetRelationship.created_at <= known_at)
        .order_by(AssetRelationship.created_at.desc())
        .limit(1)
    )
    run_id = (await session.execute(latest_run)).scalar_one_or_none()
    if run_id is None:
        return [], ["No relationship research run is stored yet."]
    rows = (
        (
            await session.execute(
                select(AssetRelationship)
                .where(AssetRelationship.run_id == run_id)
                .order_by(AssetRelationship.relation_key)
            )
        )
        .scalars()
        .all()
    )
    items = []
    for rel in rows:
        corr = float(rel.correlation) if rel.correlation is not None else None
        summary = (
            f"{rel.relation_key} ({rel.relation_kind}, {rel.left_code} vs {rel.right_code}, "
            f"lag {fmt(rel.lag_days, 0)} day(s)): status {rel.status}; correlation {fmt(corr, 3)} "
            f"over n={fmt(rel.obs_count, 0)} from {_iso(rel.window_start)} "
            f"to {_iso(rel.window_end)}; "
            f"p {fmt(rel.p_value, 3)}; q {fmt(rel.q_value, 3)}."
        )
        items.append(
            make_item(
                "asset_relationship",
                rel.relation_key,
                source="mia.research",
                summary=summary,
                values={
                    "status": rel.status,
                    "relation_kind": rel.relation_kind,
                    "relation_key": rel.relation_key,
                    "left_code": rel.left_code,
                    "right_code": rel.right_code,
                    "correlation": corr,
                    "obs_count": rel.obs_count,
                    "p_value": rel.p_value,
                    "q_value": rel.q_value,
                    "lag_days": rel.lag_days,
                    "digits": 3,
                },
                observed_at=_iso(rel.window_end),
            )
        )
    if not items:
        return [], ["The latest relationship run stored no relationships."]
    return items, []


async def _forecasts(session: AsyncSession, known_at: datetime):
    run_id = (
        await session.execute(
            select(ForecastEvaluation.run_id)
            .where(ForecastEvaluation.created_at <= known_at)
            .order_by(ForecastEvaluation.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if run_id is None:
        return [], ["No forecast evaluation run is stored yet."]
    stmt = (
        select(ForecastEvaluation, ForecastModel.status, ForecastModel.is_benchmark)
        .join(
            ForecastModel,
            and_(
                ForecastModel.run_id == ForecastEvaluation.run_id,
                ForecastModel.target_code == ForecastEvaluation.target_code,
                ForecastModel.model_code == ForecastEvaluation.model_code,
            ),
        )
        .where(ForecastEvaluation.run_id == run_id, ForecastEvaluation.split == "holdout")
        .order_by(ForecastEvaluation.target_code, ForecastEvaluation.model_code)
    )
    items = []
    for ev, status, is_benchmark in (await session.execute(stmt)).all():
        skill = float(ev.skill) if ev.skill is not None else None
        role = "benchmark" if is_benchmark else "candidate"
        summary = (
            f"{ev.target_code} holdout forecast by {ev.model_code} ({role}): skill "
            f"{fmt(skill, 3)} over n={fmt(ev.n, 0)} points; MSE {fmt(ev.mse, 4)}; benchmark MSE "
            f"{fmt(ev.benchmark_mse, 4)}; gate status {status}."
        )
        items.append(
            make_item(
                "forecast_evaluation",
                f"{ev.target_code}:{ev.model_code}",
                source="mia.forecasting",
                summary=summary,
                values={
                    "target": ev.target_code,
                    "model": ev.model_code,
                    "skill": skill,
                    "n": ev.n,
                    "status": status,
                    "is_benchmark": is_benchmark,
                    "digits": 3,
                },
            )
        )
    if not items:
        return [], [f"Run {str(run_id)[:8]} stores no holdout evaluations."]
    return items, []


async def _events(session: AsyncSession, known_at: datetime):
    start = known_at - timedelta(days=30)
    end = known_at + timedelta(days=60)
    from mia.db.models import MarketEvent

    stmt = (
        latest_events(known_at)
        .where(MarketEvent.occurred_at.between(start, end))
        .order_by(MarketEvent.occurred_at)
        .limit(50)
    )
    rows = (await session.execute(stmt)).scalars().all()
    items = []
    for ev in rows:
        when = "upcoming" if ev.occurred_at > known_at else "recent"
        summary = (
            f"Event '{ev.title}' ({ev.event_type}, {ev.status}) is {when} on "
            f"{ev.occurred_at:%Y-%m-%d} from {ev.source_code}."
        )
        items.append(
            make_item(
                "market_event",
                f"{ev.source_code}:{ev.external_id}",
                source=ev.source_code,
                summary=summary,
                values={
                    "title": ev.title,
                    "event_type": ev.event_type,
                    "status": ev.status,
                    "when": when,
                    "occurred_date": ev.occurred_at.date().isoformat(),
                },
                observed_at=ev.occurred_at.date().isoformat(),
                first_available=ev.first_available.isoformat(),
            )
        )
    if not items:
        return [], [f"No stored market events fall between {start:%Y-%m-%d} and {end:%Y-%m-%d}."]
    return items, []


async def _quality(session: AsyncSession, known_at: datetime):
    stmt = (
        select(DataQualityCheck, EconomicSeries.code)
        .outerjoin(EconomicSeries, EconomicSeries.id == DataQualityCheck.series_id)
        .where(DataQualityCheck.checked_at <= known_at, DataQualityCheck.status != "pass")
        .order_by(DataQualityCheck.checked_at.desc())
        .limit(50)
    )
    items = []
    for check, series_code in (await session.execute(stmt)).all():
        scope = series_code or "all series"
        items.append(
            make_item(
                "data_quality_check",
                str(check.id),
                source="mia.ingestion",
                summary=(
                    f"Data quality check '{check.check_name}' returned {check.status} for {scope} "
                    f"on {check.checked_at:%Y-%m-%d}."
                ),
                values={"check": check.check_name, "status": check.status, "scope": scope},
                observed_at=check.checked_at.date().isoformat(),
                first_available=check.checked_at.isoformat(),
            )
        )
    # Passing checks are summarised so agents can state that quality was checked.
    passes = await session.execute(
        select(DataQualityCheck.check_name)
        .where(DataQualityCheck.checked_at <= known_at, DataQualityCheck.status == "pass")
        .distinct()
    )
    passed_names = sorted(passes.scalars().all())
    if passed_names:
        items.append(
            make_item(
                "data_quality_check",
                "summary",
                source="mia.ingestion",
                summary=(f"Passing data quality checks on record: {', '.join(passed_names)}."),
                values={"status": "pass", "checks": len(passed_names)},
            )
        )
    if not items:
        return [], [f"No data quality checks are stored as of {known_at:%Y-%m-%d} UTC."]
    return items, []


async def _companies(session: AsyncSession, known_at: datetime):
    companies = await known_companies(session)
    items = []
    for row in companies[:MAX_COMPANIES]:
        cik = int(row["cik"])
        stmts = await company_statements(session, cik, known_at)
        items.append(
            make_item(
                "company_statement",
                f"cik{cik:010d}",
                source="SEC",
                summary=(
                    f"SEC company facts for CIK {stmts['cik']}: {stmts['facts_known']} facts known "
                    f"as of {known_at.date().isoformat()}; {len(stmts['quarterly'])} quarterly "
                    f"and {len(stmts['annual'])} annual periods; reported periods run from "
                    f"{stmts['first_period_end'] or 'n/a'} to {stmts['last_period_end'] or 'n/a'}."
                ),
                values={
                    "facts_known": stmts["facts_known"],
                    "cik": stmts["cik"],
                    "quarterly_periods": len(stmts["quarterly"]),
                    "annual_periods": len(stmts["annual"]),
                },
                observed_at=stmts["last_period_end"],
            )
        )
    if not items:
        return [], ["No SEC company facts are stored."]
    return items, []


def _unconnected(kind: str, what: str) -> Loader:
    async def load(session: AsyncSession, known_at: datetime):
        return [], [f"No {what} source is connected, so no {kind.replace('_', ' ')} records exist."]

    return load


LOADERS: dict[str, Loader] = {
    "economic_observation": _macro,
    "futures_position": _futures,
    "price_bar": _prices,
    "market_regime": _regimes,
    "regime_history": _regimes,
    "historical_analog": _analogs,
    "asset_relationship": _relationships,
    "forecast_evaluation": _forecasts,
    "market_event": _events,
    "data_quality_check": _quality,
    "company_statement": _companies,
    "news_item": _unconnected("news_item", "news"),
    "geopolitical_item": _unconnected("geopolitical_item", "geopolitical event"),
    "options_snapshot": _unconnected("options_snapshot", "options"),
}


async def load_kinds(
    session: AsyncSession, kinds: list[str], known_at: datetime
) -> dict[str, tuple[list[EvidenceItem], list[str]]]:
    """Items and gaps for each requested kind. A loader shared by several kinds runs once."""
    cache: dict[Loader, tuple[list[EvidenceItem], list[str]]] = {}
    out: dict[str, tuple[list[EvidenceItem], list[str]]] = {}
    for kind in kinds:
        loader = LOADERS[kind]
        if loader not in cache:
            cache[loader] = await loader(session, known_at)
        items, gaps = cache[loader]
        out[kind] = ([i for i in items if i.kind == kind], list(gaps))
    return out
