import os
import sqlalchemy as sa

# Remove 2026-12-14 Alpaca daily bars ingested before the 16:30 ET close (partial sessions).
CUTOFF = "2026-12-14 21:30:00+00"
e = sa.create_engine(os.environ["MIA_DATABASE_URL"])
with e.begin() as c:
    obs = c.execute(sa.text(
        "delete from economic_observations where series_id in "
        "(select id from economic_series where source_code='ALPACA') "
        "and obs_date>='2026-12-14' and ingested_at < :cut"
    ), {"cut": CUTOFF}).rowcount
    px = c.execute(sa.text(
        "delete from market_prices where price_date>='2026-12-14' and ingested_at < :cut"
    ), {"cut": CUTOFF}).rowcount
    print("deleted economic_observations", obs, "market_prices", px)
    left = c.execute(sa.text("select count(*) from market_prices where price_date>='2026-12-14'")).scalar()
    print("market_prices >= 2026-12-14 remaining", left)
    print("economic_observations ALPACA >= 2026-12-14 remaining", c.execute(sa.text(
        "select count(*) from economic_observations o join economic_series s on s.id=o.series_id "
        "where s.source_code='ALPACA' and o.obs_date>='2026-12-14'")).scalar())
