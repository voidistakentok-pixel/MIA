"""15-minute intraday lab on the local ES front-month or SPY archive (no API calls).

Same protocol as run.py: search on the validation window only, charge the search with DSR and RAS,
read the sealed holdout once and only if the gate passes.

Candidate set and costs are fixed in code below before any intraday result is computed. Each bar
decides a long/flat position from data through that bar's close; it earns the next bar's return
only when the next bar is contiguous (no session break), so positions are flat across breaks.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import polars as pl

from mia.research.quant_lab.engine import _ridge_fit, rademacher, ras_sharpe
from mia.research.quant_lab.run import ES, SPY, Protocol, passes_gate
from mia.research.validation import expected_max_sharpe, probabilistic_sharpe

BAR_NS = 15 * 60 * 10**9
SESSIONS_PER_YEAR = 252
HALF_SPREAD_PTS = 0.125  # half of the ES 0.25-point tick, in index points (ES)
SLIPPAGE = 0.5e-4  # one-way, fraction of price, on top of the half spread
MOM_LOOKBACKS = (1, 4, 16, 64)  # 15m, 1h, 4h, 16h
VOL_WINDOW = 64
REFIT_SESSIONS = 20
TRAIN_SESSIONS = 60
MIN_TRAIN_ROWS = 1000
N_SIMS = 200
# Per protocol: (half-spread in price units, trials charged before this grid). ES: 12 daily and 6
# first-round bar-level trials (18). SPY: 12 daily and 4 overnight (16). Each grid charges all 10
# of its candidates on top, as the ES round 2 did.
INSTRUMENTS = {
    "ES_front_month": (HALF_SPREAD_PTS, 18),
    "SPY_daily": (0.01, 16),  # one full cent, conservative for a 1-cent quote
}


@dataclass(frozen=True)
class Cand:
    name: str
    kind: str  # "mom" / "rev" on bars, "ridge", or "sess_mom" / "sess_rev" on sessions
    lookback: int = 1  # bars for mom/rev, sessions for sess_mom/sess_rev
    alpha: float = 0.0  # ridge penalty, for ridge


# Pre-registered candidate set (2026-12-17). Changing it changes the multiple-testing penalty.
CANDIDATES = (
    Cand("mom_1h", "mom", lookback=4),
    Cand("mom_4h", "mom", lookback=16),
    Cand("mom_16h", "mom", lookback=64),
    Cand("rev_15m", "rev", lookback=1),
    Cand("rev_1h", "rev", lookback=4),
    Cand("ridge_multi", "ridge", alpha=100.0),
)

# Pre-registered low-turnover set (2026-12-17, before any run). The position is set once per
# session from completed sessions only, so it changes about once per session instead of every bar.
SESSION_CANDIDATES = (
    Cand("sess_mom_1d", "sess_mom", lookback=1),
    Cand("sess_rev_1d", "sess_rev", lookback=1),
    Cand("sess_mom_5d", "sess_mom", lookback=5),
    Cand("sess_mom_20d", "sess_mom", lookback=20),
)
ALL_CANDIDATES = CANDIDATES + SESSION_CANDIDATES


def to_15m(minute: pl.DataFrame) -> pl.DataFrame:
    """Aggregate the 1-minute front-month bars to 15-minute bars (bars with trades only)."""
    return (
        minute.sort("ts_event")
        .group_by_dynamic("ts_event", every="15m", period="15m", closed="left", label="left")
        .agg(
            pl.col("open").first(),
            pl.col("high").max(),
            pl.col("low").min(),
            pl.col("close").last(),
            pl.col("volume").sum(),
            pl.col("session").last(),
        )
        .rename({"ts_event": "ts"})
    )


def _features(bars: pl.DataFrame) -> dict:
    ts = bars["ts"].cast(pl.Int64).to_numpy()
    c = bars["close"].to_numpy().astype(float)
    v = bars["volume"].to_numpy().astype(float)
    session = bars["session"].to_numpy()
    n = len(c)

    gap_prev = np.ones(n, dtype=bool)
    gap_prev[1:] = np.diff(ts) != BAR_NS
    contig_next = np.zeros(n, dtype=bool)
    contig_next[:-1] = ~gap_prev[1:]

    lr = np.zeros(n)
    lr[1:] = np.log(c[1:] / c[:-1])
    lr[gap_prev] = 0.0
    ret_next = np.zeros(n)
    ret_next[:-1] = c[1:] / c[:-1] - 1.0
    ret_next[~contig_next] = 0.0
    lr_next = np.full(n, np.nan)
    lr_next[:-1] = np.log(c[1:] / c[:-1])
    lr_next[~contig_next] = np.nan

    cum_lr = np.cumsum(lr)
    cum_gap = np.cumsum(gap_prev.astype(np.int64))
    mom: dict[int, np.ndarray] = {}
    for k in MOM_LOOKBACKS:
        out = np.full(n, np.nan)
        if k < n:
            ok = (cum_gap[k:] - cum_gap[:-k]) == 0
            out[k:] = np.where(ok, cum_lr[k:] - cum_lr[:-k], np.nan)
        mom[k] = out

    lv = np.log1p(v)
    w = VOL_WINDOW
    volz = np.full(n, np.nan)
    if n > w:
        cs = np.concatenate([[0.0], np.cumsum(lv)])
        cs2 = np.concatenate([[0.0], np.cumsum(lv * lv)])
        mean = (cs[w:] - cs[:-w]) / w
        var = np.maximum((cs2[w:] - cs2[:-w]) / w - mean * mean, 1e-12)
        volz[w - 1 :] = (lv[w - 1 :] - mean) / np.sqrt(var)

    codes, first = np.unique(session, return_index=True)
    sess_start = np.sort(first)
    return {
        "c": c,
        "session": session,
        "contig_next": contig_next,
        "ret_next": ret_next,
        "lr_next": lr_next,
        "mom": mom,
        "volz": volz,
        "sess_start": sess_start,
        "n": n,
    }


def _ridge_predict(f: dict, alpha: float) -> np.ndarray:
    """Causal ridge: refit every REFIT_SESSIONS on the trailing TRAIN_SESSIONS of labelled bars.

    Bar s's label (the next bar's return) is known at bar s+1, so a refit at session start t0
    trains on bars s <= t0 - 2 only.
    """
    n = f["n"]
    X = np.column_stack([f["mom"][k] for k in MOM_LOOKBACKS] + [f["volz"]])
    y = f["lr_next"]
    ss = f["sess_start"]
    nsess = len(ss)
    pred = np.full(n, np.nan)
    for k in range(REFIT_SESSIONS, nsess, REFIT_SESSIONS):
        t0 = int(ss[k])
        t1 = int(ss[k + REFIT_SESSIONS]) if k + REFIT_SESSIONS < nsess else n
        lo = int(ss[max(0, k - TRAIN_SESSIONS)])
        idx = np.arange(lo, t0 - 1)
        ok = np.isfinite(X[idx]).all(axis=1) & np.isfinite(y[idx])
        if ok.sum() < MIN_TRAIN_ROWS:
            continue
        xt = X[idx][ok]
        mu = xt.mean(axis=0)
        sd = xt.std(axis=0)
        sd[sd == 0] = 1.0
        coef = _ridge_fit((xt - mu) / sd, y[idx][ok], alpha)
        pred[t0:t1] = coef[0] + ((X[t0:t1] - mu) / sd) @ coef[1:]
    return pred


def _session_return(f: dict, lookback: int) -> np.ndarray:
    """Log return over the `lookback` completed sessions before each bar's session.

    Session k's value uses closes of sessions k-1-lookback..k-1 only, so it is known at k's open.
    """
    ss = f["sess_start"]
    n = f["n"]
    last = np.append(ss[1:] - 1, n - 1)
    close_last = f["c"][last]
    nsess = len(ss)
    sig = np.full(nsess, np.nan)
    for k in range(lookback + 1, nsess):
        sig[k] = math.log(close_last[k - 1] / close_last[k - 1 - lookback])
    counts = np.diff(np.append(ss, n))
    return np.repeat(sig, counts)


def _predict(cand: Cand, f: dict) -> np.ndarray:
    if cand.kind == "mom":
        return f["mom"][cand.lookback]
    if cand.kind == "rev":
        return -f["mom"][cand.lookback]
    if cand.kind == "ridge":
        return _ridge_predict(f, cand.alpha)
    if cand.kind == "sess_mom":
        return _session_return(f, cand.lookback)
    if cand.kind == "sess_rev":
        return -_session_return(f, cand.lookback)
    raise ValueError(cand.kind)


def _backtest(
    f: dict, pred: np.ndarray, half_spread: float = HALF_SPREAD_PTS
) -> tuple[np.ndarray, np.ndarray]:
    c = f["c"]
    ok = np.isfinite(pred) & f["contig_next"]
    pos = np.where(ok & (pred > 0), 1.0, 0.0)
    prev = np.concatenate([[0.0], pos[:-1]])
    cost = np.abs(pos - prev) * (half_spread / c + SLIPPAGE)
    net = pos * f["ret_next"] - cost
    return pos, net


def _metrics(net: np.ndarray, pos: np.ndarray, ppy: float) -> dict:
    sd = float(net.std(ddof=1))
    sharpe = float(net.mean() / sd * math.sqrt(ppy)) if sd > 0 else 0.0
    eq = np.cumprod(1.0 + net)
    years = net.size / ppy
    curve = np.concatenate([[1.0], eq])
    dd = float((curve / np.maximum.accumulate(curve) - 1.0).min())
    cagr = float(eq[-1] ** (1.0 / years) - 1.0) if eq[-1] > 0 else -1.0
    entries = int(np.sum(np.diff(np.concatenate([[0.0], pos])) > 0))
    return {
        "bars": int(net.size),
        "sharpe": sharpe,
        "cagr": cagr,
        "total_return": float(eq[-1] - 1.0),
        "max_drawdown": dd,
        "exposure": float(pos.mean()),
        "trades_per_year": entries / years,
        "volatility": sd * math.sqrt(ppy),
    }


def _mask(session: np.ndarray, lo, hi) -> np.ndarray:
    return (session >= np.datetime64(lo)) & (session <= np.datetime64(hi))


def _ppy(mask: np.ndarray, session: np.ndarray) -> float:
    sessions = np.unique(session[mask]).size
    return float(mask.sum()) / (sessions / SESSIONS_PER_YEAR)


def _buy_and_hold(f: dict) -> tuple[np.ndarray, np.ndarray]:
    pos = f["contig_next"].astype(float)
    return pos, pos * f["ret_next"]


def search(bars: pl.DataFrame, proto: Protocol = ES) -> dict:
    """Score every candidate on the validation window and charge the search with DSR and RAS."""
    half_spread, prior = INSTRUMENTS[proto.name]
    f = _features(bars)
    mask = _mask(f["session"], *proto.validate)
    ppy = _ppy(mask, f["session"])
    trials: list[dict] = []
    nets: list[np.ndarray] = []
    for cand in ALL_CANDIDATES:
        pos, net = _backtest(f, _predict(cand, f), half_spread)
        trials.append({"cand": cand.name, "summary": _metrics(net[mask], pos[mask], ppy)})
        nets.append(net[mask])
    sharpes = np.array([t["summary"]["sharpe"] for t in trials])
    sr_bar = sharpes / math.sqrt(ppy)
    best = int(np.argmax(sharpes))
    # Charge every trial so far: the prior trials from earlier rounds plus this grid.
    n_total = prior + len(ALL_CANDIDATES)
    benchmark = expected_max_sharpe(n_total, float(sr_bar.var(ddof=1)))
    dsr = probabilistic_sharpe(nets[best], benchmark_sr=benchmark)
    dsr["benchmark_sharpe"] = benchmark
    dsr["n_trials"] = n_total
    matrix_ = np.column_stack(nets)
    complexity = rademacher(matrix_, n_sims=N_SIMS, seed=0)
    ras = ras_sharpe(
        observed_sr_per_period=float(sr_bar[best]),
        complexity=complexity,
        n_periods=int(matrix_.shape[0]),
        n_strategies=n_total,
        delta=0.05,
    )
    bh_pos, bh_net = _buy_and_hold(f)
    return {
        "protocol": proto.name,
        "chosen": trials[best]["cand"],
        "validate": trials[best]["summary"],
        "grid": [{"cand": t["cand"], "sharpe": t["summary"]["sharpe"]} for t in trials],
        "buy_and_hold_validate": _metrics(bh_net[mask], bh_pos[mask], ppy),
        "periods_per_year": ppy,
        "dsr": {k: dsr[k] for k in ("probability", "sharpe", "benchmark_sharpe", "n_trials")},
        "ras": {
            "adjusted_sharpe_per_period": ras,
            "rademacher": complexity,
            "adjusted_sharpe_annual": ras * math.sqrt(ppy),
        },
    }


def spec_hash(proto: Protocol) -> str:
    half_spread, prior = INSTRUMENTS[proto.name]
    payload = json.dumps(
        {
            "candidates": [c.__dict__ for c in ALL_CANDIDATES],
            "prior_trials": prior,
            "costs": [half_spread, SLIPPAGE],
            "features": [list(MOM_LOOKBACKS), VOL_WINDOW, REFIT_SESSIONS, TRAIN_SESSIONS],
            "protocol": proto.name,
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def holdout(bars: pl.DataFrame, chosen: dict, sealed_dir: Path, proto: Protocol = ES) -> dict:
    """One-time holdout read for the frozen candidate. Refuses if already sealed."""
    sealed = sealed_dir / f"{proto.name}_intraday_holdout.json"
    if sealed.exists():
        raise RuntimeError(f"holdout already read: {sealed}")
    f = _features(bars)
    cand = next(c for c in ALL_CANDIDATES if c.name == chosen["chosen"])
    pos, net = _backtest(f, _predict(cand, f), INSTRUMENTS[proto.name][0])
    mask = _mask(f["session"], *proto.holdout)
    ppy = _ppy(mask, f["session"])
    bh_pos, bh_net = _buy_and_hold(f)
    result = {
        "protocol": proto.name,
        "spec_hash": spec_hash(proto),
        "frozen_candidate": chosen["chosen"],
        "holdout_window": [proto.holdout[0].isoformat(), proto.holdout[1].isoformat()],
        "strategy": _metrics(net[mask], pos[mask], ppy),
        "buy_and_hold": _metrics(bh_net[mask], bh_pos[mask], ppy),
        "last_session": str(f["session"][mask][-1]),
    }
    sealed.parent.mkdir(parents=True, exist_ok=True)
    sealed.write_text(json.dumps(result, indent=2))
    return result


def main(proto: Protocol = ES) -> None:  # pragma: no cover - manual entry point
    root = Path("data") / "quant"
    if proto is SPY:
        bars = to_15m(pl.read_parquet(root / "spy_1m_arcx.parquet"))
    else:
        bars = to_15m(pl.read_parquet(root / "es_1m_front.parquet"))
    res = search(bars, proto)
    print(json.dumps(res, indent=2, default=float))
    ok, why = passes_gate(res)
    if not ok:
        print(f"holdout NOT run: {why}")
        return
    print(json.dumps(holdout(bars, res, root / "sealed", proto), indent=2, default=float))


if __name__ == "__main__":  # pragma: no cover
    main()
