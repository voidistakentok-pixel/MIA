# Implementation status

Last updated: K7 closed (SEC contact secret confirmed by the scheduled run); PROVIDERS.md K16 note corrected. Earlier: Q22-19 statistics known-answer tests (396 tests pass). Earlier: K24 forecasting audit (GARCH seed look-ahead fixed, 387 tests pass). Earlier: K23 self-audit (pivot hindsight labelled). Earlier: section 22 item 18 (automated tests for major services) and section 17 security checklist done. Earlier: directive sections 16 to 22 checked (K21, K22 logged). Agent Desk gaps closed (K18: analog search over stored SPY closes and an alternative-explanations agent; K20: test added); equity pairs (P4-2) on split-adjusted closes; K16 resolved; K9 substitute universe recorded. Earlier: outstanding-work pass after Phase 12 (GoldAPI gold source, P4-5 technical and event study, gold vs real rates pair, equity blocked-reason fix). Phase 12 added scheduled ingestion, `/ws/live` update notices and `/metrics`. Phases 5 to 11 are committed (Phase 11 is `0544f77`). Phase 4 is the research laboratory; Phase 3 is the market engine and explorer API. Phase 2 sources with credentials-free access are live. This file is the task board. Update it when a task changes state.

## Task board

| ID | Task | Phase | State | Files |
|---|---|---|---|---|
| P0-1 | Repository assessment and architecture | 0 | Done | `docs/ARCHITECTURE.md` |
| P0-2 | Database design and planned table list | 0 | Done | `docs/DATABASE.md` |
| P0-3 | Provider inventory and licence checklist | 0 | Done (licences unverified) | `docs/PROVIDERS.md` |
| P1-1 | Python project, dependencies, lint and test config | 1 | Done | `pyproject.toml`, `uv.lock` |
| P1-2 | Settings and environment variables | 1 | Done | `mia/config.py`, `.env.example` |
| P1-3 | Logging (text or JSON) | 1 | Done | `mia/logging_config.py` |
| P1-4 | SQLAlchemy base, models, async session | 1 | Done | `mia/db/` |
| P1-5 | Alembic migrations, Phase 1 schema (5 tables) | 1 | Done | `database/migrations/`, `alembic.ini` |
| P1-6 | Parquet lake, content-addressed, DuckDB and Polars access | 1 | Done | `mia/storage/lake.py` |
| P1-7 | FastAPI app, `/health`, `/health/ready`, `mia-api` script | 1 | Done | `mia/api/` |
| P1-8 | Docker Compose for PostgreSQL + pgvector | 1 | Done. Verified on Colima (K1 closed) | `docker-compose.yml` |
| P1-9 | Tests: unit and integration against PostgreSQL | 1 | Done | `tests/` |
| P1-10 | Documentation set | 0-1 | Done | `docs/`, `README.md` |
| P2-1 | Provider adapter framework (rate limits, retries, raw store, replay) | 2 | Done | `mia/ingestion/base.py`, `http.py`, `raw_store.py`, `runner.py` |
| P2-2 | Bitemporal observation tables, writer, migration `0002` | 2 | Done | `mia/bitemporal.py`, `mia/ingestion/writer.py`, `database/migrations/versions/0002_ingestion.py` |
| P2-3 | SEC EDGAR company facts adapter | 2 | Done (live) | `mia/ingestion/sources/sec.py` |
| P2-4 | FRED and ALFRED adapter | 2 | Done (live). Vintage requests are windowed to stay under FRED's 2,000-vintage limit | `mia/ingestion/sources/fred.py` |
| P2-5 | US Treasury yield curve and CFTC TFF adapters | 2 | Done (live) | `mia/ingestion/sources/treasury.py`, `cftc.py` |
| P2-5b | BLS CPI, payrolls, unemployment adapter | 2 | Done (live) | `mia/ingestion/sources/bls.py` |
| P2-6 | First market-price provider (Alpaca daily bars) | 2 | Done (live: SPY, AAPL, MSFT) | `mia/ingestion/sources/alpaca.py` |
| P2-7 | Data quality checks table and monitor | 2 | Done | `mia/ingestion/quality.py` |
| P2-8 | CLI: `mia sources`, `ingest`, `replay`, `runs` | 2 | Done | `mia/cli.py` |
| P3-1 | Market tables: OHLCV, corporate actions, asset identifiers, index membership, feature definitions, migrations `0003` and `0004` | 3 | Done | `mia/db/models.py`, `database/migrations/versions/0003_market_engine.py`, `0004_versioned_actions.py` |
| P3-2 | Market writer: bitemporal prices, actions and memberships | 3 | Done | `mia/ingestion/market_writer.py`, `runner.py` |
| P3-3 | User-supplied CSV adapters (prices, actions, index membership) | 3 | Done (no real files loaded yet) | `mia/ingestion/sources/manual.py` |
| P3-4 | Adjustment (split and cash dividend, Float64 on read) and features (10 specs) | 3 | Done | `mia/market/adjust.py`, `mia/market/features.py` |
| P3-5 | Explorer API: listings, prices, actions, features, index members, coverage | 3 | Done | `mia/api/explorer.py`, `mia/market/queries.py` |
| P3-6 | Alpaca daily bars | 3 | Done (live) | `mia/ingestion/sources/alpaca.py` |
| P4-1 | Migration `0005`: research tables (runs, relationships, regimes) | 4 | Done | `database/migrations/versions/0005_research_outputs.py`, `mia/db/models.py` |
| P4-2 | Cross-asset association tests: Pearson, Spearman, partial correlation, mutual information, lead-lag, rolling correlation, HAC OLS | 4 | Done (11 computed, including 3 equity pairs on split-adjusted closes) | `mia/research/cross_asset.py`, `stats.py` |
| P4-3 | Pattern discovery: in-sample search, holdout confirmation, BH correction across all tests | 4 | Done | `mia/research/discovery.py`, `multiple_testing.py` |
| P4-4 | Regimes: stress Gaussian HMM (retrospective), macro rules (Sahm, inflation bands) | 4 | Done | `mia/research/regimes.py` |
| P4-5 | Technical analysis and event study | 4 | Done (SPY, AAPL, MSFT; 7 usable FOMC events per listing) | `mia/research/per_asset.py`, `technical.py`, `event_study.py` |
| P4-6 | Research runner, run records, CLI `mia research run|list`, API | 4 | Done | `mia/research/runner.py`, `mia/cli.py`, `mia/api/research.py` |
| P5-1 | Fundamentals, valuation, macro overview, yield curve, revisions, API | 5 | Done (commit `2236aea`) | `mia/fundamentals/`, `mia/api/` |
| P6-1 | Market events: Fed press releases, FOMC calendar, SEC 8-K, next-earnings estimate; bitemporal event store | 6 | Done (`85e47e5`) | `mia/events/`, `mia/ingestion/sources/` |
| P6-2 | Event intelligence: classification, entity resolution, graph, macro event study | 6 | Done (`64a3f2f`) | `mia/events/` |
| P6-3 | pgvector retrieval | 6 | Not built. Not needed by any implemented feature | none |
| P7-1 | Forecasting lab: purged walk-forward, benchmark-relative gates, HLN Diebold-Mariano with BH, inverse-MSE ensemble with conformal intervals, bitemporal forecast store, API and CLI | 7 | Done (`ebc88e7`) | `mia/forecasting/`, migration `0007` |
| P8-1 | Agent roster, evidence-bound orchestration, validation, research memory, API | 8 | Done (`73e6c10`) | `mia/agents/`, migration `0008` |
| P9-1 | Autonomous hypothesis loop: candidate generation, in-sample selection, holdout validation, monitoring | 9 | Done (`a089647`) | `mia/research/autonomous/`, migration `0009` |
| P10-1 | Read-only dashboard: React, TypeScript and Vite app with Plotly charts, text-only rendering, strict CSP, 20 sections | 10 | Done | `mia/web/src/`, `mia/api/dashboard.py` |
| P11-1 | API key, per-IP rate limits, audit log, security headers on `/api/*` | 11 | Done (`0544f77`) | `mia/api/security.py`, `mia/config.py`, `mia/api/app.py` |
| P11-2 | Intraday analytics (realized variance, bipower, jump share, time-of-day profile), synthetic bars only | 11 | Done (`0544f77`) | `mia/research/intraday.py` |
| P11-3 | Backup script with checksum; dump verified and tampered dump rejected | 11 | Done (`0544f77`) | `scripts/backup_db.sh` |
| P11-4 | Dependency audit (51 packages, no known vulnerabilities) | 11 | Done (`0544f77`) | `scripts/audit_dependencies.sh` |
| P11-5 | Dockerfile and `.dockerignore` | 11 | Done. Image built and run. The entrypoint starts as root only to fix volume ownership, then runs the app as UID 10001 (K1 closed) | `Dockerfile`, `docker-entrypoint.sh`, `.dockerignore` |
| P11-6 | More data, asset classes, further providers, cloud deployment | 11 | Deployed on a free route. API on Render free web service `mia-api` (`https://mia-api-4c80.onrender.com`, `/health/ready` ok). Database on Render free PostgreSQL `mia-database`, which expires 2027-01-13. Scheduler runs on GitHub Actions. GoldAPI added. `render.yaml` still describes paid plans and is not the live config | `render.yaml`, `docs/PROVIDERS.md` |
| P12-1 | Scheduled ingestion: `mia schedule run [--once]`, interval, retry with backoff, interrupted-run recovery, skips sources already running | 12 | Done | `mia/ingestion/scheduler.py`, `mia/cli.py` |
| P12-2 | Live update channel `/ws/live`: version notices only, optional key, connection cap, per-IP limit; dashboard banner | 12 | Done | `mia/api/live.py`, `mia/web/src/App.tsx` |
| P15-1 | Research Chat (directive section 15). Built as the Agent Desk (P8-1): retrieval of stored records, cited evidence keys, claim validation, no model-written text. Routing extended for historical analogs, evidence and alternative explanations, economic data and industries (`mia/agents/classifier.py`) | 15 | Done on the Agent Desk. Both gaps closed (K18). Analog search and alternative explanations are deterministic | `mia/agents/classifier.py`, `tests/unit/test_agents.py` |
| Q22-18 | Automated tests for major services (directive section 22, item 18). Added: dashboard API (`tests/integration/test_dashboard.py`), per-asset research (`tests/integration/test_per_asset.py`), Alpaca adapter (`tests/unit/test_alpaca_adapter.py`), event study (`tests/unit/test_event_study.py`), forecast models (`tests/unit/test_forecast_models.py`), CLI (`tests/unit/test_cli.py`). Full suite: 387 passed, 88% line coverage (later 396 passed, with `tests/unit/test_stats.py`). No module is at 0%. Lowest are network-bound runners and CLI handlers (autonomous runner 41%, CLI 45%) | 22 | Done | `tests/`, `mia/api/dashboard.py` |
| Q22-19 | Known-answer tests for the statistics behind validation decisions. `stats.py` and `multiple_testing.py` had no direct tests. Added: Benjamini-Hochberg, Holm and Bonferroni values (with NaN handling), lead-lag sign, Pearson interval, partial correlation, HAC regression, mutual information | 22 | Done | `tests/unit/test_stats.py` |
| S17-1 | Security checklist (directive section 17), checked against code and production: secrets from env and git-ignored `.env` (no tracked secrets); `/api/*` requires `X-API-Key` (production returns 401 without it); per-IP rate limits; audit log of each API request; security headers; encrypted backups (`scripts/backup_db.sh`); dependency audit (P17-1); no order-placing code (`grep` finds none, brokerage execution is off). Agents are deterministic and read stored records only, so external text cannot issue instructions | 17 | Done. Optional: set `MIA_BACKUP_PASSPHRASE` for backups, and rotate the Alpaca and FRED keys (K5) | `mia/api/security.py`, `scripts/backup_db.sh`, `.gitignore` |
| P17-1 | Dependency audit: `scripts/audit_dependencies.sh` (pip-audit on `uv.lock`) now runs in `.github/workflows/dependency-audit.yml` on push, pull request and weekly. Local run: no known vulnerabilities | 17 | Done | `.github/workflows/dependency-audit.yml`, `scripts/audit_dependencies.sh` |
| P12-3 | Prometheus metrics at `/metrics`: request count and latency by route template; run-state gauges read per scrape | 12 | Done | `mia/api/metrics.py` |

