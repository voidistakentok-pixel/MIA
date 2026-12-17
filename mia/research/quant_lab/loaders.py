"""Load ES front-month and SPY bars from the local Databento DBN files.

ES: GLBX.MDP3 ohlcv-1m. Spread symbols (contain ``-``) are dropped. Each session's front month is
the outright contract with the largest volume that session, so the roll happens on volume, not on
a calendar. Prices are index points. The loader never reads files outside the requested window.
"""

from __future__ import annotations

import glob
import re
from datetime import date
from pathlib import Path

import polars as pl

ES_DIR_GLOB = "databento/GLBX-*"
EQUS_DIR_GLOB = "databento/EQUS-*"
_NAME = re.compile(r"(\d{8})-(\d{8})")
OUTRIGHT = re.compile(r"^ES[FGHJKMNQUVXZ]\d$")


def _files(root: Path, pattern: str, start: date, end: date) -> list[Path]:
    """Files whose date span overlaps [start, end]. Filenames carry the span."""
    out = []
    for folder in sorted(glob.glob(str(root / pattern))):
        for path in sorted(Path(folder).glob("*.dbn.zst")):
            m = _NAME.search(path.name)
            if not m:
                continue
            lo = date.fromisoformat(f"{m[1][:4]}-{m[1][4:6]}-{m[1][6:]}")
            hi = date.fromisoformat(f"{m[2][:4]}-{m[2][4:6]}-{m[2][6:]}")
            if hi >= start and lo <= end:
                out.append(path)
    return out


def _read_minutes(paths: list[Path]) -> pl.DataFrame:
    import databento as db

    frames = []
    for path in paths:
        df = db.DBNStore.from_file(str(path)).to_df()
        if df.empty:
            continue
        frames.append(
            pl.from_pandas(
                df.reset_index()[["ts_event", "symbol", "open", "high", "low", "close", "volume"]]
            )
        )
    if not frames:
        return pl.DataFrame(
            schema={
                "ts_event": pl.Datetime("ns", "UTC"),
                "symbol": pl.Utf8,
                "open": pl.Float64,
                "high": pl.Float64,
                "low": pl.Float64,
                "close": pl.Float64,
                "volume": pl.Int64,
            }
        )
    return pl.concat(frames).unique(["ts_event", "symbol"]).sort("ts_event")


def es_front_month_daily(root: Path, start: date, end: date) -> pl.DataFrame:
    """Daily ES bars from the highest-volume outright contract each session.

    Columns: date, symbol, open, high, low, close, volume, minutes. The open is the first minute of
    the session for that contract and the close is the last. A session is the CME trade date:
    the Globex day runs 17:00 Central to 17:00 Central the next day.
    """
    minutes = _read_minutes(_files(root, ES_DIR_GLOB, start, end))
    minutes = minutes.filter(pl.col("symbol").str.contains(OUTRIGHT.pattern))
    # CME trade date: the Globex day starts at 17:00 Central, so 17:00 CT rolls to the next date.
    minutes = minutes.with_columns(
        (
            pl.col("ts_event").dt.convert_time_zone("America/Chicago").dt.replace_time_zone(None)
            + pl.duration(hours=7)
        )
        .dt.date()
        .alias("date")
    )
    per_day = (
        minutes.group_by(["date", "symbol"])
        .agg(pl.col("volume").sum().alias("vol"))
        .sort(["date", "vol"], descending=[False, True])
        .group_by("date", maintain_order=True)
        .first()
        .select(["date", pl.col("symbol").alias("front")])
    )
    bars = (
        minutes.join(per_day, on="date")
        .filter(pl.col("symbol") == pl.col("front"))
        .sort("ts_event")
        .group_by("date", maintain_order=True)
        .agg(
            pl.col("symbol").first(),
            pl.col("open").first(),
            pl.col("high").max(),
            pl.col("low").min(),
            pl.col("close").last(),
            pl.col("volume").sum(),
            pl.len().alias("minutes"),
        )
        .filter((pl.col("date") >= start) & (pl.col("date") <= end))
        # Drop stray prints and the unfinished tail of the pull. A full Globex day is ~1380 minutes;
        # real half-days are still well above 300.
        .filter(pl.col("minutes") >= 300)
        .sort("date")
    )
    return bars


ALPACA_BARS = "https://data.alpaca.markets/v2/stocks/{symbol}/bars"


def spy_daily_alpaca(key_id: str, secret: str, start: date, end: date) -> pl.DataFrame:
    """SPY daily bars from Alpaca SIP, dividend and split adjusted (adjustment=all).

    Read-only and free on the current plan. Adjusted because a return series must not show
    dividend drops as losses.
    """
    import httpx

    headers = {"APCA-API-KEY-ID": key_id, "APCA-API-SECRET-KEY": secret}
    rows: list[dict] = []
    token: str | None = None
    with httpx.Client(timeout=30.0) as client:
        while True:
            params = {
                "timeframe": "1Day",
                "start": f"{start.isoformat()}T00:00:00Z",
                "end": f"{end.isoformat()}T23:59:59Z",
                "feed": "sip",
                "adjustment": "all",
                "limit": "10000",
            }
            if token:
                params["page_token"] = token
            resp = client.get(ALPACA_BARS.format(symbol="SPY"), params=params, headers=headers)
            resp.raise_for_status()
            doc = resp.json()
            rows.extend(doc.get("bars") or [])
            token = doc.get("next_page_token")
            if not token:
                break
    if not rows:
        raise ValueError("Alpaca returned no SPY bars for the window")
    df = pl.DataFrame(
        {
            "date": [date.fromisoformat(r["t"][:10]) for r in rows],
            "open": [float(r["o"]) for r in rows],
            "high": [float(r["h"]) for r in rows],
            "low": [float(r["l"]) for r in rows],
            "close": [float(r["c"]) for r in rows],
            "volume": [int(r["v"]) for r in rows],
        }
    )
    return df.unique("date").sort("date")
