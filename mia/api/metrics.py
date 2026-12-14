"""Prometheus metrics at ``/metrics``.

Request metrics (count and latency by method, route and status) live in this process. Run-state
gauges are read from PostgreSQL on each scrape, so runs made by the scheduler, which is a separate
process, appear without a push gateway. Route labels use the route template, not the raw path,
so label cardinality stays bounded. When MIA_API_KEY is set, a scrape must send X-API-Key.
"""

from __future__ import annotations

import time
from collections.abc import Iterable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
)
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from mia.api.security import key_matches
from mia.config import Settings
from mia.db.models import AUTONOMOUS_RUN_STATUSES, RUN_STATUSES

UNMATCHED_ROUTE = "unmatched"

INGESTION_COUNTS_SQL = text("SELECT status, count(*) FROM ingestion_runs GROUP BY status")
INGESTION_LAST_SUCCESS_SQL = text(
    "SELECT source_code, max(finished_at) FROM ingestion_runs "
    "WHERE status = 'succeeded' GROUP BY source_code"
)
AUTONOMOUS_COUNTS_SQL = text("SELECT status, count(*) FROM autonomous_runs GROUP BY status")


class _RunState(Collector):
    """Emits the snapshot that the scrape handler read just before calling generate_latest."""

    def __init__(self) -> None:
        self.snapshot: dict | None = None

    def collect(self) -> Iterable[GaugeMetricFamily]:
        snap = self.snapshot
        if snap is None:
            return
        up = GaugeMetricFamily(
            "mia_database_up", "1 when the scrape could read run state from PostgreSQL."
        )
        up.add_metric([], 1.0 if snap["up"] else 0.0)
        yield up
        if not snap["up"]:
            return
        ingest = GaugeMetricFamily(
            "mia_ingestion_runs", "Ingestion runs recorded, by status.", labels=["status"]
        )
        for status in RUN_STATUSES:
            ingest.add_metric([status], snap["ingestion"].get(status, 0))
        yield ingest
        last = GaugeMetricFamily(
            "mia_ingestion_last_success_timestamp_seconds",
            "Unix time the newest successful run of each source finished.",
            labels=["source"],
        )
        for source, ts in snap["last_success"].items():
            last.add_metric([source], ts)
        yield last
        auto = GaugeMetricFamily(
            "mia_autonomous_runs",
            "Autonomous research runs recorded, by status.",
            labels=["status"],
        )
        for status in AUTONOMOUS_RUN_STATUSES:
            auto.add_metric([status], snap["autonomous"].get(status, 0))
        yield auto


async def _read_run_state(engine: AsyncEngine) -> dict:
    try:
        async with engine.connect() as conn:
            ingestion = {row[0]: int(row[1]) for row in await conn.execute(INGESTION_COUNTS_SQL)}
            last_success = {
                row[0]: row[1].timestamp()
                for row in await conn.execute(INGESTION_LAST_SUCCESS_SQL)
                if row[1] is not None
            }
            autonomous = {row[0]: int(row[1]) for row in await conn.execute(AUTONOMOUS_COUNTS_SQL)}
    except SQLAlchemyError:
        return {"up": False}
    return {
        "up": True,
        "ingestion": ingestion,
        "last_success": last_success,
        "autonomous": autonomous,
    }


def install_metrics(app: FastAPI, settings: Settings) -> None:
    registry = CollectorRegistry()
    requests = Counter(
        "mia_http_requests_total",
        "HTTP requests by method, route template and status code.",
        ["method", "route", "status"],
        registry=registry,
    )
    latency = Histogram(
        "mia_http_request_seconds",
        "HTTP request latency in seconds, by method and route template.",
        ["method", "route"],
        registry=registry,
    )
    run_state = _RunState()
    registry.register(run_state)
    expected = settings.api_key.get_secret_value() if settings.api_key else None

    @app.middleware("http")
    async def observe(request: Request, call_next):
        start = time.perf_counter()
        status = "500"
        try:
            response = await call_next(request)
            status = str(response.status_code)
            return response
        finally:
            route = request.scope.get("route")
            label = getattr(route, "path", None) or UNMATCHED_ROUTE
            requests.labels(request.method, label, status).inc()
            latency.labels(request.method, label).observe(time.perf_counter() - start)

    @app.get("/metrics", include_in_schema=False)
    async def metrics(request: Request) -> Response:
        if expected is not None and not key_matches(request.headers.get("x-api-key"), expected):
            return JSONResponse({"detail": "API key required"}, status_code=401)
        run_state.snapshot = await _read_run_state(app.state.engine)
        body = generate_latest(registry)
        run_state.snapshot = None
        return Response(
            content=body, media_type=CONTENT_TYPE_LATEST, headers={"Cache-Control": "no-store"}
        )
