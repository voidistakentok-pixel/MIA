"""HTTP access for adapters: per-host pacing, bounded retries, and no credentials in logs."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

log = logging.getLogger(__name__)

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})


class IngestionError(Exception):
    """A provider request failed after retries, or a payload could not be parsed."""


@dataclass(frozen=True)
class Response:
    url: str
    status: int
    content_type: str
    body: bytes

    def json(self) -> Any:
        import json

        return json.loads(self.body)


class HttpFetcher:
    def __init__(
        self,
        *,
        timeout_seconds: float = 30.0,
        user_agent: str = "market-intelligence-ai research (no contact configured)",
        min_interval_seconds: dict[str, float] | None = None,
        max_attempts: int = 3,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._client = client or httpx.AsyncClient(
            timeout=timeout_seconds,
            headers={"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"},
            follow_redirects=True,
        )
        self._owns_client = client is None
        self._min_interval = min_interval_seconds or {}
        self._last_request: dict[str, float] = {}
        self._max_attempts = max_attempts
        self._lock = asyncio.Lock()

    async def __aenter__(self) -> HttpFetcher:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _pace(self, host: str) -> None:
        interval = self._min_interval.get(host, 0.0)
        async with self._lock:
            last = self._last_request.get(host)
            if last is not None and interval > 0:
                wait = interval - (time.monotonic() - last)
                if wait > 0:
                    await asyncio.sleep(wait)
            self._last_request[host] = time.monotonic()

    async def get(
        self,
        url: str,
        *,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        return await self._send("GET", url, params=params, headers=headers)

    async def post_json(
        self, url: str, payload: dict[str, Any], *, headers: dict[str, str] | None = None
    ) -> Response:
        return await self._send("POST", url, json=payload, headers=headers)

    async def _send(self, method: str, url: str, **kwargs: Any) -> Response:
        host = httpx.URL(url).host
        safe_url = _redact(url)
        last_error: str = ""
        for attempt in range(1, self._max_attempts + 1):
            await self._pace(host)
            try:
                resp = await self._client.request(method, url, **kwargs)
            except httpx.TransportError as exc:
                last_error = f"transport error: {type(exc).__name__}"
            else:
                if resp.status_code < 400:
                    return Response(
                        url=safe_url,
                        status=resp.status_code,
                        content_type=resp.headers.get("content-type", ""),
                        body=resp.content,
                    )
                last_error = f"HTTP {resp.status_code}"
                if resp.status_code not in RETRY_STATUSES:
                    break
            log.warning(
                "request failed, retrying",
                extra={"url": safe_url, "attempt": attempt, "reason": last_error},
            )
            if attempt < self._max_attempts:
                await asyncio.sleep(2 ** (attempt - 1))
        raise IngestionError(f"{method} {safe_url} failed: {last_error}")


_SECRET_PARAMS = ("api_key", "apikey", "registrationkey", "key")


def _redact(url: str) -> str:
    """Remove credential query parameters so URLs can be logged and stored safely."""
    parsed = httpx.URL(url)
    if not parsed.params:
        return str(parsed)
    params = dict(parsed.params.multi_items())
    for name in list(params):
        if name.lower() in _SECRET_PARAMS:
            params[name] = "REDACTED"
    return str(parsed.copy_with(params=params))
