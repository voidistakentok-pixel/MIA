import asyncio, os
import sqlalchemy as sa
url = os.environ["MIA_DATABASE_URL"].replace("postgresql+psycopg://", "postgresql+psycopg://", 1)
e = sa.create_engine(url)
with e.begin() as c:
    obs = c.execute(sa.text(
        "delete from economic_observations where series_id in "
        "(select id from economic_series where source_code='ALPACA') and obs_date>='2026-12-14' "
        "and first_available < '2026-12-14 20:30:00+00'"
    )).rowcount
    px = c.execute(sa.text(
        "delete from market_prices where price_date>='2026-12-14' "
        "and first_available < '2026-12-14 20:30:00+00'"
    )).rowcount
    print("deleted observations", obs, "market_prices", px)
    left = c.execute(sa.text("select count(*) from market_prices where price_date>='2026-12-14'")).scalar()
    print("market_prices >= 2026-12-14 remaining", left)