## Phase 12 result

- `mia schedule run` runs every source whose adapter is available once, then every `MIA_SCHEDULE_INTERVAL_HOURS`, over `MIA_SCHEDULE_LOOKBACK_DAYS`. `--once` runs one cycle and exits. Sources that need explicit targets (SEC_8K, manual CSV) never run unattended.
- A failed fetch or parse retries with exponential backoff (`MIA_SCHEDULE_RETRIES`, `MIA_SCHEDULE_RETRY_BACKOFF_SECONDS`). A write conflict is not retried; it is recorded in `data_quality_checks` for a person to read.
- At start-up, `running` rows older than `MIA_SCHEDULE_STALE_AFTER_MINUTES` are closed as `failed` with an "interrupted" message. A source that already has a live `running` row (for example from a manual `mia ingest`) is skipped for that cycle.
- `/ws/live` sends a version notice when an ingestion or autonomous run starts or finishes. The notice carries no data. The dashboard then shows "Stored data has changed since this view was loaded" with a Refresh button. Auth is checked on the first message when `MIA_API_KEY` is set, because the HTTP perimeter does not cover WebSockets.
- `/metrics` exposes request metrics for this process and run-state gauges read from PostgreSQL on each scrape, so scheduler runs appear without a push gateway. When `MIA_API_KEY` is set, a scrape must send `X-API-Key`.

