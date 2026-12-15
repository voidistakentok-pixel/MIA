"""Technical indicators, drawdowns, and volatility diagnostics computed from adjusted bars.

Inputs are the output of ``mia.market.adjust.adjust_bars`` (columns ``date`` and adjusted
``close``; ``high``, ``low`` and ``volume`` optional). Indicators that need a column absent from
the input are omitted and listed in ``unavailable`` rather than filled with guesses.
Wilder smoothing (RSI, ATR, ADX) uses ``ewm_mean(alpha=1/n, adjust=False)``.
"""

from __future__ import annotations

import numpy as np
import polars as pl

from mia.research.stats import ljung_box


def _wilder(expr: pl.Expr, n: int) -> pl.Expr:
    return expr.ewm_mean(alpha=1 / n, adjust=False, min_samples=n)


def indicators(bars: pl.DataFrame) -> tuple[pl.DataFrame, list[str]]:
    """Return one row per date with indicator columns, plus the names that could not be built."""
    df = bars.sort("date")
    c = pl.col("close")
    unavailable: list[str] = []
    exprs: list[pl.Expr] = [
        c.rolling_mean(20).alias("sma_20"),
        c.rolling_mean(50).alias("sma_50"),
        c.rolling_mean(200).alias("sma_200"),
        c.ewm_mean(span=12, adjust=False).alias("ema_12"),
        c.ewm_mean(span=26, adjust=False).alias("ema_26"),
        (c - c.shift(10)).alias("momentum_10"),
        (c / c.shift(21) - 1).alias("roc_21"),
    ]
    gain = (c - c.shift(1)).clip(lower_bound=0)
    loss = (c.shift(1) - c).clip(lower_bound=0)
    avg_gain = _wilder(gain, 14)
    avg_loss = _wilder(loss, 14)
    exprs.append(
        pl.when(avg_loss == 0)
        .then(100.0)
        .otherwise(100 - 100 / (1 + avg_gain / avg_loss))
        .alias("rsi_14")
    )
    macd_line = c.ewm_mean(span=12, adjust=False) - c.ewm_mean(span=26, adjust=False)
    exprs += [
        macd_line.alias("macd"),
        macd_line.ewm_mean(span=9, adjust=False).alias("macd_signal"),
    ]
    sd20 = c.rolling_std(20, ddof=1)
    mid = c.rolling_mean(20)
    exprs += [
        (mid + 2 * sd20).alias("bb_upper_20"),
        (mid - 2 * sd20).alias("bb_lower_20"),
        ((c - (mid - 2 * sd20)) / (4 * sd20)).alias("bb_percent_b_20"),
        (c.log().diff(1)).alias("log_return"),
        (c.log().diff(1).rolling_std(21, ddof=1) * np.sqrt(252)).alias("realized_vol_21"),
    ]
    if "volume" in df.columns:
        exprs.append(
            (pl.col("volume") / pl.col("volume").rolling_mean(20)).alias("volume_ratio_20")
        )
    else:
        unavailable.append("volume_ratio_20")
    if {"high", "low"}.issubset(df.columns):
        h, lo = pl.col("high"), pl.col("low")
        prev_c = c.shift(1)
        tr = pl.max_horizontal(h - lo, (h - prev_c).abs(), (lo - prev_c).abs())
        up = h - h.shift(1)
        down = lo.shift(1) - lo
        plus_dm = pl.when((up > down) & (up > 0)).then(up).otherwise(0.0)
        minus_dm = pl.when((down > up) & (down > 0)).then(down).otherwise(0.0)
        atr = _wilder(tr, 14)
        plus_di = 100 * _wilder(plus_dm, 14) / atr
        minus_di = 100 * _wilder(minus_dm, 14) / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di)
        exprs += [
            atr.alias("atr_14"),
            plus_di.alias("plus_di_14"),
            minus_di.alias("minus_di_14"),
            _wilder(dx, 14).alias("adx_14"),
        ]
    else:
        unavailable += ["atr_14", "adx_14"]
    out = df.select(pl.col("date"), *exprs)
    return out, unavailable


def max_drawdown(close: pl.Series) -> dict[str, float | str | None]:
    """Maximum peak-to-trough decline with the peak and trough dates."""
    values = close.to_numpy().astype(float)
    if values.size == 0:
        return {"max_drawdown": None, "peak_index": None, "trough_index": None}
    running_peak = np.maximum.accumulate(values)
    dd = values / running_peak - 1
    trough = int(np.argmin(dd))
    peak = int(np.argmax(values[: trough + 1])) if trough else 0
    return {
        "max_drawdown": float(dd[trough]),
        "peak_index": float(peak),
        "trough_index": float(trough),
    }


def drawdown_table(bars: pl.DataFrame) -> dict[str, object]:
    """Max drawdown with dates, and current drawdown from the running peak."""
    df = bars.sort("date")
    stats = max_drawdown(df["close"])
    values = df["close"].to_numpy().astype(float)
    current = float(values[-1] / values.max() - 1) if values.size else None
    dates = df["date"].to_list()

    def at(idx: object) -> str | None:
        return dates[int(idx)].isoformat() if idx is not None else None

    return {
        "max_drawdown": stats["max_drawdown"],
        "peak_date": at(stats["peak_index"]),
        "trough_date": at(stats["trough_index"]),
        "current_drawdown": current,
        "observations": len(values),
    }


def volatility_clustering(bars: pl.DataFrame, lags: int = 10) -> dict[str, float | int | None]:
    """Ljung-Box on returns and squared returns; squared-return autocorrelation shows clustering."""
    returns = bars.sort("date")["close"].log().diff().drop_nulls().to_numpy()
    q_r, p_r, n = ljung_box(returns, lags)
    q_s, p_s, _ = ljung_box(returns**2, lags)
    return {
        "lags": lags,
        "n": n,
        "ljung_box_returns_q": q_r,
        "ljung_box_returns_p": p_r,
        "ljung_box_squared_q": q_s,
        "ljung_box_squared_p": p_s,
    }


def pivot_levels(
    bars: pl.DataFrame, *, window: int = 5, tolerance: float = 0.01, min_touches: int = 2
) -> list[dict[str, float | int]]:
    """Support and resistance levels from local extremes, clustered within ``tolerance``.

    A pivot is a close that is the highest (or lowest) within ``window`` bars on each side.
    Levels are the mean of clustered pivots; only clusters with ``min_touches`` are returned.

    Hindsight: each pivot is confirmed only by the ``window`` bars after it, so these levels use
    future data. They describe the historical series and must not be used as decision inputs.
    """
    closes = bars.sort("date")["close"].to_numpy().astype(float)
    pivots: list[tuple[float, str]] = []
    for i in range(window, len(closes) - window):
        seg = closes[i - window : i + window + 1]
        if closes[i] == seg.max():
            pivots.append((float(closes[i]), "resistance"))
        if closes[i] == seg.min():
            pivots.append((float(closes[i]), "support"))
    levels: list[dict[str, float | int]] = []
    for kind in ("support", "resistance"):
        prices = sorted(p for p, k in pivots if k == kind)
        cluster: list[float] = []
        for price in prices + [np.inf]:
            if cluster and price > cluster[-1] * (1 + tolerance):
                if len(cluster) >= min_touches:
                    levels.append(
                        {
                            "kind": kind,
                            "level": float(np.mean(cluster)),
                            "touches": len(cluster),
                        }
                    )
                cluster = []
            if price != np.inf:
                cluster.append(price)
    return sorted(levels, key=lambda d: (str(d["kind"]), -int(d["touches"])))
