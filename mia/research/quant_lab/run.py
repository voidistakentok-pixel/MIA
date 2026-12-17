"""Sealed research runner: develop, validate, and a single holdout read.

Protocol (per instrument):
- Grid search over Spec on the *validate* window only. Nothing about the holdout is looked at.
- The chosen spec is charged for the whole grid with DSR (multiple testing) and RAS (overfit bound).
- The holdout runs once. Its result, the frozen spec, and a hash of the spec are written to a
  sealed file. A second call refuses to run, so the holdout cannot be re-tuned against.
"""

from __future__ import annotations

import hashlib
import itertools
import json
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl

from mia.research.quant_lab.engine import (
    Spec,
    block_summary,
    rademacher,
    ras_sharpe,
    run,
)
from mia.research.validation import deflated_sharpe

TRADING_DAYS = 252

GRID_ALPHA = (1.0, 10.0, 100.0, 1000.0)
GRID_TURB = (True, False)


@dataclass(frozen=True)
class Protocol:
    name: str
    source: str  # data/quant/<file>.parquet
    develop: tuple[date, date]
    validate: tuple[date, date]
    holdout: tuple[date, date]


ES = Protocol(
    name="ES_front_month",
    source="es_daily.parquet",
    develop=(date(2010, 6, 7), date(2014, 12, 31)),
    validate=(date(2015, 1, 1), date(2019, 12, 31)),
    holdout=(date(2020, 1, 1), date(2026, 12, 31)),
)
SPY = Protocol(
    name="SPY_daily",
    source="spy_daily.parquet",
    develop=(date(2016, 1, 4), date(2017, 12, 31)),
    validate=(date(2018, 1, 1), date(2019, 12, 31)),
    holdout=(date(2020, 1, 1), date(2026, 12, 31)),
)
PROTOCOLS = {"es": ES, "spy": SPY}