Verification: a browser check against a running API showed the banner after a test run row was inserted, and the row was then removed (`ingestion_runs` back to 71). Verification runs of `mia schedule run` wrote to the dev database `mia`.

| Check | Command | Result |
|---|---|---|
| Lint and format | `uv run --extra dev ruff check .` and `ruff format --check .` | Clean |
| Tests | `MIA_TEST_DATABASE_URL=…/mia_test uv run --extra dev pytest -q` | 279 passed (scheduler, live channel and metrics tests included) |

Known limits for Phase 12: one scheduler process per host is assumed. Rate limits and live connections are per process (K14). The Compose stack, including the scheduler service, was verified on Colima (K1 closed).

## Phases 5 to 11 result

All 14 registry sources are `implemented`: 11 public or keyed (including GoldAPI) and 3 user-supplied CSV. The keyed FRED adapter, Alpaca and GoldAPI have run live. Alpaca holds daily bars for the 18-symbol substitute universe (K9). No index-level data exists in the database. The database has 31 tables across migrations `0001` to `0009`; the head is `0009_autonomous`.

Autonomous run `073a7ab4-b585-4839-aeb1-d50d8065fd2b` produced 4 Validated hypotheses. The holdout test is uncontrolled. Each Validated result also has a controlled holdout, which is the partial correlation after removing the daily VIX change. The control is reported, not gating, by design (`mia/research/autonomous/engine.py`).

