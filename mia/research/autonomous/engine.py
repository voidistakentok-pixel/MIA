"""Pure logic for the autonomous research loop: scan, generate, rank, test, monitor.

Every candidate that has enough in-sample data is tested, so the multiple-testing family is the
full candidate set and ranking cannot change which hypotheses are corrected. Ranking only orders
the output. A hypothesis is Validated only if it clears the in-sample gates and then holds on a
holdout the search never saw. Every result is an association; nothing here produces a trade.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from itertools import combinations
from typing import Any

import numpy as np
import polars as pl

from mia.research.autonomous.statuses import (
    AWAITING,
    FAILED,
    INCONCLUSIVE,
    PROPOSED,
    TESTING,
    VALIDATED,
)
from mia.research.cross_asset import _series, transform
from mia.research.data import frame_hash
from mia.research.discovery import (
    MIN_ABS_R,
    MIN_OBS,
    Q_THRESHOLD,
    SPLIT,
    UNIVERSE,
    _joint,
    _lagged,
    _stats,
)
from mia.research.multiple_testing import benjamini_hochberg
from mia.research.stats import partial_correlation

MAX_LAG = 5
CONTROL_CODE = "FRED.VIXCLS"
ANOMALY_Z = 4.0
STALE_DAYS = 10
FULL_TESTABILITY_OBS = 500

NAMES: dict[str, str] = {
    "FRED.VIXCLS": "CBOE VIX",
    "FRED.BAMLH0A0HYM2": "US high-yield option-adjusted spread",
    "FRED.DTWEXBGS": "broad US dollar index",
    "FRED.DCOILWTICO": "WTI crude oil price",
    "UST.YC.2Y": "2-year Treasury yield",
    "UST.YC.10Y": "10-year Treasury yield",
    "UST.YC.30Y": "30-year Treasury yield",
}
TRANSFORM_NAMES = {"diff": "daily change in level", "log_diff": "daily log change"}
STATISTICAL_METHOD = (
    "Pearson correlation of x(t) with y(t+lag) with a t-test p-value and Fisher-z interval. "
    "Benjamini-Hochberg across every in-sample candidate; a candidate is selected only if "
    "q < 0.05, |r| >= 0.05 and both in-sample halves share its sign. Selected candidates are "
    "re-scored on the holdout with their own Benjamini-Hochberg correction. A partial correlation "
    "controlling for the daily VIX change is reported where VIX is not in the pair; it does not "
    "gate the decision."
)
VALIDATION_APPROACH = (
    "Search uses only data before the split date. The holdout is the later part of the panel and "
    "is scored once per selected candidate. Validated hypotheses are re-scored on data after the "
    "holdout end by the monitor; a sign flip or q >= 0.05 on enough new data marks them Degraded."
)
LIMITATIONS = [
    "Association only: not causal, not a forecast, and not a trading rule.",
    "Inputs are the latest vintage of each series; historical revisions are not reproduced.",
    "One chronological split; the holdout is a single draw from one market history.",
    "No transaction-cost, execution, capacity or regime-change analysis.",
    "Only the seven series in the research universe are considered; no news or options data.",
]
CONFOUNDERS = [
    "Common macro drivers (growth, inflation, policy expectations) are not modelled.",
    "Market-wide risk appetite is only partly captured, by the VIX control where applicable.",
]


@dataclass(frozen=True)
class Spec:
    left: str
    right: str
    lag: int

    @property
    def key(self) -> str:
        return f"{self.left}~{self.right}@{self.lag}"

    @property
    def pair(self) -> frozenset[str]:
        return frozenset((self.left, self.right))


def candidates(max_lag: int = MAX_LAG) -> list[Spec]:
    """Every unordered pair at lag 0, and both directions at lags 1..max_lag."""
    out: list[Spec] = []
    for (a, _), (b, _) in combinations(UNIVERSE, 2):
        out.append(Spec(a, b, 0))
        for lag in range(1, max_lag + 1):
            out.append(Spec(a, b, lag))
            out.append(Spec(b, a, lag))
    return out


def scan_series(panel: pl.DataFrame) -> list[dict[str, Any]]:
    """Robust z-score of each series' latest transformed value, and how stale its last print is.

    Flags are attention markers only: they set the importance score and never gate testing.
    """
    end: date = panel["obs_date"].max()
    rows: list[dict[str, Any]] = []
    for code, kind in UNIVERSE:
        base = {"code": code, "name": NAMES[code], "transform": kind}
        if code not in panel.columns:
            rows.append(
                {**base, "present": False, "flagged": False, "reason": "series not ingested"}
            )
            continue
        x = transform(_series(panel, code), kind).filter(pl.col("x").is_finite())
        if len(x) < MIN_OBS:
            rows.append(
                {
                    **base,
                    "present": True,
                    "n": len(x),
                    "flagged": False,
                    "reason": f"{len(x)} observations; {MIN_OBS} required",
                }
            )
            continue
        vals = x["x"].to_numpy().astype(float)
        med = float(np.median(vals))
        scale = 1.4826 * float(np.median(np.abs(vals - med)))
        latest = float(vals[-1])
        z = 0.0 if scale == 0 else (latest - med) / scale
        last_date: date = x["date"][-1]
        stale = (end - last_date).days
        flagged = abs(z) >= ANOMALY_Z or stale > STALE_DAYS
        reasons = []
        if abs(z) >= ANOMALY_Z:
            reasons.append(f"latest change is {z:+.1f} robust SD from its history")
        if stale > STALE_DAYS:
            reasons.append(f"last print is {stale} days behind the panel end")
        rows.append(
            {
                **base,
                "present": True,
                "n": len(x),
                "latest_date": last_date.isoformat(),
                "latest_x": latest,
                "robust_z": z,
                "stale_days": stale,
                "flagged": flagged,
                "reason": "; ".join(reasons) or "within normal range",
            }
        )
    return rows


def _describe(spec: Spec) -> dict[str, Any]:
    left, right = NAMES[spec.left], NAMES[spec.right]
    kinds = dict(UNIVERSE)
    if spec.lag == 0:
        question = f"Do daily changes in the {left} and the {right} move together on the same day?"
        horizon = "same observation"
    else:
        question = (
            f"Does a daily change in the {left} tend to be followed by a change in the "
            f"{right} {spec.lag} shared observation(s) later?"
        )
        horizon = f"{spec.lag} shared observation(s) ahead"
    return {
        "research_question": question,
        "relationship": (
            "Pearson correlation between the transformed left series at t and the transformed "
            "right series at t+lag"
        ),
        "independent_variables": [
            {"code": spec.left, "name": NAMES[spec.left], "transform": kinds[spec.left]}
        ],
        "dependent_variables": [
            {"code": spec.right, "name": NAMES[spec.right], "transform": kinds[spec.right]}
        ],
        "time_horizon": horizon,
    }


def _same_sign(*values: float) -> bool:
    signs = [np.sign(v) for v in values]
    return bool(np.all(np.isfinite(values)) and signs[0] != 0 and all(s == signs[0] for s in signs))


def _stat_row(s: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {
        "n": int(s["n"]),
        "r": _f(s["r"]),
        "p_value": _f(s["p_value"]),
        "ci_low": _f(s["ci_low"]),
        "ci_high": _f(s["ci_high"]),
        **extra,
    }


def _f(value: Any) -> float | None:
    v = float(value)
    return v if np.isfinite(v) else None


def _oriented(joins: dict[tuple[str, str], pl.DataFrame]) -> dict[tuple[str, str], pl.DataFrame]:
    lookup: dict[tuple[str, str], pl.DataFrame] = {}
    for (a, b), j in joins.items():
        lookup[(a, b)] = j
        lookup[(b, a)] = j.select(
            pl.col("date"), pl.col("right").alias("left"), pl.col("left").alias("right")
        )
    return lookup


def evaluate(
    panel: pl.DataFrame,
    *,
    prior_keys: frozenset[str] = frozenset(),
    prior_pairs: frozenset[frozenset[str]] = frozenset(),
) -> dict[str, Any]:
    """Generate every candidate, rank them, test the testable ones, and decide each status.

    ``prior_keys`` and ``prior_pairs`` come from earlier runs and only affect novelty.
    """
    scan = scan_series(panel)
    present = {r["code"] for r in scan if r["present"]}
    flagged = {r["code"] for r in scan if r.get("flagged")}
    panel_start = panel["obs_date"].min()
    panel_end = panel["obs_date"].max()

    joins: dict[tuple[str, str], pl.DataFrame] = {}
    short: dict[str, int] = {}
    for (a, _), (b, _) in combinations(UNIVERSE, 2):
        if a not in present or b not in present:
            continue
        j = _joint(panel, a, b)
        if len(j) >= MIN_OBS:
            joins[(a, b)] = j
        else:
            short[f"{a}~{b}"] = len(j)
    lookup = _oriented(joins)

    all_dates = sorted({d for j in joins.values() for d in j["date"].to_list()})
    cut: date | None = all_dates[int(len(all_dates) * SPLIT)] if all_dates else None
    holdout_end = all_dates[-1].isoformat() if all_dates else None
    vix = None
    if CONTROL_CODE in present:
        vix = transform(_series(panel, CONTROL_CODE), "diff").rename({"x": "vix"})

    records: list[dict[str, Any]] = []
    for spec in candidates():
        joined = lookup.get((spec.left, spec.right))
        n_pair = (
            len(joined)
            if joined is not None
            else short.get(f"{spec.left}~{spec.right}", short.get(f"{spec.right}~{spec.left}", 0))
        )
        missing = [c for c in (spec.left, spec.right) if c not in present]
        novelty = 0.0 if spec.key in prior_keys else 0.5 if spec.pair in prior_pairs else 1.0
        importance = 1.0 if (spec.left in flagged or spec.right in flagged) else 0.5
        testability = min(1.0, n_pair / FULL_TESTABILITY_OBS) if n_pair >= MIN_OBS else 0.0
        rec: dict[str, Any] = {
            "hypothesis_key": spec.key,
            "left": spec.left,
            "right": spec.right,
            "lag": spec.lag,
            **_describe(spec),
            "statistical_method": STATISTICAL_METHOD,
            "validation_approach": VALIDATION_APPROACH,
            "limitations": LIMITATIONS,
            "confounding_factors": CONFOUNDERS
            + (
                []
                if CONTROL_CODE in spec.pair
                else ["Daily VIX change is controlled in the partial correlation."]
            ),
            "historical_sample": {
                "panel_start": panel_start.isoformat() if panel_start else None,
                "panel_end": panel_end.isoformat() if panel_end else None,
                "joined_n": n_pair,
                "split_date": cut.isoformat() if cut else None,
                "holdout_end": holdout_end,
            },
            "scan_flags": [r for r in scan if r["code"] in (spec.left, spec.right)],
            "novelty": novelty,
            "importance": importance,
            "testability": testability,
            "rank_score": (novelty + importance + testability) / 3,
            "events": [{"status": PROPOSED, "reason": "generated from the candidate family"}],
            "results": {},
            "experiment": None,
            "_spec": spec,
            "_joined": joined,
        }
        if missing:
            rec["_awaiting"] = f"series not ingested: {', '.join(missing)}"
        elif joined is None:
            rec["_awaiting"] = (
                f"joined sample {n_pair} observations; {MIN_OBS} required"
                if n_pair
                else "no joined observations for this pair"
            )
        records.append(rec)

    ranked = sorted(records, key=lambda r: (-r["rank_score"], r["hypothesis_key"]))
    for position, rec in enumerate(ranked, start=1):
        rec["rank"] = position

    tested = _test(records, lookup, cut, vix)
    for rec in records:
        if "_awaiting" in rec:
            rec["events"].append({"status": AWAITING, "reason": rec["_awaiting"]})
        rec["status"] = rec["events"][-1]["status"]
        rec["status_reason"] = rec["events"][-1]["reason"]

    counts: dict[str, int] = {}
    for rec in records:
        counts[rec["status"]] = counts.get(rec["status"], 0) + 1
    return {
        "scan": scan,
        "panel_start": panel_start.isoformat() if panel_start else None,
        "panel_end": panel_end.isoformat() if panel_end else None,
        "split_date": cut.isoformat() if cut else None,
        "holdout_end": holdout_end,
        "candidates": len(records),
        "tested": tested["tested"],
        "selected_in_sample": tested["selected"],
        "validated": counts.get(VALIDATED, 0),
        "status_counts": counts,
        "short_pairs": short,
        "hypotheses": [_public(r) for r in ranked],
    }


def _test(
    records: list[dict[str, Any]],
    lookup: dict[tuple[str, str], pl.DataFrame],
    cut: date | None,
    vix: pl.DataFrame | None,
) -> dict[str, int]:
    """In-sample search, BH across all in-sample candidates, then holdout for the selected ones."""
    if cut is None:
        return {"tested": 0, "selected": 0}
    cut64 = np.datetime64(cut)
    in_rows: list[dict[str, Any]] = []
    for rec in records:
        if "_awaiting" in rec:
            continue
        spec: Spec = rec["_spec"]
        joined = rec["_joined"]
        x, y, dates = _lagged(joined, spec.lag)
        seg_in = dates < cut64
        n_in = int(seg_in.sum())
        if n_in < MIN_OBS:
            rec["events"].append({"status": TESTING, "reason": "in-sample search"})
            rec["events"].append(
                {"status": INCONCLUSIVE, "reason": f"in-sample sample {n_in} below {MIN_OBS}"}
            )
            continue
        idx = np.flatnonzero(seg_in)
        half = len(idx) // 2
        first, second = idx[:half], idx[half:]
        s_in = _stats(x[seg_in], y[seg_in])
        s_first = _stats(x[first], y[first])
        s_second = _stats(x[second], y[second])
        in_rows.append(
            {
                "rec": rec,
                "spec": spec,
                "x": x,
                "y": y,
                "dates": dates,
                "in": s_in,
                "first": s_first,
                "second": s_second,
            }
        )

    q_in = benjamini_hochberg([row["in"]["p_value"] for row in in_rows]) if in_rows else []
    selected: list[dict[str, Any]] = []
    for row, q in zip(in_rows, q_in, strict=True):
        s = row["in"]
        s["q_value"] = float(q)
        stable = _same_sign(s["r"], row["first"]["r"], row["second"]["r"])
        ok_q = q < Q_THRESHOLD
        ok_r = abs(s["r"]) >= MIN_ABS_R if np.isfinite(s["r"]) else False
        rec = row["rec"]
        rec["events"].append({"status": TESTING, "reason": "in-sample search"})
        rec["results"]["in_sample"] = _stat_row(
            s, q_value=float(q), passed=bool(ok_q and ok_r and stable)
        )
        rec["results"]["in_sample_first_half"] = _stat_row(row["first"])
        rec["results"]["in_sample_second_half"] = _stat_row(row["second"])
        rec["experiment"] = {
            "design": {
                "left": row["spec"].left,
                "right": row["spec"].right,
                "lag": row["spec"].lag,
                "estimator": "pearson",
                "split_date": cut.isoformat(),
                "fdr_threshold": Q_THRESHOLD,
                "min_abs_r": MIN_ABS_R,
            },
            "data_hash": frame_hash(rec["_joined"]),
        }
        if ok_q and ok_r and stable:
            row["selected"] = True
            selected.append(row)
            continue
        reasons = []
        if not ok_q:
            reasons.append(f"not significant after BH (q={q:.3f}, need < {Q_THRESHOLD})")
        if not ok_r:
            reasons.append(f"|r|={abs(s['r']):.3f} below the {MIN_ABS_R} floor")
        if not stable:
            reasons.append("in-sample halves do not share the sign")
        rec["events"].append({"status": FAILED, "reason": "; ".join(reasons)})

    out_rows: list[dict[str, Any]] = []
    for row in selected:
        spec = row["spec"]
        rec = row["rec"]
        seg_out = row["dates"] >= cut64
        n_out = int(seg_out.sum())
        if n_out < MIN_OBS:
            rec["events"].append({"status": TESTING, "reason": "holdout confirmation"})
            rec["events"].append(
                {"status": INCONCLUSIVE, "reason": f"holdout sample {n_out} below {MIN_OBS}"}
            )
            rec["results"]["holdout"] = {"n": n_out, "passed": None}
            continue
        s_out = _stats(row["x"][seg_out], row["y"][seg_out])
        row["out"] = s_out
        out_rows.append(row)
        rec["events"].append({"status": TESTING, "reason": "holdout confirmation"})
        _controlled(row, spec, lookup, vix, cut)

    q_out = benjamini_hochberg([row["out"]["p_value"] for row in out_rows]) if out_rows else []
    for row, q in zip(out_rows, q_out, strict=True):
        s = row["out"]
        s["q_value"] = float(q)
        same = _same_sign(s["r"], row["in"]["r"])
        confirmed = bool(q < Q_THRESHOLD and same)
        rec = row["rec"]
        rec["results"]["holdout"] = _stat_row(s, q_value=float(q), passed=confirmed)
        if confirmed:
            rec["events"].append(
                {
                    "status": VALIDATED,
                    "reason": f"holdout r={s['r']:+.3f}, q={q:.3f}, sign matches in-sample",
                }
            )
            rec["experiment"]["design"]["expected_sign"] = int(np.sign(s["r"]))
            rec["experiment"]["design"]["holdout_end"] = rec["historical_sample"]["holdout_end"]
        else:
            if not same:
                why = "holdout sign differs from in-sample"
            else:
                why = f"holdout not significant after BH (q={q:.3f})"
            rec["events"].append({"status": FAILED, "reason": why})

    return {"tested": len(in_rows), "selected": len(selected)}


def _controlled(
    row: dict[str, Any],
    spec: Spec,
    lookup: dict[tuple[str, str], pl.DataFrame],
    vix: pl.DataFrame | None,
    cut: date,
) -> None:
    """Partial correlation controlling for the daily VIX change. Reported, not gating."""
    if vix is None or CONTROL_CODE in spec.pair:
        return
    joined = lookup[(spec.left, spec.right)].join(vix, on="date", how="inner").sort("date")
    x, y, dates = _lagged(joined, spec.lag)
    c = joined["vix"].to_numpy().astype(float)
    c = c if spec.lag == 0 else c[: -spec.lag]
    cut64 = np.datetime64(cut)
    for stage, seg in (
        ("controlled_in_sample", dates < cut64),
        ("controlled_holdout", dates >= cut64),
    ):
        if int(seg.sum()) < MIN_OBS:
            continue
        pc = partial_correlation(x[seg], y[seg], c[seg])
        row["rec"]["results"][stage] = _stat_row(
            {
                "r": pc.r,
                "n": pc.n,
                "p_value": pc.p_value,
                "ci_low": pc.ci_low,
                "ci_high": pc.ci_high,
            }
        )


def _public(rec: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in rec.items() if not k.startswith("_")}


def monitor_stats(panel: pl.DataFrame, *, left: str, right: str, lag: int, after: date) -> dict:
    """Re-score a pair on observations whose target date is after ``after``."""
    j = _joint(panel, left, right)
    x, y, dates = _lagged(j, lag)
    seg = dates > np.datetime64(after)
    return {
        **_stat_row(_stats(x[seg], y[seg])),
        "data_hash": frame_hash(j),
    }


def monitor_outcomes(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Decide Holding, Degraded or Awaiting data for each Validated hypothesis.

    ``items`` carry ``key``, ``expected_sign`` and ``stats`` (from ``monitor_stats``). BH is applied
    across the monitored family, as in discovery.
    """
    items = list(items)
    eligible = [it for it in items if it["stats"]["n"] >= MIN_OBS]
    q = benjamini_hochberg([it["stats"]["p_value"] for it in eligible]) if eligible else []
    qmap = {it["key"]: float(v) for it, v in zip(eligible, q, strict=True)}
    out: list[dict[str, Any]] = []
    for it in items:
        s = it["stats"]
        n = s["n"]
        if n < MIN_OBS:
            decision, reason = "awaiting_data", f"{n} new observations; {MIN_OBS} required"
        else:
            qv = qmap[it["key"]]
            r = s["r"]
            if r is None or not np.isfinite(r) or np.sign(r) != it["expected_sign"]:
                decision = "degraded"
                reason = f"sign on new data differs from validation (r={r})"
            elif qv >= Q_THRESHOLD:
                decision = "degraded"
                reason = f"no longer significant on new data (q={qv:.3f})"
            else:
                decision, reason = "holding", f"r={r:+.3f}, q={qv:.3f} on {n} new observations"
        out.append(
            {
                "key": it["key"],
                "decision": decision,
                "reason": reason,
                "q_value": qmap.get(it["key"]),
                **s,
            }
        )
    return out
