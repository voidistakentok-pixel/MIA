# Architecture

Market Intelligence AI is a research-only platform for multi-asset historical analysis, forecasting and
evidence-backed reporting. It never places orders and never executes trades. Crypto is out of scope.

## 1. Repository assessment (Phase 0)

- The project directory was empty except for the attached directive. There was no existing code to preserve.
- Host: MacBook Pro M4 Max, 64 GB unified memory, macOS, Python 3.12 and uv 0.13.8 available.
- PostgreSQL 17 was installed through Homebrew (`brew services`). Docker is **not installed**, so the
  `docker-compose.yml` file is written but has not been executed.
- Remote data providers were not contacted. No API keys exist; none were invented.

## 2. Layers

| Layer | Purpose | Status |
|---|---|---|
| A. Data acquisition | Provider adapters (one per source), rate limits, retries | Implemented: 10 public adapters and 3 user-CSV adapters (Phases 2 to 6) |
| B. Data processing | Normalisation, validation, timestamping, quality checks | Implemented: Parquet lake, bitemporal writer, quality monitor (Phases 1 to 2) |
| C. Historical knowledge | Prices, fundamentals, macro, events, news, relationships | Implemented for prices (3), fundamentals and macro (5), events (6). No news archive; no equity prices loaded (K9) |
| D. Quantitative research | Indicators, pattern discovery, regimes, event studies, forecasts | Implemented: research (4), forecasting (7), autonomous hypotheses (9). Technical analysis and event studies blocked (K9) |
| E. AI intelligence | Agents that cite stored records and validate each other | Implemented (8), deterministic without an LLM key (K13) |
| F. User interface | Read-only dashboard with explainable outputs | Implemented as React, TypeScript and Vite with Plotly charts and a strict CSP (10). Live channel over WebSocket (12). See section 3 |

## 3. Technology decisions

| Need | Choice | Reason |
|---|---|---|
| API | FastAPI + Pydantic | Typed, documented, async-capable |
| Relational store | PostgreSQL 17 (pgvector image in Compose) | Directive requirement. Metadata, research records, bitemporal tables |
| ORM / migrations | SQLAlchemy 2 (async-capable) + Alembic | Migrations live in `database/migrations` and are the only way schema changes |
| Driver | psycopg 3 | Native async support |
| Analytical store | DuckDB (library, no server) | Embedded, reads Parquet directly, fits a single machine |
| Columnar files | Parquet via PyArrow and Polars | Partitioned by asset class / year / frequency |
| Dataframes | Polars (lazy) | Streaming-friendly, avoids loading full history into RAM |
| Settings | pydantic-settings, `MIA_` prefix | 12-factor config, `.env` for local values |
| Logging | stdlib logging with JSON formatter option | No extra dependency |
| Tests | pytest, httpx/TestClient, ruff | Integration tests run against a real PostgreSQL |

Rejected for now: MongoDB Atlas (a `find_service` suggestion for PostgreSQL+pgvector; the directive mandates
PostgreSQL, so it was not evaluated further). No vector store is added until Phase 6, when pgvector is needed.
Redis, Grafana, MLflow and OpenTelemetry are deferred until a phase needs them. Prometheus-format metrics are served
at `/metrics` through `prometheus_client`, without a Prometheus server. Scheduled ingestion is `mia schedule run`, a
single process with no queue or broker. Object storage is not built; raw payloads and the lake are local files.

**Frontend.** The dashboard is a React and TypeScript app in `mia/web/` built with Vite (`npm run build` writes
`mia/web/dist/`, which the API serves at `/app/`). Charts use Plotly, loaded on first render so the app shell stays
small. The live channel is `/ws/live` (WebSocket): it sends only version notices, and the page then asks the user to
refresh, so no data is pushed. Rendering is text-only, and the strict CSP is kept (`script-src 'self'`,
`style-src 'self' 'unsafe-inline'`). The Docker image builds the frontend in a Node 22 stage.
Kubernetes and cloud services are deferred to Phase 11.

Layout note: the directive's `apps/` and `services/` tree is replaced by a single `mia/` package.
This is simpler and matches Rule 7 (do not overengineer). Folders for later phases are created when their code exists.

## 4. Repository map

```
market-intelligence-ai/
  pyproject.toml            dependencies, ruff, pytest, `mia-api` script
  alembic.ini               Alembic configuration
  docker-compose.yml        PostgreSQL 17 + pgvector image, bound to 127.0.0.1
  .env.example              every MIA_* variable with its purpose
  database/migrations/      Alembic environment and versioned migrations
  mia/
    config.py               Settings (MIA_ env prefix)
    logging_config.py       text or JSON logging
    api/app.py              FastAPI app factory, /health and /health/ready
    api/main.py             `mia-api` entry point (uvicorn)
    db/base.py              SQLAlchemy declarative base with naming conventions
    db/models.py            ORM models for Phase 1 tables
    db/session.py           async engine and session factory
    storage/lake.py         content-addressed Parquet lake, DuckDB and Polars access
  tests/
    unit/                   no external services
    integration/            needs MIA_TEST_DATABASE_URL
  docs/                     this documentation set
  data/                     local lake root (contents git-ignored)
```