| Hypothesis | Holdout r (n) | Controlled holdout r (n) | Reading |
|---|---|---|---|
| FRED.DCOILWTICO~FRED.DTWEXBGS@1 | -0.043 (2,832) | -0.027 (2,832), about p = 0.16 | Does not survive the VIX control. Treat as unconfirmed (K12) |
| FRED.DTWEXBGS~FRED.DCOILWTICO@0 | -0.106 (2,832) | -0.083 (2,832) | Holds after control; still an association |
| FRED.VIXCLS~FRED.DTWEXBGS@0 | 0.183 (2,840) | not shown in this table | Association only |
| FRED.VIXCLS~FRED.DTWEXBGS@1 | 0.125 (2,840) | not shown in this table | Association only |

The engine remains Validated on the uncontrolled test, so the status says more than the controlled check supports. Changing the gate is a design decision for the operator, not a code fix made here.

Agents run deterministically without an LLM key. Validation rejects any claim that cites an unknown record key or contains a number absent from its cited evidence. The `/api/*` routes need `X-API-Key` when `MIA_API_KEY` is set. `/health`, `/health/ready` and `/app` stay public.

Intraday analytics are tested on labelled synthetic bars only. They do not feed the research engine, agents or dashboard.

## Phase 4 result

Run `a98802be-4629-498e-bc81-f63ff2f383f1` on the dev database (record: `data/research/<run_id>.json`). It supersedes `b8148060`, which covered only SPY, AAPL and MSFT and left the 3 equity pairs blocked.

