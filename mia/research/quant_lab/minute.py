"""Local, offline loader for the already-downloaded ES 1-minute archive.

Reads the Databento batch files under data/databento/GLBX-20261216-L7BWSQSPFN (decoded with the
SDK's offline DBNStore reader; no API client, so nothing is billed). Calendar spreads are dropped.
For each CME trade date (session 18:00 ET to 17:00 ET) the outright contract with the highest total
volume is the front month, and only its bars are kept, so a roll never splices two contracts.
"""

from __future__ import annotations

import glob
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
