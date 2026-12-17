"""Budgeted Databento batch pulls for the market data lake.

Every job is priced with metadata.get_cost (free) before anything is submitted. The script refuses
to submit when the planned total, or the total already spent on this account, would pass
HARD_CAP_USD. Downloads go to data/databento/ (gitignored).

Usage:
    .venv/bin/python scripts/databento_pull.py            # dry run: prices only, submits nothing
    .venv/bin/python scripts/databento_pull.py --submit   # submit the batch jobs
    .venv/bin/python scripts/databento_pull.py --download JOB_ID ...
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import databento as db

from mia.config import get_settings

HARD_CAP_USD = 120.00  # the account's free credit limit; never exceed
TARGET_CAP_USD = 110.00  # planned total must stay under this, leaving a margin for estimate error
END = "2026-12-15"  # EQUS.MINI needs a live licence from 2026-12-15T05:00Z
LEDGER = Path("data/databento/ledger.json")

# Ordered by priority. Each job: dataset, symbols, stype, schema, start.
JOBS = [
    # GLBX.MDP3 needs a live subscription for the last day, so this job stops 2026-12-14.
    {"name": "ES_1m_2010", "dataset": "GLBX.MDP3", "symbols": ["ES.FUT"], "stype_in": "parent",
     "schema": "ohlcv-1m", "start": "2010-06-06", "end": "2026-12-14"},
    {"name": "SPY_1m_consolidated", "dataset": "EQUS.MINI", "symbols": ["SPY"],
     "stype_in": "raw_symbol", "schema": "ohlcv-1m", "start": "2023-03-28"},
    {"name": "ALL_US_EQUITIES_1d", "dataset": "EQUS.MINI", "symbols": ["ALL_SYMBOLS"],
     "stype_in": "raw_symbol", "schema": "ohlcv-1d", "start": "2023-03-28"},
    {"name": "ALL_US_EQUITIES_1m_recent", "dataset": "EQUS.MINI", "symbols": ["ALL_SYMBOLS"],
     "stype_in": "raw_symbol", "schema": "ohlcv-1m", "start": "2026-08-14"},
    # SPY 1m from NYSE Arca, full 2018–2026 window. Priced at $1.19.
    {"name": "SPY_1m_arcx_2018", "dataset": "ARCX.PILLAR", "symbols": ["SPY"],
     "stype_in": "raw_symbol", "schema": "ohlcv-1m", "start": "2018-05-01", "end": "2026-12-15"},
]


def _client() -> db.Historical:
    secret = get_settings().databento_api_key
    if secret is None:
        sys.exit("MIA_DATABENTO_API_KEY is not set in .env")
    return db.Historical(secret.get_secret_value())


def _committed(client: db.Historical, ledger: dict) -> float:
    """Billed cost of all batch jobs, plus estimates for ledger jobs not yet billed."""
    jobs = {j["id"]: j for j in client.batch.list_jobs(states="queued,processing,done")}
    total = sum(float(j.get("cost_usd") or 0) for j in jobs.values())
    for entry in ledger["jobs"]:
        job = jobs.get(entry["job_id"])
        if job is not None and job.get("cost_usd") is None:
            total += entry["estimate_usd"]
    return round(total, 2)


def _load_ledger() -> dict:
    return json.loads(LEDGER.read_text()) if LEDGER.exists() else {"jobs": []}


def _save_ledger(ledger: dict) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    LEDGER.write_text(json.dumps(ledger, indent=2))


def price(client: db.Historical) -> list[dict]:
    priced = []
    for job in JOBS:
        usd = float(client.metadata.get_cost(
            dataset=job["dataset"], symbols=job["symbols"], stype_in=job["stype_in"],
            schema=job["schema"], start=job["start"], end=job.get("end", END),
        ))
        priced.append({**job, "estimate_usd": round(usd, 2)})
    return priced


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--submit", action="store_true")
    parser.add_argument("--download", nargs="*", default=None)
    args = parser.parse_args()
    client = _client()

    if args.download is not None:
        out = Path("data/databento")
        for job_id in args.download:
            client.batch.download(job_id=job_id, output_dir=out)
        return 0

    priced = price(client)
    ledger = _load_ledger()
    spent = _committed(client, ledger)
    submitted = {e["name"] for e in ledger["jobs"]}
    remaining = round(sum(j["estimate_usd"] for j in priced if j["name"] not in submitted), 2)
    for j in priced:
        print(f"{j['name']:28} {j['dataset']:12} {j['schema']:8} from {j['start']}  "
              f"${j['estimate_usd']:.2f}")
    print(f"committed ${spent:.2f}; still to submit ${remaining:.2f}; "
          f"target ${TARGET_CAP_USD:.2f}; hard cap ${HARD_CAP_USD:.2f}")

    if spent + remaining > TARGET_CAP_USD:
        print("REFUSED: planned total would exceed the target cap", file=sys.stderr)
        return 1
    if not args.submit:
        print("dry run: nothing submitted (pass --submit)")
        return 0

    for j in priced:
        if j["name"] in submitted:
            print(f"skip {j['name']}: already submitted")
            continue
        now = _committed(client, ledger)
        if now + j["estimate_usd"] > HARD_CAP_USD:
            print(f"STOP before {j['name']}: would exceed the hard cap", file=sys.stderr)
            break
        resp = client.batch.submit_job(
            dataset=j["dataset"], symbols=j["symbols"], stype_in=j["stype_in"],
            schema=j["schema"], start=j["start"], end=j.get("end", END), split_duration="month",
            encoding="dbn", compression="zstd",
        )
        entry = {"name": j["name"], "job_id": resp.get("id"), "estimate_usd": j["estimate_usd"],
                 "state": resp.get("state")}
        ledger["jobs"].append(entry)
        _save_ledger(ledger)
        print(f"submitted {j['name']}: job {entry['job_id']} state={entry['state']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
