"""Macro event study: how a macro series moved in the window after dated events, against the
unconditional distribution of the same change over all days.

Windows are calendar days. The base is the last observation strictly before the event day (the
event day's own move is included in the window), and the end is the last observation on or
before ``event day + horizon_days``. A window is used only when both ends are no older than
``max_staleness_days``; a monthly or weekly series therefore yields few usable events, and that
is reported, not filled. Event dates are the dates the source published, never inferred from the
outcome. The result is descriptive: it is an association in a historical sample, not a causal
effect, and the t-statistic ignores serial dependence.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import numpy as np
from scipy import stats as sps
from sqlalchemy.ext.asyncio import AsyncSession

from mia.db.models import MarketEvent
from mia.events.store import latest_events
from mia.research.data import Mode, load_economic_panel

MIN_EVENTS = 10
MAX_CODES = 20

CAVEATS = [
    "Descriptive association in a historical sample; not a causal effect.",
    "Change is in the series' own units (levels, not returns).",
    "Overlapping windows are not independent; the t-statistic is indicative only.",
]


def _window_changes(days: np.ndarray, vals: np.ndarray, bases: np.ndarray, horizon: int,
                    stale: int) -> np.ndarray:  # fmt: skip
    """Change over each window. ``bases`` are ordinal event dates; NaN marks unusable windows."""
    ib = np.searchsorted(days, bases - 1, side="right") - 1
    ie = np.searchsorted(days, bases + horizon, side="right") - 1
    valid_b = ib >= 0
    valid_e = ie >= 0
    ib_c = np.clip(ib, 0, len(days) - 1)
    ie_c = np.clip(ie, 0, len(days) - 1)
    ok = (
        valid_b
        & valid_e
        & (ie > ib)
        & (bases - 1 - days[ib_c] <= stale)
        & (bases + horizon - days[ie_c] <= stale)
    )
    out = np.full(len(bases), np.nan)
    out[ok] = vals[ie_c[ok]] - vals[ib_c[ok]]
    return out


def _summary(event: np.ndarray, baseline: np.ndarray) -> dict[str, Any]:
    e = event[np.isfinite(event)]
    u = baseline[np.isfinite(baseline)]
    out: dict[str, Any] = {
        "events_usable": int(e.size),
        "baseline_windows": int(u.size),
        "sufficient": bool(e.size >= MIN_EVENTS),
        "mean_event_change": None,
        "median_event_change": None,
        "share_event_positive": None,
        "mean_baseline_change": None,
        "difference": None,
        "t_stat": None,
        "p_value": None,
    }
    if e.size:
        out["mean_event_change"] = float(e.mean())
        out["median_event_change"] = float(np.median(e))
        out["share_event_positive"] = float((e > 0).mean())
    if u.size:
        out["mean_baseline_change"] = float(u.mean())
    if e.size >= 2 and u.size >= 2 and out["mean_event_change"] is not None:
        out["difference"] = out["mean_event_change"] - out["mean_baseline_change"]
        t, p = sps.ttest_ind(e, u, equal_var=False)
        if np.isfinite(t):
            out["t_stat"] = float(t)
            out["p_value"] = float(p)
    return out


async def macro_event_study(
    session: AsyncSession,
    *,
    event_type: str,
    codes: list[str],
    known_at: datetime,
    mode: Mode = "point_in_time",
    horizon_days: int = 5,
    max_staleness_days: int = 7,
    include_estimated: bool = False,
) -> dict[str, Any]:
    if not 1 <= horizon_days <= 60:
        raise ValueError("horizon_days must be between 1 and 60")
    if not 0 <= max_staleness_days <= 30:
        raise ValueError("max_staleness_days must be between 0 and 30")
    if not 1 <= len(codes) <= MAX_CODES:
        raise ValueError(f"codes must name between 1 and {MAX_CODES} series")

    clause = MarketEvent.event_type == event_type
    if not include_estimated:
        clause = clause & (MarketEvent.status == "confirmed")
    query = latest_events(known_at).where(clause)
    rows = (await session.execute(query)).scalars().all()
    dates = sorted({r.occurred_at.astimezone(UTC).date() for r in rows})
    event_ordinals = np.array([d.toordinal() for d in dates], dtype=np.int64)

    panel = await load_economic_panel(
        session, codes, mode=mode, as_of=known_at if mode == "point_in_time" else None
    )
    per_code: dict[str, Any] = {}
    for code in codes:
        if code not in panel.frame.columns:
            per_code[code] = {"status": "no_data"}
            continue
        s = panel.frame.select(["obs_date", code]).drop_nulls()
        if s.height < 2:
            per_code[code] = {"status": "insufficient_observations"}
            continue
        days = np.array([d.toordinal() for d in s["obs_date"].to_list()], dtype=np.int64)
        vals = s[code].to_numpy().astype(np.float64)
        event = _window_changes(days, vals, event_ordinals, horizon_days, max_staleness_days)
        baseline = _window_changes(days, vals, days + 1, horizon_days, max_staleness_days)
        per_code[code] = {"status": "ok", **_summary(event, baseline)}

    return {
        "event_type": event_type,
        "events_known_at": known_at.isoformat(),
        "event_days": len(dates),
        "event_rows": len(rows),
        "include_estimated": include_estimated,
        "horizon_days": horizon_days,
        "max_staleness_days": max_staleness_days,
        "min_events": MIN_EVENTS,
        "codes": per_code,
        "provenance": panel.provenance,
        "caveats": CAVEATS,
    }
