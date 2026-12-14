# Implementation status

Last updated: Phase 2 complete for the sources with credentials-free access. This file is the task board. Update it when a task changes state.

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
| P1-8 | Docker Compose for PostgreSQL + pgvector | 1 | Written, **not run** (no Docker) | `docker-compose.yml` |
| P1-9 | Tests: unit and integration against PostgreSQL | 1 | Done | `tests/` |
| P1-10 | Documentation set | 0-1 | Done | `docs/`, `README.md` |
| P2-1 | Provider adapter framework (rate limits, retries, raw store, replay) | 2 | Done | `mia/ingestion/base.py`, `http.py`, `raw_store.py`, `runner.py` |
| P2-2 | Bitemporal observation tables, writer, migration `0002` | 2 | Done | `mia/bitemporal.py`, `mia/ingestion/writer.py`, `database/migrations/versions/0002_ingestion.py` |
| P2-3 | SEC EDGAR company facts adapter | 2 | Done (live) | `mia/ingestion/sources/sec.py` |
| P2-4 | FRED and ALFRED adapter | 2 | Written, **not run** (needs `MIA_FRED_API_KEY`) | `mia/ingestion/sources/fred.py` |
| P2-5 | US Treasury yield curve and CFTC TFF adapters | 2 | Done (live) | `mia/ingestion/sources/treasury.py`, `cftc.py` |
| P2-5b | BLS CPI, payrolls, unemployment adapter | 2 | Done (live) | `mia/ingestion/sources/bls.py` |
| P2-6 | First market-price provider (Alpaca daily bars) | 2 | Written, **not run** (needs Alpaca keys) | `mia/ingestion/sources/alpaca.py` |
| P2-7 | Data quality checks table and monitor | 2 | Done | `mia/ingestion/quality.py` |
| P2-8 | CLI: `mia sources`, `ingest`, `replay`, `runs` | 2 | Done | `mia/cli.py` |
| P3+ | Phases 3-11 | 3-11 | Not started | see `docs/ARCHITECTURE.md` section 6 |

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
| K1 | `docker-compose.yml` not executed (Docker not installed) | Compose setup unverified | Install Docker Desktop and run `docker compose up -d`; re-test readiness |
| K2 | Identifier uniqueness allows duplicates when `valid_from` is NULL | Duplicate identifier rows possible | Address when identifier loading starts (Phase 3) |
| K3 | Starlette warns that `httpx` with TestClient is deprecated | Test warning only | Upgrade or pin when dependencies are next updated |
| K4 | Port 8765 is held by an unrelated process on this machine | Not used by this project. Port 8766 used for live checks | None needed. Do not kill the process |
| K5 | FRED, Alpaca and Nasdaq Data Link keys absent | FRED and Alpaca adapters are written but not run; no Nasdaq data | Operator creates accounts; set `MIA_FRED_API_KEY`, `MIA_ALPACA_KEY_ID`, `MIA_ALPACA_SECRET_KEY` in `.env` |
| K6 | Provider licence terms unverified | Redistribution limits unknown | Verify each provider before relying on it commercially |
| K7 | SEC requests need a real contact address in the User-Agent | Set `MIA_CONTACT_EMAIL` in `.env` (gitignored) | Operator-supplied address |
| K8 | Licensed data (options, futures, news, intraday, delisted history) not purchased | Coverage gaps, labelled rather than filled | Written evaluation before purchase (see `docs/PROVIDERS.md`) |

## Dependencies on decisions outside the code

- Provider API keys (FRED, Alpaca, Nasdaq Data Link): the user must create accounts. No keys have been invented.
- Any paid data vendor purchase requires a written evaluation first (see `docs/PROVIDERS.md`).
- Docker installation for the Compose path is optional. Homebrew PostgreSQL is the working local database.

## How to run

```bash
uv sync --extra dev
export MIA_DATABASE_URL=postgresql+psycopg://mia:mia_dev_password@localhost:5432/mia
uv run alembic upgrade head
uv run mia sources              # list registered sources
uv run mia ingest UST          # live fetch; also CFTC, BLS, SEC (FRED, ALPACA once keyed)
uv run mia replay <run-id>     # re-parse stored raw payloads without network access
uv run mia-api                  # http://127.0.0.1:8000
uv run pytest                   # set MIA_TEST_DATABASE_URL for integration tests
```
