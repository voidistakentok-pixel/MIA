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
