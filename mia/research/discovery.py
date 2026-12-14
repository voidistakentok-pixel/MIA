"""In-sample discovery with out-of-sample confirmation.

The sample is split by date. Candidate relations (ordered pair, lag 0..max_lag) are scored on the
earlier part only, corrected with Benjamini-Hochberg across every candidate, and kept if they clear
the q threshold, an effect floor, and sign stability. Survivors are then re-tested on the later
holdout, which the search never saw. Only holdout confirmation counts as a finding, and even a
confirmed relation is an association, not a trading rule.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from itertools import combinations
from typing import Any

import numpy as np
import polars as pl

from mia.research.cross_asset import _series, transform
from mia.research.multiple_testing import benjamini_hochberg
from mia.research.stats import pearson

UNIVERSE: tuple[tuple[str, str], ...] = (
    ("FRED.VIXCLS", "diff"),
    ("FRED.BAMLH0A0HYM2", "diff"),
    ("FRED.DTWEXBGS", "log_diff"),
    ("FRED.DCOILWTICO", "log_diff"),
    ("UST.YC.2Y", "diff"),
    ("UST.YC.10Y", "diff"),
    ("UST.YC.30Y", "diff"),
)
MIN_OBS = 60
Q_THRESHOLD = 0.05
MIN_ABS_R = 0.05
SPLIT = 2 / 3


@dataclass(frozen=True)
class Candidate:
    left: str
    right: str
    lag: int


def _joint(panel: pl.DataFrame, left: str, right: str) -> pl.DataFrame:
    lt = transform(_series(panel, left), dict(UNIVERSE)[left]).rename({"x": "left"})
    rt = transform(_series(panel, right), dict(UNIVERSE)[right]).rename({"x": "right"})
    return lt.join(rt, on="date", how="inner").sort("date")


def _lagged(joined: pl.DataFrame, lag: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """x(t) against y(t+lag), with the target date kept for segmenting."""
    x = joined["left"].to_numpy().astype(float)
    y = joined["right"].to_numpy().astype(float)
    dates = joined["date"].to_numpy()
    if lag == 0:
        return x, y, dates
    return x[:-lag], y[lag:], dates[lag:]


def _stats(x: np.ndarray, y: np.ndarray) -> dict[str, Any]:
    c = pearson(x, y)
    return {"r": c.r, "n": c.n, "p_value": c.p_value, "ci_low": c.ci_low, "ci_high": c.ci_high}


def discover(panel: pl.DataFrame, *, max_lag: int = 5) -> dict[str, Any]:
    """Run discovery on the in-sample part and confirm survivors on the holdout."""
    joins: dict[tuple[str, str], pl.DataFrame] = {}
    candidates: list[Candidate] = []
    for (a, _), (b, _) in combinations(UNIVERSE, 2):
        joined = _joint(panel, a, b)
        if len(joined) < MIN_OBS:
            continue
        joins[(a, b)] = joined
        candidates.append(Candidate(a, b, 0))
        for lag in range(1, max_lag + 1):
            candidates.append(Candidate(a, b, lag))
            candidates.append(Candidate(b, a, lag))
    # Pairs whose joined sample is too short are not tested at all; this is reported.
    short = [f"{a}~{b}" for (a, _), (b, _) in combinations(UNIVERSE, 2) if (a, b) not in joins]

    # Date cut-off: the in-sample period is everything before the split point of the union of dates.
    all_dates = sorted({d for j in joins.values() for d in j["date"].to_list()})
    if not all_dates:
        return {"status": "insufficient_data", "tested": 0, "discoveries": [], "short_pairs": short}
    cut: date = all_dates[int(len(all_dates) * SPLIT)]

    lookup: dict[tuple[str, str], pl.DataFrame] = {}
    for (a, b), j in joins.items():
        lookup[(a, b)] = j
        lookup[(b, a)] = j.select(
            pl.col("date"), pl.col("right").alias("left"), pl.col("left").alias("right")
        )

    in_rows: list[dict[str, Any]] = []
    untestable_in_sample: set[str] = set()
    for cand in candidates:
        key = (cand.left, cand.right)
        if key not in lookup:
            continue
        x, y, dates = _lagged(lookup[key], cand.lag)
        seg_in = dates < np.datetime64(cut)
        if seg_in.sum() < MIN_OBS:
            untestable_in_sample.add(f"{cand.left}~{cand.right}")
            continue
        s = _stats(x[seg_in], y[seg_in])
        in_rows.append({"cand": cand, "in": s})

    q_in = benjamini_hochberg([r["in"]["p_value"] for r in in_rows]) if in_rows else []
    selected: list[dict[str, Any]] = []
    for row, q in zip(in_rows, q_in, strict=True):
        row["in"]["q_value"] = float(q)
        if q < Q_THRESHOLD and abs(row["in"]["r"]) >= MIN_ABS_R:
            selected.append(row)

    # Holdout confirmation on the survivors only.
    holdout_rows: list[dict[str, Any]] = []
    for row in selected:
        cand = row["cand"]
        x, y, dates = _lagged(lookup[(cand.left, cand.right)], cand.lag)
        seg_out = dates >= np.datetime64(cut)
        if seg_out.sum() < MIN_OBS:
            row["holdout"] = {"n": int(seg_out.sum()), "status": "insufficient_holdout"}
            continue
        s = _stats(x[seg_out], y[seg_out])
        row["holdout"] = s
        holdout_rows.append(row)
    q_out = (
        benjamini_hochberg([r["holdout"]["p_value"] for r in holdout_rows]) if holdout_rows else []
    )
    for row, q in zip(holdout_rows, q_out, strict=True):
        row["holdout"]["q_value"] = float(q)
        same_sign = np.sign(row["holdout"]["r"]) == np.sign(row["in"]["r"])
        row["confirmed"] = bool(q < Q_THRESHOLD and same_sign)

    discoveries = []
    for row in selected:
        cand = row["cand"]
        confirmed = bool(row.get("confirmed", False))
        discoveries.append(
            {
                "left": cand.left,
                "right": cand.right,
                "lag": cand.lag,
                "in_sample": row["in"],
                "holdout": row.get("holdout"),
                "status": "confirmed_out_of_sample" if confirmed else "not_confirmed_out_of_sample",
            }
        )
    discoveries.sort(key=lambda d: (d["status"], d["in_sample"]["q_value"]))
    return {
        "status": "computed",
        "split_date": cut.isoformat(),
        "in_sample_start": all_dates[0].isoformat(),
        "holdout_end": all_dates[-1].isoformat(),
        "tested": len(in_rows),
        "selected_in_sample": len(selected),
        "confirmed": sum(1 for d in discoveries if d["status"] == "confirmed_out_of_sample"),
        "fdr_threshold": Q_THRESHOLD,
        "min_abs_r": MIN_ABS_R,
        "short_pairs": short,
        "no_in_sample_data": sorted(untestable_in_sample),
        "discoveries": discoveries,
    }
