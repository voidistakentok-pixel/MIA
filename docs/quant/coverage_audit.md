# Quant Research Lab: Databento coverage audit (step 2)

Status: **final**, from the live metadata run of `scripts/databento_audit.py` on 2026-12-16 UTC.
Only free metadata calls were made (`metadata.get_dataset_range`, `metadata.get_cost`). No data was
downloaded and no billable request was made.

Requirement: ES and SPY, `ohlcv-1m`, 2000-01-01 to 2026-12-16 (development 2000–2019, sealed
holdout 2020–2026).

## Coverage found

| Instrument | Dataset | Databento ohlcv-1m start | Requirement start | Missing |
|---|---|---|---|---|
| ES (futures, individual contracts) | GLBX.MDP3 | 2010-06-06 | 2000-01-01 | 2000-01-01 to 2010-06-05 |
| SPY | XNAS.ITCH | 2018-05-01 | 2000-01-01 | 2000-01-01 to 2018-04-30 |
| SPY | ARCX.PILLAR | 2018-05-01 | 2000-01-01 | 2000-01-01 to 2018-04-30 |
| SPY | EQUS.MINI, DBEQ.BASIC | 2023-03-28 | 2000-01-01 | 2000-01-01 to 2023-03-27 |

Both ES and SPY are missing their 2000–2009 / 2000–2018 history. The brief's stop condition applies:
2000–2026 is not available, so the lab stops here before any ingestion.

## Estimated cost of the available windows

Estimates from `metadata.get_cost` (ohlcv-1m, full available window to 2026-12-16):

| Pull | Dataset | Estimate |
|---|---|---|
| ES from 2010-06-06 | GLBX.MDP3 | $32.26 |
| SPY from 2018-05-01 | XNAS.ITCH | $1.02 |
| SPY from 2018-05-01 (alternative venue) | ARCX.PILLAR | $1.19 |
| SPY from 2023-03-28 (consolidated) | EQUS.MINI | $0.30 |

All of these are far below the $120 limit. Nothing has been downloaded.

## Decision needed

1. **Restrict to what Databento covers.** ES from 2010-06-06 works: train 2010–2014, validate
   2015–2019, holdout 2020–2026. **SPY does not work on this option**: it has only about 1.7 years
   (2018-05-01 to 2019-12-31) before the sealed holdout starts, so a train/validate split is not
   possible. SPY would need a second source for its pre-2018 history, or its development window
   would have to be shortened and the result would be weak evidence.
2. **Approve a second source** for the pre-2010 ES and pre-2018 SPY history. Its licence and
   coverage must be checked before any use.
3. **Keep 2000–2026 and accept that the lab cannot run.**

## Spending guard

Any future pull must call `metadata.get_cost` first and refuse to run if the cumulative estimate
would take the total above the $120 limit. Fetching the data needs explicit authorisation.

## Purchased (step 3)

Submitted 2026-12-16 with `scripts/databento_pull.py --submit`. Estimated total $104.90, under the $110 target and the $120 limit. Costs are billed when each job completes. The job ledger is `data/databento/ledger.json` (gitignored).

| Job | Dataset | Schema | Window (end exclusive) | Estimate | Job ID |
|---|---|---|---|---|---|
| ES_1m_2010 | GLBX.MDP3 (`ES.FUT`) | ohlcv-1m | 2010-06-06 → 2026-12-14 | $32.23 | GLBX-20261216-L7BWSQSPFN |
| SPY_1m_consolidated | EQUS.MINI | ohlcv-1m | 2023-03-28 → 2026-12-15 | $0.30 | EQUS-20261216-BDQW3LJQGA |
| ALL_US_EQUITIES_1d | EQUS.MINI | ohlcv-1d | 2023-03-28 → 2026-12-15 | $13.53 | EQUS-20261216-B9LDYWCBVP |
| ALL_US_EQUITIES_1m_recent | EQUS.MINI | ohlcv-1m | 2026-08-14 → 2026-12-15 | $58.84 | EQUS-20261216-X3VC48BRWH |

Coverage gaps this buys:

- **ES 1-minute** from 2010 to 2026-12-13. The last day (2026-12-14) is missing; it costs cents to add later.
- **SPY 1-minute** (consolidated) only from 2023-03-28. Pre-2023 SPY minutes were not bought: venue-only feeds are not consolidated, and the full-universe pull was far over budget.
- **Daily SPY** is covered from 2023-03-28 by the all-equities daily job. Earlier SPY daily history needs a separate pull.
- **The 2026 minute data** for the whole US equity universe starts 2026-08-14 and ends 2026-12-14.

EQUS.MINI jobs stop before 2026-12-15 05:00 UTC, when the dataset requires a live licence. The Databento error for later end dates was a 403.

### Status and data notes

All four jobs finished and were downloaded to `data/databento/` (about 1.6 GB, 309 files). The
ledger is `data/databento/ledger.json`. Databento's job list does not return billed cost, so the
spend figure stays at the estimate ($104.90) until the Databento portal confirms it.

The ES file uses parent symbology (`ES.FUT`). About 12% of rows are calendar spreads such as
`ESM0-ESU0`. Keep only outright contracts (symbols without `-`) and build the front-month series
from them. The SPY and all-equities files use raw symbols and need no such filter.

## Re-check 2026-12-17 (free calls only)

- Databento `metadata.get_dataset_range` for `ohlcv-1d` matches the 1-minute starts above: GLBX.MDP3 2010-06-06, XNAS.ITCH and ARCX.PILLAR 2018-05-01, EQUS.MINI and DBEQ.BASIC 2023-03-28. No Databento dataset in this list reaches 2000 for ES or SPY.
- Local files in `data/databento/` cover the same windows as the ledger: ES 1m from 2010-06-06, all-equities daily and SPY 1m from 2023-03-28, recent all-equities 1m from 2026-08-14.
- Alpaca SIP `SPY` 1Day bars start 2016-01-04 (IEX from 2018-11-01). Alpaca cannot fill SPY 2000–2015.
- Neon `market_prices` holds SPY daily only from 2020-07-27.

Result: SPY 2000–2019 is not available from any source in use, and ES before 2010-06-06 is not available from Databento. The lab stays stopped until the user picks one of the options above.
