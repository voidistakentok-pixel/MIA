"""Phase 4 research run: every laboratory analysis on stored data, persisted with its provenance.

A run reads the latest-vintage economic panel, executes cross-asset association tests, pattern
discovery, stress regimes and macro rules, writes the regime and relationship rows, and writes the
full run record as JSON to ``<data_dir>/research/<run_id>.json``. An analysis whose inputs are
not ingested is recorded as blocked with its reason. Nothing is filled with placeholder data.
"""

from __future__ import annotations

import json
import math
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import polars as pl
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mia.config import Settings
from mia.db.models import AssetRelationship, MarketRegime
from mia.research.cross_asset import PAIRS, run_cross_asset
from mia.research.data import load_economic_panel, load_equity_closes
from mia.research.discovery import UNIVERSE, discover
from mia.research.per_asset import SOURCE, run_per_asset
from mia.research.regimes import fit_stress_regimes, macro_rule_regimes

STRESS_CODES: tuple[str, ...] = ("FRED.VIXCLS", "FRED.BAMLH0A0HYM2", "FRED.DTWEXBGS")
MACRO_CODES: tuple[str, ...] = ("BLS.CPI.NSA", "BLS.UNRATE")
MACRO_MODEL = "macro_rules_v1"


def research_codes() -> list[str]:
    """Every economic series any analysis in this run reads. Equity legs are listed separately."""
    codes: set[str] = set(STRESS_CODES) | set(MACRO_CODES) | {code for code, _ in UNIVERSE}
    for spec in PAIRS:
        codes.update(c for c in (spec.left, spec.right, spec.condition) if c)
    return sorted(c for c in codes if not c.startswith("EQUITY."))


def equity_codes() -> list[str]:
    """Split-adjusted close columns read from market_prices, one per equity symbol in the pairs."""
    codes = {c for spec in PAIRS for c in (spec.left, spec.right) if c.startswith("EQUITY.")}
    return sorted(codes)


def _equity_symbols() -> tuple[str, ...]:
    return tuple(code.split(".")[1] for code in equity_codes())


def _jsonable(obj: Any) -> Any:
    """Plain JSON types only: NaN and infinity become null, NumPy scalars become Python numbers."""
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if hasattr(obj, "item") and not isinstance(obj, (str, bytes)):
        obj = obj.item()
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, (bool, int, str)) or obj is None:
        return obj
    return str(obj)


def _finite(value: Any) -> float | None:
    value = _jsonable(value)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _missing(frame: pl.DataFrame, codes: list[str]) -> list[str]:
    """Codes with no non-null observation in the panel."""
    out = []
    for code in codes:
        if code not in frame.columns or frame[code].null_count() == frame.height:
            out.append(code)
    return out


def _single(frame: pl.DataFrame, code: str) -> pl.DataFrame:
    return frame.select(pl.col("obs_date").alias("date"), pl.col(code).alias("value")).drop_nulls()


def _pair_row(
    run_id: uuid.UUID, rec: dict[str, Any], pair_codes: dict[str, tuple[str, str]]
) -> AssetRelationship:
    left, right = pair_codes.get(rec["key"], (None, None))
    pearson = rec.get("pearson") or {}
    best_lag = rec.get("best_lag")
    # The column holds only lags where the left series leads (>= 0). A right-leads lag is kept
    # with its sign in payload["best_lag"].
    return AssetRelationship(
        run_id=run_id,
        relation_kind="pair",
        relation_key=rec["key"],
        left_code=left,
        right_code=right,
        lag_days=best_lag if best_lag is not None and best_lag >= 0 else None,
        status=rec["status"],
        verdict=rec.get("verdict"),
        obs_count=rec.get("n"),
        window_start=date.fromisoformat(rec["start"]) if rec.get("start") else None,
        window_end=date.fromisoformat(rec["end"]) if rec.get("end") else None,
        correlation=_finite(round(pearson["r"], 6))
        if _finite(pearson.get("r")) is not None
        else None,
        p_value=_finite(pearson.get("p_value")),
        q_value=_finite(rec.get("best_lag_q")),
        payload=_jsonable(rec),
    )


def _discovery_row(run_id: uuid.UUID, d: dict[str, Any]) -> AssetRelationship:
    key = f"{d['left']}~{d['right']}@{d['lag']}"
    ins = d["in_sample"]
    return AssetRelationship(
        run_id=run_id,
        relation_kind="discovery",
        relation_key=key,
        left_code=d["left"],
        right_code=d["right"],
        lag_days=d["lag"],
        status=d["status"],
        verdict=None,
        obs_count=ins.get("n"),
        correlation=_finite(round(ins["r"], 6)) if _finite(ins.get("r")) is not None else None,
        p_value=_finite(ins.get("p_value")),
        q_value=_finite(ins.get("q_value")),
        payload=_jsonable(d),
    )