| Analysis | Status | Result |
|---|---|---|
| Cross-asset associations | 11 computed, 0 blocked | 18-symbol equity panel. Equity pairs (SPY vs 10-year yield, SPY vs HY OAS, XLK vs SPY) use split-adjusted closes, because raw closes contain split jumps. Gold vs real rates is computed, with a lag caveat (below). Computed pairs are listed with n, lag and caveats |
| Pattern discovery | Computed | 33 tests on the in-sample period (1990 to 2015-06-30). 7 selected at BH q < 0.05. 5 confirmed on the holdout with the same sign and BH correction |
| Stress regimes | Computed, retrospective | Gaussian HMM on log VIX, HY OAS and 20-day USD change. BIC chose k = 3 (5,074.7 vs 5,669.7 for k = 2). Full-sample smoothing, so labelled as not tradable |
| Macro rules | Computed | Sahm trigger (0.5 pp) and inflation bands (1 to 3%), computed from BLS data |
| Technical analysis | Computed | Indicators for all 18 listings (latest bar 2026-12-11; 1,604 observations each, SPY 1,605 from 2018-11-01) |
| Event study | Computed | 49 FOMC events, all usable for each of the 18 listings. No significant result: smallest BH q is 0.83 (TLT); SPY, AAPL and MSFT are 0.98 |

Gold vs real rates (`GOLDAPI.XAU_USD` vs `FRED.DFII10`, weekdays, 2016 to 2026, n = 2,732): lag 0 gives r = -0.101 (p = 1.2e-7). Lag -1 gives r = -0.255, and that is the strongest lead-lag value. The verdict is `associated_at_other_lag_after_fdr`. Treat the lag -1 value as a likely timestamp artefact until the GoldAPI daily dates are checked against the rate dates. It is not a finding.

The 5 confirmed discoveries are associations, not causal claims: USD vs oil (contemporaneous and lag 1), VIX vs USD (lags 0 and 1), VIX vs oil (lag 0), and oil vs USD (lag 1). The VIX vs USD in-sample r is 0.26 (n = 2,360) and the holdout r is 0.18 (n = 2,840). An independent numpy recomputation matched these values, and two runs gave identical output.

Design rules, enforced in code and tests:

- Transforms (differences, log changes) are applied before the join, so no series is aligned with a value it could not have known.
- Every test in the run is in one multiple-testing family (Benjamini-Hochberg across pair and lag combinations). Discovery is only reported when it survives the holdout.
- Results are labelled as associations. Each carries sample size, confidence interval and caveats. Small-sample and sign-instability warnings are on the record.
- Regime output carries a warning when it uses future data.
- Blocked analyses record their reason. Nothing is filled with placeholder values.

Tests: 299 passed against the disposable `mia_test` database (235 passed and 64 skipped without `MIA_TEST_DATABASE_URL`). Ruff clean. The research integration tests run against PostgreSQL: empty database records every analysis as blocked, run records are listed and served, and the relationship filter reaches the database.

Known limits for Phase 4: the equity pairs use the 18-symbol substitute universe (K9) and an ETF proxy for the broad market, not index data. The event study and technical analysis use the same 18 substitute listings. The HY OAS series starts in 2023 (FRED), which limits its pairs and the regime window. The HMM is not a real-time signal. Independent review of the research logic was not available, so self-review plus tests and the numpy recomputation are the only checks.

## Phase 3 result

The explorer works end to end on the recorded fixtures and the integration database. Real price history is limited to 18 Alpaca daily-bar symbols (IEX feed; ETFs and two stocks, see K9). The free sources tried (Stooq, Yahoo chart, GDELT) were unusable. Explorer responses report the source explicitly and return 409 when several sources would be mixed silently.

Design rules, enforced in code and tests:

- Prices are stored raw and adjusted on read, so changing an adjustment rule never rewrites stored bars.
- Features are computed on read and never stored.
- Knowledge time: `first_available = max(source publication, ingested_at)`. `as_of` returns what was known at that time.
- Several sources with no explicit choice: 409. Conflicting actions when adjusting: 409. Ranges over 20,000 rows: 422.

| Check | Command | Result |
|---|---|---|
| Lint | `uv run --extra dev ruff check .` | All checks passed |
| Format | `uv run --extra dev ruff format --check .` | All files formatted |
| Tests | `MIA_TEST_DATABASE_URL=…/mia_test uv run --extra dev pytest -q` | 82 passed (unit: market math, explorer validation; integration: writer, manual sources, explorer against PostgreSQL) |

