# API and scheduler image, one process per container. Used by docker-compose.yml (migrate, api, scheduler).
# Build: docker build -t mia-api .   Run: docker run --env-file .env -p 127.0.0.1:8000:8000 mia-api
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY alembic.ini ./
COPY database ./database
COPY mia ./mia
RUN uv sync --frozen --no-dev

RUN useradd --uid 10001 --no-create-home mia && mkdir -p /app/data && chown mia /app/data
USER mia
ENV PATH="/app/.venv/bin:$PATH" MIA_APP_ENV=production MIA_DATA_DIR=/app/data

EXPOSE 8000
# Production refuses to start without MIA_API_KEY (see mia/api/app.py).
CMD ["uvicorn", "mia.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