async def run_research(
    sessions: async_sessionmaker[AsyncSession], settings: Settings
) -> dict[str, Any]:
    run_id = uuid.uuid4()
    started = datetime.now(UTC)
    codes = research_codes()
    eq_codes = equity_codes()
    async with sessions() as s:
        panel = await load_economic_panel(s, codes, mode="latest_vintage")
        equity = await load_equity_closes(s, _equity_symbols(), source=SOURCE, as_of=started)
        equity_assets = int(
            (
                await s.execute(text("SELECT count(DISTINCT asset_id) FROM market_prices"))
            ).scalar_one()
        )
    frame = panel.frame.join(equity.frame, on="obs_date", how="full", coalesce=True).sort(
        "obs_date"
    )
    missing = _missing(frame, codes + eq_codes)
    pair_codes = {p.key: (p.left, p.right) for p in PAIRS}

    cross = run_cross_asset(frame, missing_codes=missing)
    discovery = discover(frame)

    stress_missing = [c for c in STRESS_CODES if c in missing]
    if stress_missing:
        regimes: dict[str, Any] = {
            "status": "blocked",
            "reason": f"series not ingested: {', '.join(stress_missing)}",
        }
    else:
        regimes = fit_stress_regimes(frame)

    macro_missing = [c for c in MACRO_CODES if c in missing]
    if macro_missing:
        macro: dict[str, Any] = {
            "status": "blocked",
            "reason": f"series not ingested: {', '.join(macro_missing)}",
        }
    else:
        macro = macro_rule_regimes(_single(frame, "BLS.CPI.NSA"), _single(frame, "BLS.UNRATE"))

    regime_rows: list[MarketRegime] = []
    for r in regimes.get("rows", []):
        regime_rows.append(
            MarketRegime(
                run_id=run_id,
                model_code=regimes["model"],
                obs_date=date.fromisoformat(r["date"]),
                label=r["label"],
                probability=_finite(r["probability"]),
                features={"chosen_k": int(regimes["chosen_k"])},
            )
        )
    for r in macro.get("rows", []):
        regime_rows.append(
            MarketRegime(
                run_id=run_id,
                model_code=MACRO_MODEL,
                obs_date=date.fromisoformat(r["date"]),
                label=r["inflation_band"],
                probability=None,
                features=_jsonable(
                    {"labour": r["labour"], "cpi_yoy": r["cpi_yoy"], "sahm": r["sahm"]}
                ),
            )
        )

    relation_rows = [_pair_row(run_id, rec, pair_codes) for rec in cross["computed"]]
    relation_rows += [_pair_row(run_id, rec, pair_codes) for rec in cross["blocked"]]
    relation_rows += [_discovery_row(run_id, d) for d in discovery.get("discoveries", [])]

    async with sessions() as s:
        s.add_all(regime_rows)
        s.add_all(relation_rows)
        await s.commit()

    if equity_assets == 0:
        blocked = {"status": "blocked", "reason": "no equity or ETF prices stored"}
        per_asset: dict[str, Any] = {"technical": blocked, "event_study": blocked}
    else:
        per_asset = await run_per_asset(sessions)
    record: dict[str, Any] = {
        "run_id": str(run_id),
        "started_at": started.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
        "data_mode": "latest_vintage",
        "data_mode_note": (
            "FRED history is not point-in-time before ingestion; results use the latest vintage."
        ),
        "panel": panel.provenance,
        "equity_panel": equity.provenance,
        "codes_requested": codes + eq_codes,
        "codes_missing": missing,
        "equity_price_assets": equity_assets,
        "analyses": {
            "cross_asset": cross,
            "discovery": discovery,
            "regimes_stress": {"status": "computed", **regimes},
            "regimes_macro": {"status": "computed", **macro},
            "technical": per_asset["technical"],
            "event_study": per_asset["event_study"],
        },
        "rows_persisted": {
            "market_regimes": len(regime_rows),
            "asset_relationships": len(relation_rows),
        },
    }
    out_dir: Path = settings.data_dir / "research"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{run_id}.json"
    path.write_text(json.dumps(_jsonable(record), indent=2), encoding="utf-8")
    record["record_path"] = str(path)
    return record
