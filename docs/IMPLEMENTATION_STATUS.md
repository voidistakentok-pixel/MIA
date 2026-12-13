# Implementation status

Last updated: Phase 1 complete (local verification). This file is the task board. Update it when a task changes state.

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
| P1-9 | Tests: unit and integration against PostgreSQL | 1 | Done (20 passing) | `tests/` |
| P1-10 | Documentation set | 0-1 | Done | `docs/`, `README.md` |
| P2-1 | Provider adapter framework (rate limits, retries, fixtures) | 2 | Next | |
| P2-2 | Bitemporal economic observation tables and migration | 2 | Not started | |
| P2-3 | SEC EDGAR adapter | 2 | Not started | |
| P2-4 | FRED and ALFRED adapters | 2 | Not started | |
| P2-5 | US Treasury, CFTC adapters | 2 | Not started | |
| P2-6 | First market-price provider | 2 | Not started | |
| P2-7 | Data quality checks table and monitor | 2 | Not started | |
| P3+ | Phases 3-11 | 3-11 | Not started | see `docs/ARCHITECTURE.md` section 6 |

## Test results (Phase 1)

Environment: macOS, Apple Silicon, Python 3.12.16, uv 0.13.8, PostgreSQL 17.12 (Homebrew).

| Check | Command | Result |
|---|---|---|
| Lint | `uv run ruff check .` | All checks passed |
| Format | `uv run ruff format --check .` | 26 files formatted |
| Tests | `MIA_TEST_DATABASE_URL=… uv run pytest -q` | 20 passed, 1 warning |
| Migrations | `alembic upgrade head` / `downgrade -1` on `mia` | Verified |
| Live API | `mia-api` on port 8766: `/health` and `/health/ready` | 200 and 200 (`database: ok`, `data_dir: ok`) |

Integration tests (need `MIA_TEST_DATABASE_URL`): upgrade creates tables, downgrade removes them, ORM models
match migrations with no drift, the NULL-exchange uniqueness rule holds, and readiness returns 200 against the
real database.

Unit tests cover config, logging, the lake (immutable content-addressed writes), and API routes.

## Known problems

| # | Problem | Impact | Plan |
|---|---|---|---|
| K1 | `docker-compose.yml` not executed (Docker not installed) | Compose setup unverified | Install Docker Desktop and run `docker compose up -d`; re-test readiness |
| K2 | Identifier uniqueness allows duplicates when `valid_from` is NULL | Duplicate identifier rows possible | Address when identifier loading starts (Phase 3) |
| K3 | Starlette warns that `httpx` with TestClient is deprecated | Test warning only | Upgrade or pin when dependencies are next updated |
| K4 | Port 8765 is held by an unrelated process on this machine | Not used by this project. Port 8766 used for live checks | None needed. Do not kill the process |
| K5 | No provider credentials; no provider has been called | No market data available | Credentials requested in Phase 2 when adapters need them |
| K6 | Provider licence terms unverified | Redistribution limits unknown | Verify each provider before implementing its adapter |

## Dependencies on decisions outside the code

- Provider API keys (FRED, Alpaca, Nasdaq Data Link): the user must create accounts. No keys have been invented.
- Any paid data vendor purchase requires a written evaluation first (see `docs/PROVIDERS.md`).
- Docker installation for the Compose path is optional. Homebrew PostgreSQL is the working local database.

## How to run

```bash
uv sync --extra dev
export MIA_DATABASE_URL=postgresql+psycopg://mia:mia_dev_password@localhost:5432/mia
uv run alembic upgrade head
uv run mia-api                  # http://127.0.0.1:8000
uv run pytest                   # set MIA_TEST_DATABASE_URL for integration tests
```