Known limits for Phase 3: overlapping index membership intervals are not resolved; the explorer has no UI (JSON API only); options, futures, news, intraday and delisted price history are not purchased (K8).

## Phase 2 live data (dev database `mia`)

| Source | Observations | Series | Revisions flagged | Live run | Replay |
|---|---|---|---|---|---|
| UST (Treasury par yield curve, 2010 onward) | 10,023 | 14 | 0 | succeeded | 0 inserts, 0 conflicts |
| CFTC TFF (financial futures, 2010 onward) | 48,535 | 85 | 0 | succeeded | 0 inserts, 0 conflicts |
| BLS (CPI NSA/SA, payrolls, unemployment) | 521 | 4 | 0 | succeeded | 0 inserts, 0 conflicts |
| SEC EDGAR companyfacts (three issuers: CIK 320193, 789019, 1652044) | 2,291 | 109 | 0 | succeeded | 0 inserts, 0 conflicts |

Spot checks against the fixtures: UST 10Y 2025-12-30 = 4.14 and 2025-12-31 = 4.18; SEC `NetIncomeLoss` FY2026 = 132,175,000,000 filed 2026-11-03.

Earlier live runs failed during development and are kept in `ingestion_runs` as history. One replay defect (comparing against the newest stored value rather than the value known at the time) inserted 49 restatement rows. The writer now compares point-in-time, and those 49 rows were deleted before the final runs.

## Test results (Phase 2)

Environment: macOS, Apple Silicon, Python 3.12.16, uv 0.13.8, PostgreSQL 17.12 (Homebrew).

| Check | Command | Result |
|---|---|---|
| Lint | `uv run --extra dev ruff check .` | All checks passed |
| Format | `uv run --extra dev ruff format --check .` | All files formatted |
| Tests | `MIA_TEST_DATABASE_URL=…/mia_test uv run --extra dev pytest -q` | 32 passed, 1 warning |

Unit tests use the recorded fixtures in `tests/fixtures/` (no network): Treasury, BLS, CFTC (wrapped in a zip, as the live archive is), SEC companyfacts, bitemporal rules, point-in-time lookup, and raw-store integrity. Integration tests run the writer against PostgreSQL: idempotent re-runs, point-in-time comparison, conflict reporting, and vintage-less revisions.

## Known problems

