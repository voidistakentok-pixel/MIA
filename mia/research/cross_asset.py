"""Cross-asset association research on differenced series.

Every pair is tested on changes, not levels: correlating two trending levels produces large,
meaningless correlations. Each series is transformed on its own non-null sequence before the
join, so holidays and reporting gaps do not create false lags. Results are associations in a
historical sample. They are never converted into trading rules and carry no causal claim.

Pairs whose inputs are missing are reported as blocked with the reason. They are not filled.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import polars as pl

from mia.research.multiple_testing import benjamini_hochberg
from mia.research.stats import (
    conditional_correlation,
    lead_lag,
    mutual_information,
    ols_hac,
    pearson,
    spearman,
)

MIN_OBS = 60
SIGNIFICANCE = 0.05


@dataclass(frozen=True)
class PairSpec:
    key: str
    name: str
    left: str
    right: str
    transform: str  # diff | log_diff | monthly_log_diff | monthly_diff
    frequency: str  # D | M
    rationale: str
    condition: str | None = "FRED.VIXCLS"
    right_transform: str | None = None  # defaults to ``transform``
    weekdays_only: bool = False  # drop weekend rows (for series quoted every calendar day)


PAIRS: tuple[PairSpec, ...] = (
    PairSpec(
        "hy_oas_vs_vix",
        "High-yield spread change vs VIX change",
        "FRED.BAMLH0A0HYM2",
        "FRED.VIXCLS",
        "diff",
        "D",
        "Credit spreads and implied equity volatility both price risk appetite.",
    ),
    PairSpec(
        "usd_vs_vix",
        "Broad dollar change vs VIX change",
        "FRED.DTWEXBGS",
        "FRED.VIXCLS",
        "log_diff",
        "D",
        "Dollar strength often coincides with risk-off episodes.",
    ),
    PairSpec(
        "oil_vs_vix",
        "WTI log return vs VIX change",
        "FRED.DCOILWTICO",
        "FRED.VIXCLS",
        "log_diff",
        "D",
        "Oil shocks can feed through to market-wide volatility.",
    ),
    PairSpec(
        "ust10y_vs_ust2y",
        "10-year vs 2-year Treasury yield change",
        "UST.YC.10Y",
        "UST.YC.2Y",
        "diff",
        "D",
        "Policy expectations move the front end and the long end together; a sanity check.",
    ),
    PairSpec(
        "ust10y_vs_hy_oas",
        "10-year yield change vs high-yield spread change",
        "UST.YC.10Y",
        "FRED.BAMLH0A0HYM2",
        "diff",
        "D",
        "Rates and credit spreads respond to growth expectations; sign is not fixed a priori.",
    ),
    PairSpec(
        "oil_vs_cpi",
        "WTI monthly log change vs CPI monthly log change",
        "FRED.DCOILWTICO",
        "BLS.CPI.SA",
        "monthly_log_diff",
        "M",
        "Energy prices feed headline inflation. Monthly averages and SA CPI; 2016 onward.",
        condition=None,
    ),
    PairSpec(
        "payrolls_vs_unemployment",
        "Payroll change vs unemployment-rate change",
        "BLS.PAYEMS",
        "BLS.UNRATE",
        "monthly_diff",
        "M",
        "Labour-market consistency check (Okun-type relation).",
        condition=None,
    ),
    PairSpec(
        "gold_vs_real_rates",
        "Gold log return vs 10-year TIPS real yield change",
        "GOLDAPI.XAU_USD",
        "FRED.DFII10",
        "log_diff",
        "D",
        "Gold carries no yield, so a rise in real yields raises its opportunity cost.",
        right_transform="diff",
        weekdays_only=True,
    ),
)

# Each blocked entry: (key, name, required codes, reason). Reasons are checked against the data.
BLOCKED_TEMPLATES: tuple[tuple[str, str, tuple[str, ...], str], ...] = (
    (
        "equity_index_vs_ust10y",
        "Equity index returns vs 10-year yield change",
        ("EQUITY_PRICES",),
        "No equity or ETF prices are stored; market_prices is empty. Needs a price source with "
        "a permitted licence (see the licence evaluation before any ingestion).",
    ),
    (
        "equity_vs_hy_oas",
        "Equity returns vs high-yield spread change",
        ("EQUITY_PRICES",),
        "No equity or ETF prices are stored.",
    ),
    (
        "sector_vs_index",
        "Sector ETF returns vs broad index",
        ("EQUITY_PRICES",),
        "Requires ETF price history; none is stored.",
    ),
)


def _series(frame: pl.DataFrame, code: str) -> pl.DataFrame:
    """Non-null (date, value) rows for one code, sorted by date."""
    return (
        frame.select(["obs_date", code])
        .drop_nulls(subset=[code])
        .rename({"obs_date": "date", code: "value"})
        .sort("date")
    )


def transform(df: pl.DataFrame, kind: str) -> pl.DataFrame:
    """Turn a (date, value) frame into a stationary (date, x) frame."""
    if kind == "diff":
        out = df.with_columns((pl.col("value") - pl.col("value").shift(1)).alias("x"))
    elif kind == "log_diff":
        pos = df.filter(pl.col("value") > 0)
        out = pos.with_columns((pl.col("value").log() - pl.col("value").log().shift(1)).alias("x"))
    elif kind == "monthly_log_diff":
        monthly = monthly_mean(df).filter(pl.col("value") > 0)
        out = monthly.with_columns(
            (pl.col("value").log() - pl.col("value").log().shift(1)).alias("x")
        )
    elif kind == "monthly_diff":
        out = monthly_mean(df).with_columns((pl.col("value") - pl.col("value").shift(1)).alias("x"))
    else:
        raise ValueError(f"unknown transform {kind!r}")
    return out.select(["date", "x"]).drop_nulls("x")


def monthly_mean(df: pl.DataFrame) -> pl.DataFrame:
    return (
        df.group_by_dynamic("date", every="1mo", period="1mo", closed="left", label="left")
        .agg(pl.col("value").mean())
        .sort("date")
    )


def _rolling_corr_summary(x: np.ndarray, y: np.ndarray, window: int) -> dict[str, Any]:
    if len(x) < window + 5:
        return {"window": window, "available": False}
    rs = []
    for i in range(window, len(x) + 1):
        c = pearson(x[i - window : i], y[i - window : i])
        if not np.isnan(c.r):
            rs.append(c.r)
    if not rs:
        return {"window": window, "available": False}
    arr = np.array(rs)
    return {
        "window": window,
        "available": True,
        "min": float(arr.min()),
        "median": float(np.median(arr)),
        "max": float(arr.max()),
        "last": float(arr[-1]),
        "share_positive": float(np.mean(arr > 0)),
    }


def _leg(panel: pl.DataFrame, code: str, kind: str, weekdays_only: bool) -> pl.DataFrame:
    series = _series(panel, code)
    if weekdays_only:
        series = series.filter(pl.col("date").dt.weekday() <= 5)
    return transform(series, kind)


def analyse_pair(
    spec: PairSpec, panel: pl.DataFrame, *, condition_panel: pl.DataFrame | None = None
) -> dict[str, Any]:
    """Compute association statistics for one pair. Returns the record and its raw lag tests."""
    left = _leg(panel, spec.left, spec.transform, spec.weekdays_only).rename({"x": "left"})
    right = _leg(
        panel, spec.right, spec.right_transform or spec.transform, spec.weekdays_only
    ).rename({"x": "right"})
    joined = left.join(right, on="date", how="inner").sort("date")
    if condition_panel is not None and spec.condition:
        cond_df = (
            condition_panel.select(["obs_date", spec.condition])
            .drop_nulls()
            .rename({"obs_date": "date", spec.condition: "cond"})
        )
        joined = joined.join(cond_df, on="date", how="inner")
    else:
        joined = joined.with_columns(pl.lit(None, dtype=pl.Float64).alias("cond"))
    x = joined["left"].to_numpy().astype(float)
    y = joined["right"].to_numpy().astype(float)
    dates = joined["date"].to_list()
    base: dict[str, Any] = {
        "key": spec.key,
        "name": spec.name,
        "left": spec.left,
        "right": spec.right,
        "transform": spec.transform,
        "right_transform": spec.right_transform or spec.transform,
        "weekdays_only": spec.weekdays_only,
        "frequency": spec.frequency,
        "rationale": spec.rationale,
        "status": "computed",
        "start": dates[0].isoformat() if dates else None,
        "end": dates[-1].isoformat() if dates else None,
    }
    n = len(x)
    if n < MIN_OBS:
        base.update(status="insufficient_data", n=n, reason=f"fewer than {MIN_OBS} joint obs")
        return {"record": base, "tests": []}

    max_lag = 5 if spec.frequency == "D" else 2
    window = 252 if spec.frequency == "D" else 24
    corr = pearson(x, y)
    rho = spearman(x, y)
    lags = lead_lag(x, y, max_lag)
    tests = [
        {"pair": spec.key, "lag": int(entry["lag"]), "p_value": float(entry["p_value"])}
        for entry in lags
        if not np.isnan(entry["p_value"])
    ]
    mi = mutual_information(x, y, bins=4, permutations=500, seed=0)
    ols = ols_hac(y, x, hac_lags=max(1, max_lag))
    half = n // 2
    first = pearson(x[:half], y[:half])
    second = pearson(x[half:], y[half:])
    cond_out: dict[str, Any] = {}
    cond_values = joined["cond"].to_numpy().astype(float)
    if not np.all(np.isnan(cond_values)):
        cc = conditional_correlation(x, y, cond_values)
        cond_out = {name: {"r": c.r, "n": c.n, "p_value": c.p_value} for name, c in cc.items()}
    base.update(
        n=n,
        start=dates[0].isoformat(),
        end=dates[-1].isoformat(),
        pearson={
            "r": corr.r,
            "ci_low": corr.ci_low,
            "ci_high": corr.ci_high,
            "p_value": corr.p_value,
        },
        spearman={"r": rho.r, "p_value": rho.p_value},
        lead_lag=lags,
        mutual_information={
            "nats": mi.nats,
            "bias_corrected": mi.bias_corrected,
            "permutation_p": mi.p_value,
            "bins": mi.bins,
        },
        ols_hac={"beta": ols.coef[1], "se_hac": ols.se_hac[1], "p_hac": ols.p_hac[1], "r2": ols.r2},
        subsample={
            "first_half": {"r": first.r, "n": first.n},
            "second_half": {"r": second.r, "n": second.n},
            "same_sign": bool(np.sign(first.r) == np.sign(second.r)),
        },
        rolling_correlation=_rolling_corr_summary(x, y, window),
        conditional_on_vix_tercile=cond_out,
    )
    return {"record": base, "tests": tests}


def finalise_tests(results: list[dict[str, Any]]) -> None:
    """Apply BH across every (pair, lag) test in the run, then assign verdicts in place."""
    flat = [t for r in results for t in r["tests"]]
    if flat:
        q = benjamini_hochberg([t["p_value"] for t in flat])
        for t, qv in zip(flat, q, strict=True):
            t["q_value"] = float(qv)
    by_key: dict[str, list[dict[str, Any]]] = {}
    for t in flat:
        by_key.setdefault(t["pair"], []).append(t)
    for r in results:
        rec = r["record"]
        if rec["status"] != "computed":
            continue
        tests = by_key.get(rec["key"], [])
        best = min(tests, key=lambda t: t["q_value"]) if tests else None
        rec["family_size"] = len(flat)
        rec["best_lag"] = best["lag"] if best else None
        rec["best_lag_q"] = best["q_value"] if best else None
        significant = bool(best and best["q_value"] < SIGNIFICANCE and best["lag"] == 0)
        rec["verdict"] = (
            "associated_at_lag_0_after_fdr"
            if significant
            else (
                "associated_at_other_lag_after_fdr"
                if best and best["q_value"] < SIGNIFICANCE
                else "no_association_after_fdr"
            )
        )
        rec["stable_sign"] = rec["subsample"]["same_sign"]
        caveats = []
        if rec["n"] < 120:
            caveats.append(f"small sample (n={rec['n']})")
        if abs(rec["pearson"]["r"]) - abs(rec["spearman"]["r"]) > 0.3:
            caveats.append(
                "Pearson far exceeds Spearman; a few extreme observations drive the correlation"
            )
        if not rec["stable_sign"]:
            caveats.append("sign differs between the two halves of the sample")
        rec["caveats"] = caveats


def blocked_record(key: str, name: str, reason: str) -> dict[str, Any]:
    return {"key": key, "name": name, "status": "blocked", "reason": reason}


def run_cross_asset(
    economic: pl.DataFrame,
    *,
    missing_codes: list[str],
    equity_price_assets: int,
) -> dict[str, Any]:
    """Run every pair whose inputs exist; report the rest as blocked with the reason."""
    results: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    for spec in PAIRS:
        gaps = [c for c in (spec.left, spec.right) if c in missing_codes]
        if gaps:
            blocked.append(
                blocked_record(spec.key, spec.name, f"series not ingested: {', '.join(gaps)}")
            )
            continue
        results.append(analyse_pair(spec, economic, condition_panel=economic))
    for key, name, requires, reason in BLOCKED_TEMPLATES:
        # Equity templates stay listed as blocked even when some prices are stored: the equity
        # leg is not loaded into this panel yet, so the pair is not computed.
        if "EQUITY_PRICES" in requires and equity_price_assets > 0:
            reason = (
                f"Equity prices are stored for {equity_price_assets} symbols, but the equity leg "
                "is not loaded into the cross-asset panel yet. Pending the wider universe (K9)."
            )
        blocked.append(blocked_record(key, name, reason))
    finalise_tests(results)
    computed = [r["record"] for r in results]
    return {
        "computed": computed,
        "blocked": blocked,
        "family_size": sum(len(r["tests"]) for r in results),
    }
