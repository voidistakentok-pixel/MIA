"""Local, offline loader for the already-downloaded ES 1-minute archive.

Reads the Databento batch files under data/databento/GLBX-20261216-L7BWSQSPFN (decoded with the
SDK's offline DBNStore reader; no API client, so nothing is billed). Calendar spreads are dropped.
For each CME trade date (session 18:00 ET to 17:00 ET) the outright contract with the highest total
volume is the front month, and only its bars are kept, so a roll never splices two contracts.
"""

from __future__ import annotations

import glob
from datetime import date
from pathlib import Path

import databento as db
import polars as pl

ARCHIVE = "GLBX-20261216-L7BWSQSPFN"


def _decode(path: str) -> pl.DataFrame:
    df = db.DBNStore.from_file(path).to_df().reset_index()
    df = df[~df["symbol"].str.contains("-", regex=False)]
    out = pl.from_pandas(df[["ts_event", "symbol", "open", "high", "low", "close", "volume"]])
    return out.with_columns(pl.col("ts_event").dt.convert_time_zone("UTC"))


def load_front_1m(data_dir: Path) -> pl.DataFrame:
    files = sorted(glob.glob(str(data_dir / "databento" / ARCHIVE / "*.ohlcv-1m.dbn.zst")))
    if not files:
        raise FileNotFoundError(f"no ES 1m archive under {data_dir}/databento/{ARCHIVE}")
    raw = pl.concat([_decode(f) for f in files]).sort("ts_event")
    raw = raw.with_columns(
        session=(
            pl.col("ts_event").dt.convert_time_zone("America/New_York") - pl.duration(hours=18)
        ).dt.date()
    )
    # Front month per session: outright contract with the largest total volume.
    vol = raw.group_by(["session", "symbol"]).agg(pl.col("volume").sum().alias("vol"))
    front = (
        vol.sort(["session", "vol"], descending=[False, True])
        .group_by("session", maintain_order=True)
        .first()
        .select(["session", "symbol"])
    )
    return (
        raw.join(front, on=["session", "symbol"], how="inner")
        .drop(["symbol"])
        .sort("ts_event")
        .unique(subset=["ts_event"], keep="last")
    )


SPY_ARCHIVE = "ARCX-20261217-FHCUT58JHH"  # NYSE Arca (ARCX.PILLAR) SPY 1-minute, 2018-05 to 2026-12
ET = "America/New_York"


def nyse_early_close(day: date) -> bool:
    """NYSE 13:00 ET early closes: the day after Thanksgiving, Christmas Eve (weekdays), and July 3
    on Tuesday to Thursday. Full-day holidays carry no bars, so they need no entry here."""
    if day.weekday() >= 5:
        return False
    if day.month == 12 and day.day == 24:
        return True
    if day.month == 7 and day.day == 3:
        return day.weekday() in (1, 2, 3)
    thanksgiving = [d for d in range(22, 29) if date(day.year, 11, d).weekday() == 3][0]
    return day.month == 11 and day.day == thanksgiving + 1


def load_spy_rth_1m(data_dir: Path) -> pl.DataFrame:
    """SPY 1-minute bars from NYSE Arca, regular session only.

    Keeps bars starting 09:30 to 15:59 ET (390 per full day) and, on early-close days, 09:30 to
    12:59 ET (210). The feed prints bars through 16:59 in extended hours, and on early-close days it
    prints about 180 bars after 13:00 that the consolidated feed does not show, so they are dropped.
    Unadjusted prices. `session` is the ET trade date.
    """
    files = sorted(glob.glob(str(data_dir / "databento" / SPY_ARCHIVE / "*.ohlcv-1m.dbn.zst")))
    if not files:
        raise FileNotFoundError(f"no SPY 1m archive under {data_dir}/databento/{SPY_ARCHIVE}")
    frames = []
    for f in files:
        df = db.DBNStore.from_file(f).to_df().reset_index()
        df = df[df["symbol"] == "SPY"]
        frames.append(pl.from_pandas(df[["ts_event", "open", "high", "low", "close", "volume"]]))
    raw = pl.concat(frames).sort("ts_event").unique(subset=["ts_event"], keep="last")
    local = raw.with_columns(et=pl.col("ts_event").dt.convert_time_zone(ET))
    local = local.with_columns(
        session=pl.col("et").dt.date(),
        hm=pl.col("et").dt.hour().cast(pl.Int32) * 60 + pl.col("et").dt.minute().cast(pl.Int32),
    )
    closes = {d for d in local["session"].unique().to_list() if nyse_early_close(d)}
    last = pl.when(pl.col("session").is_in(list(closes))).then(12 * 60 + 59).otherwise(15 * 60 + 59)
    out = local.filter((pl.col("hm") >= 9 * 60 + 30) & (pl.col("hm") <= last))
    return out.select(["ts_event", "open", "high", "low", "close", "volume", "session"])
