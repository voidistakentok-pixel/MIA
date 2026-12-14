"""Event intelligence routes against PostgreSQL (MIA_TEST_DATABASE_URL, disposable database).

Every value is synthetic: a 10-year yield that steps up 0.2 on each monthly event day. The study
should therefore find exactly that move. These tests check routing, point-in-time filtering,
entity resolution and the descriptive study output, not real market behaviour.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from alembic import command
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from mia.api.app import create_app
from mia.config import Settings
from mia.db.models import Asset, AssetClass, AssetIdentifier, IngestionRun, MarketEvent
from mia.ingestion.types import Observation
from mia.ingestion.writer import upsert_series, write_observations
from tests.integration.test_companies_macro import ust_series
from tests.integration.test_database import _alembic

pytestmark = pytest.mark.integration

RUN = uuid.uuid4()
INGESTED = datetime(2024, 1, 1, tzinfo=UTC)
CIK = "0000320193"
EVENT_DAYS = [date(2025, m, 15) for m in range(1, 13)]
STEP = 0.2
SERIES = "UST.YC.10Y"


def _level(day: date) -> float:
    return 4.0 + STEP * sum(1 for e in EVENT_DAYS if e <= day)


@pytest.fixture
async def env(integration_db_url, tmp_path):
    cfg = _alembic(integration_db_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    engine = create_async_engine(integration_db_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    settings = Settings(_env_file=None, database_url=integration_db_url, data_dir=tmp_path)
    app = create_app(settings)
    app.state.engine = engine
    app.state.settings = settings
    try:
        async with factory() as s:
            s.add(
                IngestionRun(
                    id=RUN,
                    source_code="FED",
                    mode="live",
                    status="succeeded",
                    started_at=INGESTED,
                    options={},
                )
            )
            equity_id = await s.scalar(select(AssetClass.id).where(AssetClass.code == "equity"))
            asset_id = uuid.uuid4()
            s.add(
                Asset(
                    id=asset_id,
                    asset_class_id=equity_id,
                    symbol="TEST",
                    name="Synthetic Test Holdings Inc.",
                    currency="USD",
                    status="active",
                )
            )
            s.add(AssetIdentifier(asset_id=asset_id, id_type="cik", id_value=CIK))
            for i, day in enumerate(EVENT_DAYS):
                s.add(_event(f"FOMC-{i}", "fomc_meeting", "FED", day, "confirmed"))
            future = datetime.now(UTC) + timedelta(days=10)
            s.add(_event("EST-1", "earnings_expected", "SEC", future, "estimated", cik=CIK))
            await s.commit()

        async with factory() as s:
            ids = await upsert_series(s, [ust_series("10Y")])
            observations = []
            day = date(2025, 1, 1)
            while day <= date(2025, 12, 31):
                observations.append(
                    Observation(
                        series_code=SERIES,
                        obs_date=day,
                        value=Decimal(str(round(_level(day), 4))),
                        first_available=datetime(2024, 12, 31, tzinfo=UTC),
                    )
                )
                day += timedelta(days=1)
            await write_observations(
                s, observations, series_ids=ids, run_id=RUN, ingested_at=INGESTED
            )
            await s.commit()

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            yield client
    finally:
        await engine.dispose()
        command.downgrade(cfg, "base")


def _event(
    external_id: str,
    event_type: str,
    source: str,
    when: date | datetime,
    status: str,
    cik: str | None = None,
) -> MarketEvent:
    occurred = (
        when
        if isinstance(when, datetime)
        else datetime(when.year, when.month, when.day, tzinfo=UTC)
    )
    return MarketEvent(
        source_code=source,
        external_id=external_id,
        event_type=event_type,
        status=status,
        time_precision="day",
        occurred_at=occurred,
        title=f"Synthetic {event_type} {external_id}",
        cik=cik,
        attributes={},
        first_available=INGESTED,
        run_id=RUN,
        ingested_at=INGESTED,
    )


async def test_resolve_by_identifier_ticker_and_name(env):
    for q in (CIK, "test", "Synthetic Test Holdings"):
        body = (await env.get("/api/events/resolve", params={"q": q})).json()
        assert body["status"] == "resolved", q
        assert body["asset_id"] is not None
    body = (await env.get("/api/events/resolve", params={"q": "NOSUCH"})).json()
    assert body["status"] == "unresolved"
    assert body["asset_id"] is None


async def test_upcoming_lists_future_estimates_only_inside_the_window(env):
    near = (await env.get("/api/events/upcoming", params={"days": 30})).json()
    assert [e["external_id"] for e in near] == ["EST-1"]
    assert near[0]["classification"]["category"] == "earnings_calendar"
    assert near[0]["classification"]["direction"] == "not_assigned"
    short = (await env.get("/api/events/upcoming", params={"days": 5})).json()
    assert short == []


async def test_graph_links_events_to_channels_as_hypotheses(env):
    body = (await env.get("/api/events/graph", params={"event_type": "fomc_meeting"})).json()
    assert body["counts"]["events"] == len(EVENT_DAYS)
    ids = {n["id"] for n in body["nodes"]}
    assert "channel:rates" in ids
    assert "candidate_channel" in {e["kind"] for e in body["edges"]}
    assert "hypotheses" in body["note"]


async def test_study_finds_the_seeded_step_and_reports_caveats(env):
    body = (
        await env.get(
            "/api/events/study",
            params={
                "event_type": "fomc_meeting",
                "codes": SERIES,
                "horizon_days": 5,
                "mode": "latest_vintage",
            },
        )
    ).json()
    assert body["event_days"] == len(EVENT_DAYS)
    result = body["codes"][SERIES]
    assert result["status"] == "ok"
    assert result["events_usable"] == len(EVENT_DAYS)
    assert result["sufficient"] is True
    assert result["mean_event_change"] == pytest.approx(STEP, abs=1e-6)
    assert result["share_event_positive"] == pytest.approx(1.0)
    assert any("not a causal" in c for c in body["caveats"])


async def test_study_is_blind_to_events_not_yet_known(env):
    body = (
        await env.get(
            "/api/events/study",
            params={
                "event_type": "fomc_meeting",
                "codes": SERIES,
                "as_of": "2023-06-01T00:00:00+00:00",
            },
        )
    ).json()
    assert body["event_days"] == 0
    # Nothing was public in 2023, so the series has no usable history: reported, not summarised.
    assert body["codes"][SERIES]["status"] == "insufficient_observations"


async def test_study_rejects_too_many_codes_and_naive_as_of(env):
    many = ",".join(f"UST.YC.X{i}" for i in range(21))
    assert (
        await env.get("/api/events/study", params={"event_type": "fomc_meeting", "codes": many})
    ).status_code == 422
    assert (
        await env.get(
            "/api/events/study",
            params={"event_type": "fomc_meeting", "codes": SERIES, "as_of": "2025-06-01T00:00:00"},
        )
    ).status_code == 422