| # | Problem | Impact | Plan |
|---|---|---|---|
| K1 | Docker Compose stack was unverified | Closed. Verified on Colima: migrate, api readiness and auth, scheduler live runs, data kept across `down`/`up` | None. Re-run on a cloud host with P11-6 |
| K2 | ~~Identifier uniqueness allows duplicates when `valid_from` is NULL~~ | Closed in Phase 3: `NULLS NOT DISTINCT` constraints | None |
| K3 | Starlette warns that `httpx` with TestClient is deprecated; SQLAlchemy `distinct()` warning in price and index source queries | Fixed. The SQLAlchemy warning is fixed (`select(col).distinct()`). `httpx2` is now a dev dependency, so the Starlette warning is gone | None |
| K4 | Port 8765 is held by an unrelated process on this machine | Not used by this project. Port 8766 used for live checks | None needed. Do not kill the process |
| K5 | FRED and Alpaca keys were supplied in chat; no Nasdaq Data Link key | Nasdaq Data Link data unavailable. The supplied keys were used and are stored only in the git-ignored `.env` | Rotate the FRED and Alpaca keys, since they were pasted in chat. Create a Nasdaq Data Link key only if that source is wanted |
| K6 | Provider licence terms unverified | Redistribution limits unknown | Verify each provider before relying on it commercially |
| K7 | ~~SEC requests need a real contact address in the User-Agent~~ | Closed. `MIA_CONTACT_EMAIL` is set in `.env` (gitignored) and as a GitHub Actions secret. The scheduled SEC run succeeded on `49500189761` | None |
| K8 | Licensed data (options, futures, news, intraday, delisted history) not purchased | Coverage gaps, labelled rather than filled | Written evaluation before purchase (see `docs/PROVIDERS.md`) |
| K9 | Equity universe is a substitute: 18 Alpaca daily-bar symbols (`DEFAULT_SYMBOLS` in `mia/ingestion/sources/alpaca.py`): SPY, QQQ, IWM, DIA, 11 sector SPDRs (XLK, XLF, XLE, XLV, XLI, XLP, XLY, XLU, XLB, XLRE, XLC), TLT, AAPL, MSFT. These are ETFs, not index levels; no index history (e.g. S&P 500 total return) is stored. Stooq and Yahoo excluded; GDELT unusable | Equity pairs and technical/event-study results use ETF proxies, not index data | Complete a licence evaluation for an index price vendor if index history is required |
| K10 | Gold price now from GoldAPI (`GOLDAPI.XAU_USD`, 2016-01-01 to 2026-12-11). The FRED gold series was withdrawn (404) | Gold vs real rates is computed. GoldAPI stores only `date` and `price`, so the time-of-day timing check cannot be settled from the payloads. All 1,142 weekend points (28.6%) repeat Friday's price; the gold pair now drops weekend rows (`weekdays_only`, covered by `tests/unit/test_cross_asset_weekdays.py`). GoldAPI licence not yet checked for redistribution | Verify the GoldAPI licence before any commercial use. Confirm the price time with GoldAPI support if the lag -1 result matters |
| K11 | FRED HY OAS series begins 2023 | Short window for HY pairs and regimes | Accept the limit, or a longer licensed series |
| K12 | Validated `FRED.DCOILWTICO~FRED.DTWEXBGS@1` has controlled holdout r = -0.027 (n = 2,832, about p = 0.16) | The oil and USD link does not survive the VIX control. The control is reported, not gating | Operator decides whether controlled holdout should gate Validated. Until then, treat the result as unconfirmed |
| K13 | No LLM key; agents run deterministically | Agent text is template-based, not model-written | Add a provider key when available |
| K14 | Rate limits and the audit log are per process | Multiple workers would each allow the full limit | Run one worker, or add a shared limiter in front |
| K15 | Backups are encrypted only when `MIA_BACKUP_PASSPHRASE` is set. Unset, the dump is plaintext and only checksummed | Dumps hold the full database. Encryption is off until a passphrase is set in `.env` | Set `MIA_BACKUP_PASSPHRASE` (AES-256-CBC, PBKDF2) before any off-machine copy, and store it away from the backups. Encrypted dumps were verified with a throwaway passphrase (32 tables match) |
| K16 | Resolved. Alpaca keys in `.env` now authenticate and the 18-symbol universe loads daily bars. Earlier HTTP 401 came from the key pair in `.env` | None | Rotate the Alpaca keys, since they were pasted in chat (K5) |
| K18 | ~~Agent Desk gaps against directive section 15: no similarity search over stored conditions; no alternative explanations~~ | Closed. `mia/agents/analogs.py` finds the three most similar past 20-day SPY close windows, non-overlapping, with forward outcomes, using only bars known at the question time (`tests/unit/test_agents.py`, `tests/integration/test_analog_loader.py`). `alternative_explanations` lists candidate macro moves and recorded events, each with its evidence key, without ranking them. The similarity search uses raw closes, not stored regime features, and the explanations are not ranked | None. Regime-feature similarity can follow if wanted |
| K17 | GoldAPI free quota: the first backfill ran twice, so about 90 of 150 monthly requests were used (estimate) | Little quota left this month. More gold backfills must wait for the reset or a plan upgrade | Wait for the monthly reset before backfilling again, or upgrade the GoldAPI plan. The adapter never runs unattended |
| K19 | Directive sections 16 and 17 name services not built as separate processes, and Redis for caching and coordination. Redis is not used. The API, scheduler and ingestion run in-process on one host, with Postgres for state | Caching and cross-process coordination are absent. Only one worker is safe (K14) | Add Redis only when more than one worker or host is run |
| K20 | ~~Untrusted external text cannot issue agent instructions; no test pinned this~~ | Closed. `test_instructions_inside_stored_news_do_not_change_permissions_or_caps` in `tests/unit/test_agents.py` | None |
| K21 | Directive section 16 lists a notification service. None exists: live updates go only to `/ws/live`, and monitoring is in logs and `/metrics`. Report generation exists only as agent reports (`report_id` in `mia/api/agents.py`), not as a separate service | No push alerts (email, chat) when a monitor fires. No standalone report export | Decide whether alerts are wanted and which channel. A channel needs a provider account (cost or setup), so this is not built |
| K22 | Directive section 20 (Rule 9) asks for independent review by Codex of timestamps, corporate actions, financial calculations, statistics, leakage and backtests. No independent review has been run on this code | Correctness of those areas rests on the tests, not a second review | Run a Codex review of the critical modules, or grant access for it. Subagent delegation is not used without an explicit request |
| K23 | ~~Self-audit of timestamps and leakage (not the independent K22 review): `pivot_levels` confirms each pivot with the next 5 bars, but `per_asset` reported the levels as current support and resistance~~ | Closed. The output now carries `support_resistance_basis` (hindsight) and the docstring says the levels must not be decision inputs. Nothing consumes them. Checked and causal: indicators, `newest_known`, FRED as-of join (sorted, lag-aware). Regimes are labelled as full-sample smoothed. FRED latest vintage is documented | None. K22 stays open |
| K24 | ~~Look-ahead in the GARCH volatility forecast: the variance seed in `_garch_vol` was the variance of returns up to the block's last origin, so earlier origins in a block used later returns~~ | Closed. The seed now uses only returns before the block's first origin. Regression test `test_garch_volatility_does_not_use_returns_after_an_earlier_origin` fails on the old seed. Forecasting audit also checked: purged walk-forward split, training-only standardisation and fits, forward-only targets, the development/holdout split, and the gate logic (holdout is pass/fail, not used for selection) | None |
| K25 | Scheduled ingestion has not run on its own. No `schedule` run exists for `.github/workflows/scheduler.yml` (slots 06:17 and 18:43 UTC, both active on `main`). Manual dispatch works (runs `49340212591`, `49330199160`) | Data does not refresh unless someone triggers the workflow | Open. Free fix: an external free cron (for example cron-job.org) that calls the workflow_dispatch API with a fine-grained GitHub token. This needs a user token (see the chat report). Check the 18:43 UTC slot on 2026-12-15 first (not yet due at 14:01 UTC; the deploy of commit e5d3160 is live and does not affect the schedule). Manual run `49500189761` (2026-12-15 08:43 UTC) succeeded for all nine sources; ALPACA added 36 bars. No scheduled slot has been observed yet |