## 5. Data integrity rules (implemented or planned)

- **Raw data is never overwritten.** The lake writes `part-<sha256[:16]>.parquet` files. An identical rewrite is a
  no-op. Changed content adds a new file, and the previous file remains.
- **Bitemporal history** (directive section 7) is implemented for economic, market, fundamental and event data.
  `first_available = max(source publication time, ingested_at)`. Versions are immutable (`mia/bitemporal.py`).
- **Provenance**: every table that stores external data will carry a `source_id` to `data_source_registry`.
- **Identifiers**: assets use UUID primary keys. External identifiers (ticker, CIK, CUSIP, ISIN, FIGI, LEI,
  FRED series ID) live in `asset_identifiers`, each with a validity window.
- **Never fabricate data.** Every provider has a row in `data_source_registry` with `integration_status`
  (`planned`, `implemented` or `disabled`). No placeholder prices are written.

## 6. Milestones

| Phase | Deliverable | State |
|---|---|---|
| 0 | Architecture, repo map, dependency list, task board, technical decisions | Done |
| 1 | Python project, PostgreSQL, DuckDB, Parquet lake, FastAPI, Compose file, logging, config, migrations, tests | Done. Compose verified (concern 8, K1) |
| 2 | Provider framework, SEC, FRED/ALFRED, Treasury, CFTC, BLS, quality monitor | Done. FRED and Alpaca adapters are keyed and not run (K5) |
| 3 | OHLCV storage, corporate actions, identifiers, index membership, delisted support, historical explorer API | Done (no equity price data loaded yet, K9) |
| 4 | Technical analysis, statistics, pattern discovery, regimes, cross-asset, event studies | Done. Equity-dependent parts blocked (K9) |
| 5 | Financial statements, company fundamentals, macro intelligence | Done (`2236aea`) |
| 6 | News and event intelligence, pgvector retrieval | Events done (`85e47e5`, `64a3f2f`). News archive and pgvector not built |
| 7 | Baseline models, registry, walk-forward evaluation, uncertainty | Done (`ebc88e7`) |
| 8 | Agent framework, orchestrator, validation, research memory | Done (`73e6c10`) |
| 9 | Hypothesis generation, experiments, multiple-testing correction, archive | Done (`a089647`). Controlled check reported, not gating (K12) |
| 10 | Full 20-section dashboard | Done (`507336e`) |
| 11 | Security perimeter, intraday analytics, backup, dependency audit, Dockerfile. More data and asset classes are blocked (K5, K8) | Done (`0544f77`). Dockerfile built and run (K1) |
| 12 | Scheduled ingestion, `/ws/live` update notices, `/metrics` | Done. Scheduler service in Compose, verified (K1) |

## 7. Critical technical concerns

1. **Bitemporal correctness** is the main risk for forecasting. Any table holding economic or fundamental values
   needs event, publication, first-available, ingestion and revision times before data is loaded.
2. **Corporate actions and adjusted prices**: adjusted series must be derived from raw series plus a dated
   action log, so they can be recomputed. Adjustment bugs will silently bias every backtest.
3. **Survivorship bias**: historical universes need delisted securities and point-in-time index membership from
   Phase 3 onward. Without them, returns are overstated.
4. **Forecast leakage**: walk-forward splits must be time-ordered, and features must use only information with
   a first-available time before the forecast origin.
5. **Multiple testing**: pattern discovery produces many false positives. Corrections (e.g. Benjamini-Hochberg,
   deflated Sharpe) are required before any finding is labelled significant.
6. **Licensing**: several providers restrict redistribution. Stored data must not be exposed through the API
   beyond what the licence allows. See `docs/PROVIDERS.md`.
7. **Local compute**: 64 GB is enough for partitioned DuckDB/Parquet work but not for holding all history in
   memory. Pipelines must stream by partition.
8. **Docker verification**: the Compose stack ran on Colima (Docker Engine, standalone `docker-compose`). `migrate`
   reached `0009_autonomous` on an empty database. `api` reported ready and enforced `X-API-Key`. `scheduler`
   completed live runs for seven sources, and rows survived `down` and `up` on the named volume. Local development
   uses Homebrew PostgreSQL, and the test suite targets the same schema.
