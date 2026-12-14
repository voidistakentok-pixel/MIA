# API and scheduler image, one process per container. Used by docker-compose.yml (migrate, api, scheduler).
# Build: docker build -t mia-api .   Run: docker run --env-file .env -p 127.0.0.1:8000:8000 mia-api
# Render runs this image as two services (render.yaml). PORT is injected by Render; 8000 is the default.

# Stage 1: build the React dashboard (mia/web) into static files served at /app/.
FROM node:22-slim AS web
WORKDIR /web
COPY mia/web/package.json mia/web/package-lock.json ./
RUN npm ci
COPY mia/web ./
RUN npm run build

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY alembic.ini ./
COPY database ./database
COPY mia ./mia
COPY --from=web /web/dist ./mia/web/dist
RUN uv sync --frozen --no-dev

RUN useradd --uid 10001 --no-create-home mia && mkdir -p /app/data && chown mia /app/data
COPY docker-entrypoint.sh /app/docker-entrypoint.sh
ENV PATH="/app/.venv/bin:$PATH" MIA_APP_ENV=production MIA_DATA_DIR=/app/data

EXPOSE 8000
# The entrypoint fixes data-directory ownership, then drops to the mia user (see docker-entrypoint.sh).
ENTRYPOINT ["sh", "/app/docker-entrypoint.sh"]
# Production refuses to start without MIA_API_KEY (see mia/api/app.py).
CMD ["sh", "-c", "exec uvicorn mia.api.app:create_app --factory --host 0.0.0.0 --port \"${PORT:-8000}\" --workers 1"]
