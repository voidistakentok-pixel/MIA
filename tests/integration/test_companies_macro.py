"""Company and macro routers against PostgreSQL (MIA_TEST_DATABASE_URL, disposable database).

The seeded values are synthetic fixtures. They check routing, point-in-time filtering, derived
quarters, price gating and revision status; they are not real company or market data.
"""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from alembic import command
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from mia.api.app import create_app
from mia.config import Settings
from mia.db.models import (
    Asset,
    AssetClass,
    AssetIdentifier,
    EconomicSeries,
    IngestionRun,
    MarketPrice,
)
from mia.ingestion.types import Observation, SeriesDef
from mia.ingestion.writer import upsert_series, write_observations
from tests.integration.test_database import _alembic

pytestmark = pytest.mark.integration

CIK = "0000320193"
INGESTED = datetime(2024, 1, 1, tzinfo=UTC)  # earlier than every publication date below
RUN = uuid.uuid4()


def ts(day: str) -> datetime:
    return datetime.fromisoformat(f"{day}T00:00:00+00:00")


def sec_series(concept: str, unit: str, period: str) -> SeriesDef:
    return SeriesDef(
        code=f"SEC.CIK{CIK}.us-gaap.{concept}.{unit}.{period}",
        source_code="SEC",
        source_series_id=f"CIK{CIK}:us-gaap:{concept}:{unit}:{period}",
        name=f"{concept} ({unit}) {period}",
        unit=unit,
        frequency="I",
        availability_rule="assumed_lag",
        lag_days=2,
    )


def ust_series(tenor: str) -> SeriesDef:
    return SeriesDef(
        code=f"UST.YC.{tenor}",
        source_code="UST",
        source_series_id=tenor,
        name=f"Treasury par yield {tenor}",
        unit="percent",
        frequency="D",
        availability_rule="next_day",
    )


# (series, period end, value, first public day). SEC facts become public two days after filing.
SEC_FACTS = [
    (sec_series("Revenues", "USD", "Q"), "2024-03-31", 100, "2024-05-03"),
    (sec_series("Revenues", "USD", "Q"), "2024-06-30", 110, "2024-08-03"),
    (sec_series("Revenues", "USD", "Q"), "2024-09-30", 120, "2024-11-03"),
    (sec_series("Revenues", "USD", "FY"), "2024-12-31", 500, "2025-02-03"),
    (sec_series("Assets", "USD", "I"), "2024-12-31", 1000, "2025-02-03"),
    (sec_series("StockholdersEquity", "USD", "I"), "2024-12-31", 500, "2025-02-03"),
    (sec_series("CommonStockSharesOutstanding", "shares", "I"), "2024-12-31", 10, "2025-02-03"),
]

# Treasury yields for 2025-03-03, public on 2025-03-04.
YIELDS = {"3M": 4.3, "2Y": 4.0, "10Y": 4.2}
YIELD_DATE = "2025-03-03"
YIELD_PUBLIC = "2025-03-04"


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
                    source_code="SEC",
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
                    name="Synthetic Test Company",
                    currency="USD",
                    status="active",
                )
            )
            s.add(AssetIdentifier(asset_id=asset_id, id_type="cik", id_value=CIK))
            s.add(
                MarketPrice(
                    asset_id=asset_id,
                    price_date=date(2025, 2, 14),
                    adjustment="raw",
                    open=Decimal("200"),
                    high=Decimal("200"),
                    low=Decimal("200"),
                    close=Decimal("200"),
                    source_code="TEST_PRICES",
                    first_available=ts("2025-02-14"),
                    run_id=RUN,
                    ingested_at=INGESTED,
                )
            )
            await s.commit()

        async with factory() as s:
            defs = [d for d, *_ in SEC_FACTS] + [ust_series(t) for t in YIELDS]
            ids = await upsert_series(s, defs)
            observations = [
                Observation(
                    series_code=d.code,
                    obs_date=date.fromisoformat(end),
                    value=Decimal(str(value)),
                    first_available=ts(public),
                )
                for d, end, value, public in SEC_FACTS
            ] + [
                Observation(
                    series_code=f"UST.YC.{t}",
                    obs_date=date.fromisoformat(YIELD_DATE),
                    value=Decimal(str(v)),
                    first_available=ts(YIELD_PUBLIC),
                )
                for t, v in YIELDS.items()
            ]
            await write_observations(
                s, observations, series_ids=ids, run_id=RUN, ingested_at=INGESTED
            )
            await s.commit()

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            yield client, factory, settings
    finally:
        await engine.dispose()
        command.downgrade(cfg, "base")


async def test_companies_lists_the_seeded_cik(env):
    client, _, _ = env
    body = (await client.get("/api/companies")).json()
    assert body["count"] == 1
    assert body["companies"][0]["cik"] == CIK
    assert body["companies"][0]["series"] == len({d.code for d, *_ in SEC_FACTS})


