"""Databento coverage and cost audit for the Quant Research Lab (SPY and ES, ohlcv-1m).

Only metadata endpoints are called: list_datasets, get_dataset_range, get_cost and
get_billable_size. None of them downloads market data or creates a billable job. Timeseries and
batch endpoints are deliberately not used here.

Usage:
    (set MIA_DATABENTO_API_KEY in .env)  .venv/bin/python scripts/databento_audit.py > audit.json
"""

from __future__ import annotations

import json
import sys
from datetime import date

import databento as db

from mia.config import get_settings

WINDOW_START = "2000-01-01"
WINDOW_END = "2026-12-16"  # exclusive; datasets end at 2026-12-16 00:00 UTC
SCHEMA = "ohlcv-1m"
DATASETS = ["GLBX.MDP3", "XNAS.ITCH", "ARCX.PILLAR", "DBEQ.BASIC", "EQUS.MINI"]
TARGETS = {
    "ES": {"dataset": "GLBX.MDP3", "symbols": "ES.FUT", "stype_in": "parent"},
    "SPY_XNAS": {"dataset": "XNAS.ITCH", "symbols": "SPY", "stype_in": "raw_symbol"},
    "SPY_ARCX": {"dataset": "ARCX.PILLAR", "symbols": "SPY", "stype_in": "raw_symbol"},
    "SPY_EQUS": {"dataset": "EQUS.MINI", "symbols": "SPY", "stype_in": "raw_symbol"},
}


def _cost(client: db.Historical, dataset: str, symbols: str, stype_in: str, start: str, end: str):
    """Return estimated USD cost and billable bytes for a window, or the error text."""
    try:
        cost = client.metadata.get_cost(
            dataset=dataset, symbols=symbols, stype_in=stype_in, schema=SCHEMA,
            start=start, end=end,
        )
        size = client.metadata.get_billable_size(
            dataset=dataset, symbols=symbols, stype_in=stype_in, schema=SCHEMA,
            start=start, end=end,
        )
        return {"usd": round(float(cost), 4), "billable_bytes": int(size)}
    except Exception as exc:  # the API reports out-of-range windows as errors
        return {"error": f"{type(exc).__name__}: {exc}"}


def main() -> int:
    secret = get_settings().databento_api_key
    if secret is None:
        print("MIA_DATABENTO_API_KEY is not set in .env", file=sys.stderr)
        return 2
    client = db.Historical(secret.get_secret_value())
    out: dict = {"checked_on": date.today().isoformat(), "window": [WINDOW_START, WINDOW_END]}

    out["datasets_listed"] = client.metadata.list_datasets()
    out["dataset_ranges"] = {}
    for ds in DATASETS:
        try:
            rng = client.metadata.get_dataset_range(ds)
            out["dataset_ranges"][ds] = {
                "start": rng.get("start"), "end": rng.get("end"),
                "ohlcv_1m": (rng.get("schema") or {}).get(SCHEMA),
            }
        except Exception as exc:
            out["dataset_ranges"][ds] = {"error": f"{type(exc).__name__}: {exc}"}

    out["cost_estimates"] = {}
    for name, t in TARGETS.items():
        rng = out["dataset_ranges"].get(t["dataset"], {})
        avail = (rng.get("ohlcv_1m") or {}) if isinstance(rng, dict) else {}
        start = max(WINDOW_START, (avail.get("start") or WINDOW_START)[:10])
        out["cost_estimates"][name] = {
            "dataset": t["dataset"],
            "requested_window": _cost(client, t["dataset"], t["symbols"], t["stype_in"],
                                      WINDOW_START, WINDOW_END),
            "available_window": _cost(client, t["dataset"], t["symbols"], t["stype_in"],
                                      start, WINDOW_END),
            "available_window_start": start,
        }

    json.dump(out, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
