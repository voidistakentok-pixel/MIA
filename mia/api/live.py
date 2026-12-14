"""Live update channel for the dashboard.

``/ws/live`` tells an open page that stored data has changed, so the user can choose to refresh.
Messages carry no data, only a version string. The server checks the version every few seconds
with one query and pushes a ``changed`` notice only when it moves.

When MIA_API_KEY is set, the first client message must be ``{"type": "auth", "api_key": ...}``.
The HTTP perimeter middleware does not cover WebSockets, so the check happens here. Connections
are capped by MIA_LIVE_MAX_CONNECTIONS, and new connections are rate limited per client IP.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from mia.api.security import FixedWindowLimiter, key_matches
from mia.config import Settings

logger = logging.getLogger(__name__)
audit = logging.getLogger("mia.audit")

AUTH_TIMEOUT_SECONDS = 10.0
PING_SECONDS = 25.0
MAX_MESSAGE_BYTES = 1024
CLOSE_POLICY_VIOLATION = 1008
CLOSE_MESSAGE_TOO_BIG = 1009
CLOSE_TRY_AGAIN_LATER = 1013

# Counts and newest update times of the run tables the dashboard shows. Cheap on these tables.
VERSION_SQL = text(
    """
    SELECT
      (SELECT count(*) FROM ingestion_runs),
      (SELECT max(updated_at) FROM ingestion_runs),
      (SELECT count(*) FROM autonomous_runs),
      (SELECT max(updated_at) FROM autonomous_runs)
    """
)


async def data_version(engine: AsyncEngine) -> str:
    async with engine.connect() as conn:
        row = (await conn.execute(VERSION_SQL)).one()
    return "|".join("" if value is None else str(value) for value in row)


async def _version_or(engine: AsyncEngine, fallback: str) -> str:
    """A failed check keeps the last known version, so one bad query does not push a notice."""
    try:
        return await data_version(engine)
    except SQLAlchemyError as exc:
        logger.warning("live version check failed", extra={"error": type(exc).__name__})
        return fallback


def install_live(app: FastAPI, settings: Settings, poll_seconds: float = 5.0) -> None:
    expected = settings.api_key.get_secret_value() if settings.api_key else None
    attempts = FixedWindowLimiter(settings.rate_limit_per_minute)
    app.state.live_connections = 0

    @app.websocket("/ws/live")
    async def live(websocket: WebSocket) -> None:
        client = websocket.client.host if websocket.client else "unknown"
        await websocket.accept()
        if not attempts.allow(client):
            audit.info("live rate limited", extra={"client": client, "outcome": "rate_limited"})
            await _close(websocket, CLOSE_TRY_AGAIN_LATER, "rate limit exceeded")
            return
        if app.state.live_connections >= settings.live_max_connections:
            audit.info("live at capacity", extra={"client": client, "outcome": "at_capacity"})
            await _close(websocket, CLOSE_TRY_AGAIN_LATER, "too many live connections")
            return
        app.state.live_connections += 1
        try:
            await _serve(websocket, app.state.engine, expected, poll_seconds, client)
        finally:
            app.state.live_connections -= 1


async def _serve(
    websocket: WebSocket,
    engine: AsyncEngine,
    expected: str | None,
    poll_seconds: float,
    client: str,
) -> None:
    if expected is not None and not await _authenticated(websocket, expected):
        audit.info("live auth failed", extra={"client": client, "outcome": "unauthenticated"})
        await _close(websocket, CLOSE_POLICY_VIOLATION, "authentication failed")
        return
    try:
        last = await _version_or(engine, fallback="")
        await websocket.send_json({"type": "ready", "version": last})
        last_ping = time.monotonic()
        while True:
            # Wait for a client message or the poll interval, whichever comes first.
            try:
                message = await asyncio.wait_for(websocket.receive(), timeout=poll_seconds)
            except TimeoutError:
                message = None
            if message is not None:
                if message["type"] == "websocket.disconnect":
                    return
                if len((message.get("text") or "").encode("utf-8")) > MAX_MESSAGE_BYTES:
                    await _close(websocket, CLOSE_MESSAGE_TOO_BIG, "message too large")
                    return
                # Clients have nothing to send after auth; other messages are ignored.
            version = await _version_or(engine, fallback=last)
            if version != last:
                await websocket.send_json({"type": "changed", "version": version})
                last = version
            if time.monotonic() - last_ping >= PING_SECONDS:
                await websocket.send_json({"type": "ping"})
                last_ping = time.monotonic()
    except (WebSocketDisconnect, RuntimeError):
        # The client went away mid-send. Nothing to clean up beyond the connection count.
        return


async def _authenticated(websocket: WebSocket, expected: str) -> bool:
    try:
        raw = await asyncio.wait_for(websocket.receive_text(), timeout=AUTH_TIMEOUT_SECONDS)
    except (TimeoutError, WebSocketDisconnect, RuntimeError):
        return False
    if len(raw.encode("utf-8")) > MAX_MESSAGE_BYTES:
        return False
    try:
        payload = json.loads(raw)
    except ValueError:
        return False
    if not isinstance(payload, dict) or payload.get("type") != "auth":
        return False
    provided = payload.get("api_key")
    return isinstance(provided, str) and key_matches(provided, expected)


async def _close(websocket: WebSocket, code: int, reason: str) -> None:
    try:
        await websocket.close(code=code, reason=reason)
    except (WebSocketDisconnect, RuntimeError):
        pass
