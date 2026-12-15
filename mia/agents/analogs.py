"""Historical analogs: past windows whose daily-return shape resembles the latest window.

The distance is Euclidean on returns scaled by the series' own daily volatility, so a quiet period
and a volatile one can match on shape without matching on level. A candidate must have its
forward outcome already observed at the last bar, so nothing after the question's cut-off is used.
Matches are chosen greedily and never overlap each other. This is a description of past
resemblance in one series, not a forecast.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Analog:
    start: date
    end: date
    distance: float
    forward_return_pct: float


def find_analogs(
    bars: list[tuple[date, float]],
    *,
    window: int = 20,
    horizon: int = 20,
    top: int = 3,
) -> tuple[list[Analog], list[str]]:
    """Return up to ``top`` analogs, nearest first, and any reasons none could be formed."""
    closes = sorted(bars)
    n = len(closes)
    if window < 2 or horizon < 1 or top < 1:
        raise ValueError("window must be at least 2, horizon at least 1 and top at least 1")
    needed = 2 * window + horizon + 1
    if n < needed:
        return [], [f"Analogs need {needed} daily closes; {n} are known at this time."]

    returns = [0.0]
    for i in range(1, n):
        prev, cur = closes[i - 1][1], closes[i][1]
        returns.append(math.log(cur / prev) if prev > 0 and cur > 0 else 0.0)
    mean = sum(returns[1:]) / (n - 1)
    sd = math.sqrt(sum((r - mean) ** 2 for r in returns[1:]) / (n - 1))
    if sd == 0:
        return [], ["The daily returns have no variation, so no shape can be compared."]
    scaled = [r / sd for r in returns]

    last = n - 1
    current = scaled[last - window + 1 : last + 1]
    # A candidate ends at bar ``end``: its returns are end-window+1..end. It must end early enough
    # that its horizon closes by the last bar, and before the current window begins.
    candidates: list[tuple[float, int]] = []
    for end in range(window, last - horizon + 1):
        if end >= last - window + 1:
            break
        window_returns = scaled[end - window + 1 : end + 1]
        distance = math.sqrt(
            sum((a - b) ** 2 for a, b in zip(current, window_returns, strict=True))
        )
        candidates.append((distance, end))
    candidates.sort()

    chosen: list[Analog] = []
    used_ends: list[int] = []
    for distance, end in candidates:
        if len(chosen) >= top:
            break
        if any(abs(end - other) < window for other in used_ends):
            continue
        used_ends.append(end)
        close_end = closes[end][1]
        forward = closes[end + horizon][1]
        chosen.append(
            Analog(
                start=closes[end - window + 1][0],
                end=closes[end][0],
                distance=distance,
                forward_return_pct=(forward / close_end - 1.0) * 100.0,
            )
        )
    if not chosen:
        return [], ["No past window ends early enough to have a known forward outcome."]
    return chosen, []