async def test_statements_derive_q4_and_respect_as_of(env):
    client, _, _ = env
    body = (await client.get(f"/api/companies/{CIK}/statements?as_of=2025-06-01T00:00:00Z")).json()
    q4 = next(r for r in body["quarterly"] if r["end"] == "2024-12-31")
    assert q4["values"]["revenue"] == 170  # FY 500 minus Q1-Q3 (100 + 110 + 120)
    assert q4["basis"]["revenue"] == "derived_q4"
    assert q4["ttm"]["revenue"] == 500
    assert [r["end"] for r in body["annual"]] == ["2024-12-31"]


async def test_statements_hide_filings_not_yet_public(env):
    client, _, _ = env
    body = (await client.get(f"/api/companies/{CIK}/statements?as_of=2025-01-15T00:00:00Z")).json()
    assert body["annual"] == []  # FY and balance facts become public 2025-02-03
    assert max(r["end"] for r in body["quarterly"]) == "2024-09-30"


async def test_statements_before_any_filing_are_404(env):
    client, _, _ = env
    response = await client.get(f"/api/companies/{CIK}/statements?as_of=2024-04-01T00:00:00Z")
    assert response.status_code == 404


async def test_unknown_company_is_404_and_bad_cik_is_422(env):
    client, _, _ = env
    assert (await client.get("/api/companies/9999999/statements")).status_code == 404
    assert (await client.get("/api/companies/not-a-cik/statements")).status_code == 422


async def test_valuation_uses_the_raw_close_known_at_as_of(env):
    client, _, _ = env
    body = (await client.get(f"/api/companies/{CIK}/valuation?as_of=2025-02-15T00:00:00Z")).json()
    assert body["status"] == "ok"
    assert body["price"]["close"] == 200
    assert body["shares_outstanding"] == 10
    assert body["market_cap"] == 2000
    assert body["multiples"]["price_to_sales_ttm"] == 4.0  # 2000 / TTM revenue 500
    assert body["multiples"]["price_to_book"] == 4.0  # 2000 / equity 500


async def test_valuation_needs_a_price_known_at_as_of(env):
    client, _, _ = env
    body = (await client.get(f"/api/companies/{CIK}/valuation?as_of=2025-02-10T00:00:00Z")).json()
    assert body["status"] == "price_required"
    assert body.get("market_cap") is None


async def test_research_includes_the_valuation(env):
    client, _, _ = env
    body = (await client.get(f"/api/companies/{CIK}/research?as_of=2025-02-15T00:00:00Z")).json()
    assert body["status"] == "ok"
    assert body["cik"] == CIK


async def test_macro_overview_lists_yields_once_public(env):
    client, _, _ = env
    early = (await client.get("/api/macro/overview?as_of=2025-03-03T12:00:00Z")).json()
    assert early["count"] == 0
    late = (await client.get("/api/macro/overview?as_of=2025-03-05T00:00:00Z")).json()
    assert {s["code"] for s in late["series"]} == {f"UST.YC.{t}" for t in YIELDS}


async def test_yield_curve_reports_spreads_and_inversion(env):
    client, _, _ = env
    body = (await client.get("/api/macro/yield-curve?as_of=2025-03-05T00:00:00Z")).json()
    assert body["status"] == "ok"
    assert body["date"] == YIELD_DATE
    assert not {"3M", "2Y", "10Y"} & set(body["missing_tenors"])
    assert body["spreads"]["10y_2y"]["value"] == pytest.approx(0.2)
    assert body["spreads"]["2y_3m"]["inverted"] is True


async def test_yield_curve_history_is_served(env):
    client, _, _ = env
    body = (await client.get("/api/macro/yield-curve/history?as_of=2025-03-05T00:00:00Z")).json()
    assert body["count"] == 1
    assert body["rows"][0]["date"] == YIELD_DATE
    bad = await client.get("/api/macro/yield-curve/history?start=2025-04-01&end=2025-03-01")
    assert bad.status_code == 422


async def test_revision_changes_the_curve_only_after_it_is_public(env):
    client, factory, _ = env
    async with factory() as s:
        sid = await s.scalar(select(EconomicSeries.id).where(EconomicSeries.code == "UST.YC.10Y"))
        await write_observations(
            s,
            [
                Observation(
                    series_code="UST.YC.10Y",
                    obs_date=date.fromisoformat(YIELD_DATE),
                    value=Decimal("4.5"),
                    first_available=ts("2025-03-06"),
                    revision_observed=True,
                )
            ],
            series_ids={"UST.YC.10Y": sid},
            run_id=RUN,
            ingested_at=INGESTED,
        )
        await s.commit()

    before = (await client.get("/api/macro/yield-curve?as_of=2025-03-05T00:00:00Z")).json()
    after = (await client.get("/api/macro/yield-curve?as_of=2025-03-07T00:00:00Z")).json()
    tenor_10y_before = next(p for p in before["points"] if p["tenor"] == "10Y")
    tenor_10y_after = next(p for p in after["points"] if p["tenor"] == "10Y")
    assert tenor_10y_before["value"] == pytest.approx(4.2)
    assert tenor_10y_after["value"] == pytest.approx(4.5)

    summary = (await client.get("/api/macro/revisions?as_of=2025-03-07T00:00:00Z")).json()
    status = {row["code"]: row["status"] for row in summary["series"]}
    assert status["UST.YC.10Y"] == "revisions_observed"
    assert status["UST.YC.3M"] == "no_revision_history"
