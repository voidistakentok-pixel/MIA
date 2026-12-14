# Market Intelligence AI

A research-only platform for multi-asset historical analysis, forecasting and evidence-backed reporting.

**Scope limits.** The platform does not place orders, execute trades, or give personalised investment advice.
It does not generate synthetic market data. Crypto is out of scope. Every provider is listed in
`docs/PROVIDERS.md`, and no provider is used until its licence has been checked.

## Status

Phase 1 (foundation) is complete and verified locally. Phase 2 (provider adapters) is next.
See `docs/IMPLEMENTATION_STATUS.md` for the task board, test results and known problems.

## Quick start

Requirements: Python 3.12, [uv](https://docs.astral.sh/uv/), PostgreSQL 17 (or Docker for the Compose path).

```bash
cp .env.example .env
uv sync --extra dev
uv run alembic upgrade head        # needs MIA_DATABASE_URL, default in .env.example
uv run mia-api                     # serves on http://127.0.0.1:8000
curl http://127.0.0.1:8000/health/ready
```

Docker alternative (verified on Colima with a standalone `docker-compose` v2 CLI):

```bash
# .env needs MIA_POSTGRES_PASSWORD and MIA_API_KEY
docker compose up -d --build       # migrate runs first, then api and scheduler
```

## Development

```bash
uv run ruff check . && uv run ruff format --check .
MIA_TEST_DATABASE_URL=postgresql+psycopg://mia:mia_dev_password@localhost:5432/mia_test uv run pytest
```

Integration tests run migrations against `MIA_TEST_DATABASE_URL`. Create that database first (see
`docs/DATABASE.md`). Without it, integration tests are skipped and unit tests still run.

## Documentation

- `docs/ARCHITECTURE.md`: layers, technology choices, repository map, risks
- `docs/DATABASE.md`: Phase 1 tables, planned tables, bitemporal rule, migrations
- `docs/PROVIDERS.md`: data sources, credentials, licence status
- `docs/IMPLEMENTATION_STATUS.md`: task board, test results, known problems

## Configuration

All settings use the `MIA_` prefix. See `.env.example`. Secrets stay in `.env`, which is git-ignored.
