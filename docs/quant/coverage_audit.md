# Quant Research Lab: Databento coverage audit (step 2)

Status: **provisional**. Based on Databento's published dataset pages (checked 2026-12-16 UTC).
The live metadata run (`scripts/databento_audit.py`) has not happened yet because no
`MIA_DATABENTO_API_KEY` is set in `.env`. Its output overrides this page.

Requirement: ES and SPY, `ohlcv-1m`, 2000-01-01 to 2026-12-16 (development 2000–2019, sealed
holdout 2020–2026).

| Instrument | Dataset | Published start (ohlcv-1m) | Requirement start | Gap |
|---|---|---|---|---|
| ES (front-month and individual contracts) | GLBX.MDP3 | 2010-06-06 | 2000-01-01 | ~10.4 years, 2000-01-01 to 2010-06-05 |
| SPY | XNAS.ITCH and ARCX.PILLAR | 2018-05-01 | 2000-01-01 | ~18.3 years, 2000-01-01 to 2018-04-30 |
| SPY | DBEQ.BASIC, EQUS.MINI | not checked (2023 per the datasets page) | 2000-01-01 | larger |

## Decision

The brief says: if Databento cannot provide 2000–2026, stop after the audit and report which periods
and instruments are missing. Do not substitute another provider without approval. The lab therefore
stops here, before any ingestion or billable call.

Options for the owner:

1. Restrict the lab to what Databento covers: ES from 2010-06-06 and SPY from 2018-05-01. The
   development period would then be about 2010–2019 (train 2010–2014, validate 2015–2019) with a
   holdout of 2020–2026. This changes the brief's development window.
2. Approve a second source for the pre-2010 ES and pre-2018 SPY history. The source and its licence
   must be checked first.
3. Keep 2000–2026 and accept that the lab cannot run.

## Costs

No billable request has been made. Costs come from `metadata.get_cost` after the key is set. Fetching
the data later requires explicit authorisation.
