"""API perimeter: optional API key, per-client rate limits, audit log and security headers.

Scope is /api/* only. /health, /health/ready and the static dashboard at /app stay public because
the dashboard holds no data and the health checks must work for load balancers. Limits are kept in
memory, so they hold per process: run one worker, or add a shared limiter in front of several.
Client addresses come from the socket. Behind a reverse proxy, configure uvicorn's forwarded-ip
handling for that proxy only; X-Forwarded-For is never trusted here.
"""

from __future__ import annotations

import hmac
import logging
import time
from collections.abc import Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from mia.config import Settings

audit = logging.getLogger("mia.audit")
API_PREFIX = "/api/"
ASK_PATH = "/api/agents/ask"
_MAX_TRACKED_WINDOWS = 10_000


class FixedWindowLimiter:
    """Counts requests per key in one-minute windows. A limit of 0 allows everything."""

    def __init__(self, limit_per_minute: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.limit = limit_per_minute
        self._clock = clock
        self._counts: dict[tuple[str, int], int] = {}

    def allow(self, key: str) -> bool:
        if self.limit == 0:
            return True
        window = int(self._clock() // 60)
        if len(self._counts) > _MAX_TRACKED_WINDOWS:
            self._counts = {k: v for k, v in self._counts.items() if k[1] == window}
        count = self._counts.get((key, window), 0)
        if count >= self.limit:
            return False
        self._counts[(key, window)] = count + 1
        return True


def key_matches(provided: str | None, expected: str) -> bool:
    """Constant-time comparison, so response timing does not reveal the key."""
    if not provided:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def install_perimeter(app: FastAPI, settings: Settings) -> None:
    expected = settings.api_key.get_secret_value() if settings.api_key else None
    general = FixedWindowLimiter(settings.rate_limit_per_minute)
    ask = FixedWindowLimiter(settings.ask_rate_limit_per_minute)

    @app.middleware("http")
    async def perimeter(request: Request, call_next):
        path = request.url.path
        response: Response
        if not path.startswith(API_PREFIX):
            response = await call_next(request)
            return _with_security_headers(response)

        client = request.client.host if request.client else "unknown"
        outcome = "ok"
        if not general.allow(client) or (
            request.method == "POST" and path == ASK_PATH and not ask.allow(client)
        ):
            outcome = "rate_limited"
            response = JSONResponse({"detail": "rate limit exceeded"}, status_code=429)
        elif expected is not None and not key_matches(request.headers.get("x-api-key"), expected):
            outcome = "unauthenticated"
            response = JSONResponse({"detail": "API key required"}, status_code=401)
        else:
            response = await call_next(request)

        response.headers["Cache-Control"] = "no-store"
        audit.info(
            "api request",
            extra={
                "method": request.method,
                "path": path,
                "status": response.status_code,
                "client": client,
                "outcome": outcome,
            },
        )
        return _with_security_headers(response)


def _with_security_headers(response: Response) -> Response:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response
