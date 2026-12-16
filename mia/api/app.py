"""FastAPI application factory."""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from mia import __version__
from mia.api import (
    agents,
    autonomous,
    companies,
    dashboard,
    events,
    explorer,
    forecasting,
    macro,
    paper,
    research,
    stocks,
    strategy,
)
from mia.api.live import install_live
from mia.api.metrics import install_metrics
from mia.api.security import install_perimeter
from mia.config import Settings, get_settings
from mia.db.session import create_engine
from mia.logging_config import configure_logging

logger = logging.getLogger("mia.api")
# Built by `npm run build` in mia/web (Vite). Source lives in mia/web/src.
WEB_DIR = Path(__file__).resolve().parents[1] / "web" / "dist"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)
    if settings.app_env == "production" and settings.api_key is None:
        raise RuntimeError("MIA_API_KEY must be set when MIA_APP_ENV=production")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine = create_engine(settings)
        app.state.engine = engine
        app.state.settings = settings
        logger.info("api started", extra={"app_env": settings.app_env, "version": __version__})
        try:
            yield
        finally:
            await engine.dispose()
            logger.info("api stopped")

    app = FastAPI(title="Market Intelligence AI", version=__version__, lifespan=lifespan)
    install_perimeter(app, settings)
    # Added after the perimeter so CORS is the outer layer: preflight (OPTIONS) needs no API key.
    if settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_methods=["GET", "POST"],
            allow_headers=["X-API-Key", "Content-Type", "Accept"],
            max_age=600,
        )
    install_live(app, settings)
    install_metrics(app, settings)
    app.include_router(explorer.router)
    app.include_router(research.router)
    app.include_router(macro.router)
    app.include_router(companies.router)
    app.include_router(events.router)
    app.include_router(forecasting.router)
    app.include_router(agents.router)
    app.include_router(autonomous.router)
    app.include_router(dashboard.router)
    app.include_router(stocks.router)
    app.include_router(strategy.router)
    app.include_router(paper.router)
    if WEB_DIR.is_dir():
        app.mount("/app", StaticFiles(directory=WEB_DIR, html=True), name="dashboard")
    else:
        logger.warning("dashboard not built", extra={"web_dir": str(WEB_DIR)})

    @app.get("/", include_in_schema=False)
    async def root() -> RedirectResponse:
        """The dashboard is the front page."""
        return RedirectResponse(url="/app/")

    @app.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        """Liveness: the process is up. Does not touch dependencies."""
        return {"status": "ok", "version": __version__}

    @app.get("/health/ready", tags=["system"])
    async def ready() -> JSONResponse:
        """Readiness: PostgreSQL answers and the data directory is writable."""
        checks = {
            "database": await _check_database(app),
            "data_dir": _check_data_dir(settings.data_dir),
        }
        ok = all(v == "ok" for v in checks.values())
        return JSONResponse(
            status_code=200 if ok else 503,
            content={"status": "ready" if ok else "not_ready", "checks": checks},
        )

    return app


async def _check_database(app: FastAPI) -> str:
    engine = getattr(app.state, "engine", None)
    if engine is None:
        return "error: engine not initialised"
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return "ok"
    except Exception as exc:  # noqa: BLE001 - report any driver error as a failed check
        logger.warning("database readiness check failed", extra={"error": type(exc).__name__})
        return f"error: {type(exc).__name__}"


def _check_data_dir(path: Path) -> str:
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return f"error: {exc.__class__.__name__}"
    return "ok" if os.access(path, os.W_OK) else "error: not writable"
