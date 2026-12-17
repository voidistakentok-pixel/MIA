"""Overnight versus intraday split of the ES session (no API calls, local 1m archive).

Each ET session is split into two legs: the overnight leg (regular-session close to next regular-
session open) and the intraday leg (regular-session open to close). A position is held in one leg
only, is decided from completed sessions, and pays 2 fills per session it is held. Same protocol as
run.py and intraday.py: search on the validation window only, charge the search with DSR and RAS,
read the sealed holdout once and only if the gate passes.

Candidate set and costs are fixed below before any overnight result is computed.
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from dataclasses import dataclass
from datetime import time
from pathlib import Path

import numpy as np
import polars as pl

from mia.research.quant_lab.engine import rademacher, ras_sharpe
from mia.research.quant_lab.intraday import HALF_SPREAD_PTS, N_SIMS, SLIPPAGE
from mia.research.quant_lab.run import ES, SPY, Protocol, passes_gate
from mia.research.validation import expected_max_sharpe, probabilistic_sharpe

SESSIONS_PER_YEAR = 252
RTH_START = time(9, 30)
RTH_END = time(16, 0)
FIRST_BAR_BY = time(9, 35)  # a session needs a regular-session bar by 09:35 ...
LAST_BAR_FROM = time(15, 55)  # ... and one at or after 15:55, so its open and close are real
MAX_OVERNIGHT_GAP_DAYS = 4  # an overnight leg may not span a data gap longer than a long weekend
# Trials already charged to each protocol's holdout. ES: 12 daily, 6 bar-level and 10 session-level
# intraday (28). SPY: 12 daily (the daily grid). Each overnight grid adds its own 4.
PRIOR_TRIALS = {"ES_front_month": 28, "SPY_daily": 12}
# Half-spread in price units per instrument and one-way slippage as a fraction of price. SPY quotes
# a 1-cent spread, so a full cent is charged as the half-spread: conservative by design.
COSTS = {
    "ES_front_month": (HALF_SPREAD_PTS, SLIPPAGE),
    "SPY_daily": (0.01, SLIPPAGE),
}


@dataclass(frozen=True)
class Cand:
    name: str
    leg: str  # "overnight" (RTH close -> next RTH open) or "intraday" (RTH open -> RTH close)
    rule: str  # "always", or "after_down" / "after_up" on the prior session's intraday return


# Pre-registered candidate set (2026-12-17, before any overnight result). Changing it changes the
# multiple-testing penalty.
CANDIDATES = (
    Cand("on_always", "overnight", "always"),
    Cand("on_after_down", "overnight", "after_down"),
    Cand("on_after_up", "overnight", "after_up"),
    Cand("id_always", "intraday", "always"),
)


def daily_sessions(d: pl.DataFrame) -> pl.DataFrame:
    """Session open and close from daily OHLC bars (SPY). Uses adjusted open and close."""
    return d.sort("date").select("date", rth_open=pl.col("open"), rth_close=pl.col("close"))


def sessions(minute: pl.DataFrame) -> pl.DataFrame:
    """Regular-session open and close per ET calendar date, from the 1m front-month bars.

    Sessions without a first bar by FIRST_BAR_BY or a last bar from LAST_BAR_FROM are dropped.
    """
    local = minute.with_columns(
        ts=pl.col("ts_event").dt.convert_time_zone("America/New_York")
    ).with_columns(date=pl.col("ts").dt.date(), tod=pl.col("ts").dt.time())
    rth = (
        local.filter((pl.col("tod") >= RTH_START) & (pl.col("tod") < RTH_END))
        .sort("ts_event")
        .group_by("date", maintain_order=True)
        .agg(
            pl.col("open").first().alias("rth_open"),
            pl.col("close").last().alias("rth_close"),
            pl.col("tod").first().alias("first_tod"),
            pl.col("tod").last().alias("last_tod"),
        )
    )
    return (
        rth.filter((pl.col("first_tod") <= FIRST_BAR_BY) & (pl.col("last_tod") >= LAST_BAR_FROM))
        .sort("date")
        .select("date", "rth_open", "rth_close")
    )


def _legs(s: pl.DataFrame, half_spread: float = HALF_SPREAD_PTS, slip: float = SLIPPAGE) -> dict:
    o = s["rth_open"].to_numpy().astype(float)
    c = s["rth_close"].to_numpy().astype(float)
    n = o.size
    on_gross = np.zeros(n)
    on_cost = np.zeros(n)
    on_gross[1:] = o[1:] / c[:-1] - 1.0
    on_cost[1:] = half_spread / c[:-1] + half_spread / o[1:] + 2 * slip
    # Overnight legs that span a data gap are not overnight: drop them from every candidate.
    gap = np.zeros(n, dtype=bool)
    days = np.diff(s["date"].to_numpy()).astype("timedelta64[D]").astype(int)
    gap[1:] = days > MAX_OVERNIGHT_GAP_DAYS
    on_gross[gap] = np.nan
    id_gross = c / o - 1.0
    id_cost = half_spread / o + half_spread / c + 2 * slip
    prev_id = np.zeros(n)  # prior session's regular-session return, known at that close
    prev_id[1:] = c[:-1] / o[:-1] - 1.0
    close_to_close = np.zeros(n)
    close_to_close[1:] = c[1:] / c[:-1] - 1.0
    return {
        "date": s["date"].to_numpy(),
        "overnight": (on_gross, on_cost),
        "intraday": (id_gross, id_cost),
        "prev_id": prev_id,
        "close_to_close": close_to_close,
    }


def _position(cand: Cand, f: dict) -> np.ndarray:
    n = f["date"].size
    if cand.rule == "always":
        pos = np.ones(n)
    elif cand.rule == "after_down":
        pos = (f["prev_id"] < 0).astype(float)
    elif cand.rule == "after_up":
        pos = (f["prev_id"] > 0).astype(float)
    else:
        raise ValueError(cand.rule)
    return pos


def _backtest(cand: Cand, f: dict) -> tuple[np.ndarray, np.ndarray]:
    gross, cost = f[cand.leg]
    pos = _position(cand, f)
    # The overnight leg of session k needs a finite return, which excludes session 0 and gaps.
    if cand.leg == "overnight":
        pos = np.where(np.isfinite(gross), pos, 0.0)
    net = np.where(pos > 0, pos * (np.nan_to_num(gross) - cost), 0.0)
    return pos, net


def _mask(dates: np.ndarray, lo, hi) -> np.ndarray:
    return (dates >= np.datetime64(lo)) & (dates <= np.datetime64(hi))


def _summary(net: np.ndarray, pos: np.ndarray) -> dict:
    sd = float(net.std(ddof=1))
    sharpe = float(net.mean() / sd * math.sqrt(SESSIONS_PER_YEAR)) if sd > 0 else 0.0
    eq = np.cumprod(1.0 + net)
    years = net.size / SESSIONS_PER_YEAR
    curve = np.concatenate([[1.0], eq])
    dd = float((curve / np.maximum.accumulate(curve) - 1.0).min())
    cagr = float(eq[-1] ** (1.0 / years) - 1.0) if eq[-1] > 0 else -1.0
    fills = 2.0 * float(pos.sum())
    return {
        "sessions": int(net.size),
        "sharpe": sharpe,
        "cagr": cagr,
        "total_return": float(eq[-1] - 1.0),
        "max_drawdown": dd,
        "exposure": float(pos.mean()),
        "fills_per_year": fills / years,
        "volatility": sd * math.sqrt(SESSIONS_PER_YEAR),
    }


def search(sess: pl.DataFrame, proto: Protocol = ES) -> dict:
    """Score every candidate on the validation window and charge the search with DSR and RAS.

    `sess` is the session frame from `sessions` (ES, 1m bars) or `daily_sessions` (SPY).
    """
    half_spread, slip = COSTS[proto.name]
    f = _legs(sess, half_spread, slip)
    mask = _mask(f["date"], *proto.validate)
    trials, nets = [], []
    for cand in CANDIDATES:
        pos, net = _backtest(cand, f)
        trials.append({"cand": cand.name, "summary": _summary(net[mask], pos[mask])})
        nets.append(net[mask])
    sharpes = np.array([t["summary"]["sharpe"] for t in trials])
    sr_bar = sharpes / math.sqrt(SESSIONS_PER_YEAR)
    best = int(np.argmax(sharpes))
    n_total = PRIOR_TRIALS[proto.name] + len(CANDIDATES)
    benchmark = expected_max_sharpe(n_total, float(sr_bar.var(ddof=1)))
    dsr = probabilistic_sharpe(nets[best], benchmark_sr=benchmark)
    matrix_ = np.column_stack(nets)
    complexity = rademacher(matrix_, n_sims=N_SIMS, seed=0)
    ras = ras_sharpe(
        observed_sr_per_period=float(sr_bar[best]),
        complexity=complexity,
        n_periods=int(matrix_.shape[0]),
        n_strategies=n_total,
        delta=0.05,
    )
    bh = f["close_to_close"]
    return {
        "protocol": proto.name,
        "chosen": trials[best]["cand"],
        "validate": trials[best]["summary"],
        "grid": [{"cand": t["cand"], "sharpe": t["summary"]["sharpe"]} for t in trials],
        "buy_and_hold_validate": _summary(bh[mask], np.ones(int(mask.sum()))),
        "periods_per_year": SESSIONS_PER_YEAR,
        "dsr": {
            "probability": dsr["probability"],
            "sharpe": dsr["sharpe"],
            "benchmark_sharpe": benchmark,
            "n_trials": n_total,
        },
        "ras": {
            "adjusted_sharpe_per_period": ras,
            "rademacher": complexity,
            "adjusted_sharpe_annual": ras * math.sqrt(SESSIONS_PER_YEAR),
        },
    }


def spec_hash(proto: Protocol) -> str:
    payload = json.dumps(
        {
            "candidates": [c.__dict__ for c in CANDIDATES],
            "prior_trials": PRIOR_TRIALS[proto.name],
            "costs": list(COSTS[proto.name]),
            "session": [
                RTH_START.isoformat(),
                RTH_END.isoformat(),
                FIRST_BAR_BY.isoformat(),
                LAST_BAR_FROM.isoformat(),
            ],
            "protocol": proto.name,
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def holdout(sess: pl.DataFrame, chosen: dict, sealed_dir: Path, proto: Protocol = ES) -> dict:
    """One-time holdout read for the frozen candidate. Refuses if already sealed."""
    sealed = sealed_dir / f"{proto.name}_overnight_holdout.json"
    if sealed.exists():
        raise RuntimeError(f"holdout already read: {sealed}")
    f = _legs(sess, *COSTS[proto.name])
    cand = next(c for c in CANDIDATES if c.name == chosen["chosen"])
    pos, net = _backtest(cand, f)
    mask = _mask(f["date"], *proto.holdout)
    result = {
        "protocol": proto.name,
        "spec_hash": spec_hash(proto),
        "frozen_candidate": chosen["chosen"],
        "holdout_window": [proto.holdout[0].isoformat(), proto.holdout[1].isoformat()],
        "strategy": _summary(net[mask], pos[mask]),
        "buy_and_hold": _summary(f["close_to_close"][mask], np.ones(int(mask.sum()))),
        "last_session": str(f["date"][mask][-1]),
    }
    sealed.parent.mkdir(parents=True, exist_ok=True)
    sealed.write_text(json.dumps(result, indent=2))
    return result


def main() -> None:  # pragma: no cover - manual entry point
    root = Path("data")
    proto = SPY if "--spy" in sys.argv else ES
    if proto is SPY:
        sess = daily_sessions(pl.read_parquet(root / "quant" / "spy_daily.parquet"))
    else:
        sess = sessions(pl.read_parquet(root / "quant" / "es_1m_front.parquet"))
    res = search(sess, proto)
    print(json.dumps(res, indent=2, default=float))
    ok, why = passes_gate(res)
    if not ok:
        print(f"holdout NOT run: {why}")
        return
    print(json.dumps(holdout(sess, res, root / "quant" / "sealed", proto), indent=2, default=float))


if __name__ == "__main__":  # pragma: no cover
    main()
