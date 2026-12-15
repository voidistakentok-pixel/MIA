"""Per-second candles from Alpaca's live IEX trade stream.

One websocket serves every symbol a browser has asked for. Trades are bucketed into
one-second OHLCV bars kept in memory (the last BAR_LIMIT seconds per symbol). The stream
only runs while the API process is awake; a restart empties the tape.
"""

from __future__ import annotations

import asyncio
import calendar
import contextlib
import json
import logging
import time
from collections import deque
from dataclasses import dataclass

import websockets

logger = logging.getLogger(__name__)

STREAM_URL = "wss://stream.data.alpaca.markets/v2/iex"
BAR_LIMIT = 1800
MAX_SYMBOLS = 30


@dataclass
class Bar:
    time: int  # epoch seconds, UTC
    open: float
    high: float
    low: float
    close: float
    volume: int


def trade_second(stamp: str) -> int:
    """Whole-second epoch for an RFC-3339 trade timestamp; sub-second digits are dropped."""
    return calendar.timegm(time.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S"))


class SecondTape:
    def __init__(self, key_id: str, secret: str, *, url: str = STREAM_URL, stream: bool = True):
        self._key = key_id
        self._secret = secret
        self._url = url
        self._stream = stream
        self._bars: dict[str, deque[Bar]] = {}
        self._ws: websockets.ClientConnection | None = None
        self._task: asyncio.Task | None = None
        self.memo: dict[tuple, object] = {}
        self.status = "idle"
        self.last_error: str | None = None

    def bars(self, symbol: str) -> list[Bar]:
        return list(self._bars.get(symbol, ()))

    def watch(self, symbol: str) -> None:
        """Start streaming `symbol`. Raises ValueError once MAX_SYMBOLS are being streamed."""
        if symbol not in self._bars:
            if len(self._bars) >= MAX_SYMBOLS:
                raise ValueError(f"at most {MAX_SYMBOLS} symbols can be streamed at once")
            self._bars[symbol] = deque(maxlen=BAR_LIMIT)
            if self._ws is not None:
                asyncio.get_running_loop().create_task(self._subscribe([symbol]))
        if self._stream and (self._task is None or self._task.done()):
            self._task = asyncio.get_running_loop().create_task(self._run())

    def add_trade(self, symbol: str, price: float, size: int, stamp: str) -> None:
        sec = trade_second(stamp)
        bars = self._bars.setdefault(symbol, deque(maxlen=BAR_LIMIT))
        if bars and sec == bars[-1].time:
            bar = bars[-1]
            bar.high = max(bar.high, price)
            bar.low = min(bar.low, price)
            bar.close = price
            bar.volume += size
        elif bars and sec < bars[-1].time:
            return  # out-of-order print; the bucket it belongs to has already been emitted
        else:
            bars.append(Bar(sec, price, price, price, price, size))

    async def _subscribe(self, symbols: list[str]) -> None:
        if self._ws is None or not symbols:
            return
        try:
            await self._ws.send(json.dumps({"action": "subscribe", "trades": symbols}))
        except websockets.ConnectionClosed:
            pass  # the run loop reconnects and subscribes to everything again

    async def _run(self) -> None:
        backoff = 1.0
        while True:
            try:
                self.status = "connecting"
                async with websockets.connect(self._url, ping_interval=20) as ws:
                    self._ws = ws
                    auth = {"action": "auth", "key": self._key, "secret": self._secret}
                    await ws.send(json.dumps(auth))
                    await self._subscribe(list(self._bars))
                    async for raw in ws:
                        for msg in json.loads(raw):
                            kind = msg.get("T")
                            if kind == "t":
                                self.add_trade(msg["S"], float(msg["p"]), int(msg["s"]), msg["t"])
                            elif kind == "success" and msg.get("msg") == "authenticated":
                                self.status = "streaming"
                                self.last_error = None
                                backoff = 1.0
                            elif kind == "error":
                                raise RuntimeError(
                                    f"Alpaca stream error {msg.get('code')}: {msg.get('msg')}"
                                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - any stream failure triggers a reconnect
                self.status = "reconnecting"
                self.last_error = str(exc)[:200]
                logger.warning("alpaca stream dropped", extra={"error": self.last_error})
            finally:
                self._ws = None
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60.0)

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