## Dependencies on decisions outside the code

- Provider API keys (FRED, Alpaca, GoldAPI, Nasdaq Data Link): the user must create accounts. No keys have been invented. Alpaca needs the corrected secret (K16).
- Cloud deployment (P11-6), live on Render free plans. `mia-api` (web, `srv-dcg12mq9lscs73afckbg`) runs migrations at container start (`MIA_RUN_MIGRATIONS=true`, see `docker-entrypoint.sh`) and serves `/health/ready`. Free web services have no persistent disk, so stored files are not kept across restarts. The database is the free `mia-database` and expires 2027-01-13. Moving it to a paid plan or another host is deferred until the user asks. The scheduler is `.github/workflows/scheduler.yml` (daily at 06:17 and 18:43 UTC on the public repository; the second slot covers a run GitHub skips, and the concurrency group stops overlap). As of 2026-12-15 08:30 UTC the 06:17 slot had not produced a run, and the workflow shows only manual runs. Verify that a `schedule` run appears on the Actions page after 18:43 UTC and the next morning, because Render free background workers are not available. Do not change the unrelated `athletesync-web` service.
- Any paid data vendor purchase requires a written evaluation first (see `docs/PROVIDERS.md`).
- Docker is needed only for the Compose path. Homebrew PostgreSQL is the working local database.

## How to run

```bash
uv sync --extra dev
export MIA_DATABASE_URL=postgresql+psycopg://mia:mia_dev_password@localhost:5432/mia
uv run alembic upgrade head
uv run mia sources              # list registered sources
uv run mia ingest UST          # live fetch; also CFTC, BLS, SEC (FRED, ALPACA once keyed)
uv run mia replay <run-id>     # re-parse stored raw payloads without network access
uv run mia schedule run --once  # one live ingestion cycle over all available sources
uv run mia schedule run         # then every MIA_SCHEDULE_INTERVAL_HOURS
uv run mia-api                  # http://127.0.0.1:8000 (/ws/live, /metrics)
uv run pytest                   # set MIA_TEST_DATABASE_URL for integration tests
```