def spec_hash(spec: Spec, proto: Protocol) -> str:
    payload = json.dumps(
        {
            "spec": asdict(spec),
            "protocol": proto.name,
            "grid": [GRID_ALPHA, GRID_TURB, "trend200", "hgb"],
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def _grid() -> list[Spec]:
    """Pre-registered candidate set. Changing it changes the multiple-testing penalty."""
    ridge = [
        Spec(alpha=a, turbulence_filter=t) for a, t in itertools.product(GRID_ALPHA, GRID_TURB)
    ]
    trend = [Spec(model="trend200", turbulence_filter=t) for t in GRID_TURB]
    hgb = [Spec(model="hgb", turbulence_filter=t) for t in GRID_TURB]
    return ridge + trend + hgb


def _window(dates: np.ndarray, lo: date, hi: date) -> np.ndarray:
    return (dates >= np.datetime64(lo)) & (dates <= np.datetime64(hi))


def _load(data_dir: Path, proto: Protocol) -> dict[str, np.ndarray]:
    df = pl.read_parquet(data_dir / "quant" / proto.source).sort("date")
    return {
        "date": df["date"].to_numpy(),
        "open": df["open"].to_numpy(),
        "high": df["high"].to_numpy(),
        "low": df["low"].to_numpy(),
        "close": df["close"].to_numpy(),
    }


def search(data_dir: Path, proto: Protocol) -> dict:
    """Score every spec on the validation window. Returns the chosen spec and its DSR and RAS."""
    d = _load(data_dir, proto)
    close, dates = d["close"], d["date"]
    vmask = _window(dates, *proto.validate)
    trials: list[dict] = []
    nets: list[np.ndarray] = []
    for spec in _grid():
        out = run(close, d["open"], d["high"], d["low"], spec)
        net, pos = out[:, 0], out[:, 2]
        r = net[vmask]
        s = block_summary(r, pos[vmask])
        trials.append({"spec": spec, "key": spec.key(), "sharpe": s["sharpe"], "summary": s})
        nets.append(r)
    best_i = max(range(len(trials)), key=lambda i: trials[i]["sharpe"] or -np.inf)
    best = trials[best_i]
    sr_per_period = np.array([(t["sharpe"] or 0.0) / np.sqrt(TRADING_DAYS) for t in trials])
    dsr = deflated_sharpe(nets[best_i], sr_per_period)
    matrix_ = np.column_stack(nets)
    complexity = rademacher(matrix_, n_sims=2000, seed=0)
    ras = ras_sharpe(
        observed_sr_per_period=float(sr_per_period[best_i]),
        complexity=complexity,
        n_periods=int(matrix_.shape[0]),
        n_strategies=len(trials),
        delta=0.05,
    )
    return {
        "chosen": best["key"],
        "spec": asdict(best["spec"]),
        "validate": best["summary"],
        "grid": [{"key": t["key"], "sharpe": t["sharpe"]} for t in trials],
        "dsr": {k: dsr[k] for k in ("probability", "sharpe", "benchmark_sharpe", "n_trials")},
        "ras": {
            "adjusted_sharpe_per_period": ras,
            "rademacher": complexity,
            "adjusted_sharpe_annual": ras * np.sqrt(252),
        },
    }


DSR_GATE = 0.95


def passes_gate(chosen: dict) -> tuple[bool, str]:
    """Holdout is spent only if the chosen spec clears DSR and RAS on the validation window."""
    if chosen["validate"]["sharpe"] is None or chosen["validate"]["sharpe"] <= 0:
        return False, "validate Sharpe not positive"
    if chosen["dsr"]["probability"] < DSR_GATE:
        return False, f"DSR {chosen['dsr']['probability']:.3f} < {DSR_GATE}"
    if chosen["ras"]["adjusted_sharpe_per_period"] <= 0:
        return False, "RAS-adjusted Sharpe not positive"
    return True, "passed"


def holdout(
    data_dir: Path, proto: Protocol, chosen: dict, sealed_dir: Path, force: bool = False
) -> dict:
    """One-time read of the holdout for a frozen spec. Refuses if already sealed."""
    sealed_dir.mkdir(parents=True, exist_ok=True)
    sealed = sealed_dir / f"{proto.name}_holdout.json"
    if sealed.exists() and not force:
        return json.loads(sealed.read_text())
    d = _load(data_dir, proto)
    spec = Spec(**chosen["spec"])
    out = run(d["close"], d["open"], d["high"], d["low"], spec)
    net, pred, pos = out[:, 0], out[:, 1], out[:, 2]
    hm = _window(d["date"], *proto.holdout)
    close = d["close"]
    bh = np.concatenate([close[1:] / close[:-1] - 1.0, [0.0]])
    result = {
        "protocol": proto.name,
        "spec_hash": spec_hash(spec, proto),
        "frozen_spec": chosen["spec"],
        "chosen_key": chosen["chosen"],
        "holdout_window": [proto.holdout[0].isoformat(), proto.holdout[1].isoformat()],
        "strategy": block_summary(net[hm], pos[hm]),
        "buy_and_hold": block_summary(bh[hm], np.ones(hm.sum())),
        "last_date": str(d["date"][hm][-1]),
        "chart": [
            {
                "date": str(d["date"][i]),
                "prediction": None if not np.isfinite(pred[i]) else float(pred[i]),
                "position": float(pos[i]),
            }
            for i in np.flatnonzero(hm)
        ],
    }
    sealed.write_text(json.dumps(result, indent=2))
    return result


def main() -> None:  # pragma: no cover - manual entry point
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("instrument", choices=list(PROTOCOLS))
    p.add_argument("--data", default="data")
    p.add_argument("--sealed", default="data/quant/sealed")
    args = p.parse_args()
    proto = PROTOCOLS[args.instrument]
    chosen = search(Path(args.data), proto)
    print(
        json.dumps(
            {k: chosen[k] for k in ("chosen", "validate", "dsr", "ras")}, indent=2, default=float
        )
    )
    ok, why = passes_gate(chosen)
    if not ok:
        print(f"HOLDOUT NOT RUN for {proto.name}: {why}")
        return
    res = holdout(Path(args.data), proto, chosen, Path(args.sealed))
    print(
        json.dumps(
            {k: res[k] for k in ("spec_hash", "strategy", "buy_and_hold")}, indent=2, default=float
        )
    )


if __name__ == "__main__":  # pragma: no cover
    main()
