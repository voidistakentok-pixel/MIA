"""Forecasting laboratory run: walk-forward candidates, promotion gates, persistence (Phase 7).

Each target is fitted walk-forward against its benchmark. The inverse-error ensemble combines the
non-benchmark candidates. Development p-values of every candidate on every target form one family
for Benjamini-Hochberg control. A candidate is ``passed`` only if it clears every gate below;
failed candidates are kept with their reasons. Results are research output, not trading advice.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import numpy as np
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mia.config import Settings
from mia.db.models import Forecast, ForecastEvaluation, ForecastModel
from mia.forecasting.evaluation import SPLITS, evaluate
from mia.forecasting.features import (
    DIRECTION_CUTOFF,
    TARGETS,
    Dataset,
    TargetSpec,
    build_dataset,
    load_series,
    provenance,
    required_codes,
)
from mia.forecasting.models import BENCHMARK, DESCRIPTIONS, ENSEMBLE, build_models, ensemble
from mia.forecasting.walkforward import config_for, run_walk_forward
from mia.research.multiple_testing import benjamini_hochberg
from mia.research.runner import _finite, _jsonable

GATES: dict[str, Any] = {
    "development_min_n": 60,
    "holdout_min_n": 30,
    "q_alpha": 0.05,
    "coverage_range": [0.80, 0.97],
    "splits": "development: origins before 2022-01-01; holdout: origins on or after it",
}
INSERT_CHUNK = 5000


@dataclass
class _Fit:
    spec: TargetSpec
    ds: Dataset
    preds: dict[str, np.ndarray]
    lower: dict[str, np.ndarray] = field(default_factory=dict)
    upper: dict[str, np.ndarray] = field(default_factory=dict)

    @property
    def benchmark(self) -> str:
        return BENCHMARK[self.spec.kind]


def _blocked(spec: TargetSpec, reason: str) -> dict[str, Any]:
    return {
        "target": spec.code,
        "description": spec.description,
        "kind": spec.kind,
        "horizon": spec.horizon,
        "status": "blocked",
        "reason": reason,
    }


def _fit_target(spec: TargetSpec, series: dict[str, Any]) -> _Fit:
    ds = build_dataset(spec, series)
    models = build_models(spec.kind)
    preds = run_walk_forward(ds, models, config_for(ds.anchor_frequency))
    fit = _Fit(spec=spec, ds=ds, preds=preds)
    members = {c: p for c, p in preds.items() if c != fit.benchmark}
    point, lo, hi = ensemble(ds, members, spec.horizon, intervals=spec.kind != "direction")
    fit.preds[ENSEMBLE] = point
    if spec.kind != "direction":
        fit.lower[ENSEMBLE] = lo
        fit.upper[ENSEMBLE] = hi
    return fit


def _gate(
    code: str, benchmark: str, ev: dict[str, Any], has_intervals: bool
) -> tuple[str, list[str]]:
    if code == benchmark:
        return "benchmark", []
    dev, hold = ev["development"], ev["holdout"]
    if dev["n"] == 0 and hold["n"] == 0:
        return "not_evaluated", ["no out-of-sample predictions"]
    reasons: list[str] = []
    if dev["n"] < GATES["development_min_n"]:
        reasons.append(f"development n={dev['n']} below {GATES['development_min_n']}")
    if dev["skill"] is None or dev["skill"] <= 0:
        reasons.append("development skill not positive")
    q = dev.get("q_value")
    if q is None or q >= GATES["q_alpha"]:
        reasons.append(f"development q-value not below {GATES['q_alpha']}")
    if hold["n"] < GATES["holdout_min_n"]:
        reasons.append(f"holdout n={hold['n']} below {GATES['holdout_min_n']}")
    if hold["skill"] is None or hold["skill"] <= 0:
        reasons.append("holdout skill not positive")
    if has_intervals:
        lo_c, hi_c = GATES["coverage_range"]
        cov = hold.get("coverage")
        if cov is None or not lo_c <= cov <= hi_c:
            reasons.append(f"holdout interval coverage {cov} outside [{lo_c}, {hi_c}]")
    return ("failed" if reasons else "passed"), reasons


def _assess(fits: list[_Fit]) -> list[dict[str, Any]]:
    """Evaluate every candidate, BH-correct development p-values across the whole family, gate."""
    results: list[dict[str, Any]] = []
    for fit in fits:
        evals = {
            code: evaluate(
                fit.ds, pred, fit.preds[fit.benchmark], fit.lower.get(code), fit.upper.get(code)
            )
            for code, pred in fit.preds.items()
        }
        results.append({"fit": fit, "evals": evals})

    family = [
        (i, code)
        for i, r in enumerate(results)
        for code in r["evals"]
        if code != results[i]["fit"].benchmark
    ]
    pvals = []
    for i, code in family:
        dev = results[i]["evals"][code]["development"]
        pvals.append(np.nan if dev["dm_p"] is None else dev["dm_p"])
    qvals = benjamini_hochberg(pvals) if pvals else np.array([])
    for (i, code), q in zip(family, qvals, strict=True):
        results[i]["evals"][code]["development"]["q_value"] = _finite(q)

    for r in results:
        fit: _Fit = r["fit"]
        r["gates"] = {}
        for code, ev in r["evals"].items():
            status, reasons = _gate(code, fit.benchmark, ev, code in fit.lower)
            r["gates"][code] = {"status": status, "reasons": reasons}
    return results


def _persist_rows(run_id: uuid.UUID, results: list[dict[str, Any]]) -> dict[str, list[Any]]:
    models, evals, forecasts = [], [], []
    for r in results:
        fit: _Fit = r["fit"]
        spec = fit.spec
        for code, pred in fit.preds.items():
            gate = r["gates"][code]
            models.append(
                ForecastModel(
                    run_id=run_id,
                    target_code=spec.code,
                    model_code=code,
                    kind=fit.spec.kind,
                    is_benchmark=code == fit.benchmark,
                    status=gate["status"],
                    description=DESCRIPTIONS[code],
                    payload={
                        "reasons": gate["reasons"],
                        "has_intervals": code in fit.lower,
                    },
                )
            )
            for split in SPLITS:
                s = r["evals"][code].get(split)
                if s is None:
                    continue
                evals.append(
                    ForecastEvaluation(
                        run_id=run_id,
                        target_code=spec.code,
                        model_code=code,
                        split=split,
                        n=int(s["n"]),
                        mse=s["mse"],
                        mae=s["mae"],
                        benchmark_mse=s["benchmark_mse"],
                        skill=s["skill"],
                        dm_stat=s["dm_stat"],
                        dm_p=s["dm_p"],
                        q_value=s.get("q_value"),
                        hit_rate=s["hit_rate"],
                        coverage=s["coverage"],
                        interval_width=s["interval_width"],
                        payload={"regimes": r["evals"][code].get("regimes", {})}
                        if split == "full"
                        else {},
                    )
                )
            rows = np.flatnonzero(np.isfinite(pred) & fit.ds.eligible)
            lo = fit.lower.get(code)
            hi = fit.upper.get(code)
            for i in rows:
                origin = fit.ds.origins[i]
                forecasts.append(
                    {
                        "run_id": run_id,
                        "target_code": spec.code,
                        "model_code": code,
                        "split": "development" if origin < DIRECTION_CUTOFF else "holdout",
                        "origin_date": origin,
                        "obs_date": fit.ds.obs_dates[i],
                        "prediction": float(pred[i]),
                        "lower": _finite(lo[i]) if lo is not None else None,
                        "upper": _finite(hi[i]) if hi is not None else None,
                        "realised": float(fit.ds.y[i]),
                    }
                )
    return {"models": models, "evaluations": evals, "forecasts": forecasts}


async def run_forecasting(
    sessions: async_sessionmaker[AsyncSession], settings: Settings
) -> dict[str, Any]:
    run_id = uuid.uuid4()
    started = datetime.now(UTC)
    codes = required_codes()
    async with sessions() as s:
        series = await load_series(s, codes)
    prov = provenance(series, codes)

    blocked: list[dict[str, Any]] = []
    fits: list[_Fit] = []
    for spec in TARGETS:
        needed = (spec.anchor, *spec.covariates)
        missing = [c for c in needed if series[c].height == 0]
        if missing:
            blocked.append(_blocked(spec, f"series not ingested: {', '.join(missing)}"))
            continue
        try:
            fits.append(_fit_target(spec, series))
        except ValueError as exc:
            blocked.append(_blocked(spec, str(exc)))

    results = _assess(fits)
    rows = _persist_rows(run_id, results)
    async with sessions() as s:
        s.add_all(rows["models"])
        s.add_all(rows["evaluations"])
        for start in range(0, len(rows["forecasts"]), INSERT_CHUNK):
            await s.execute(insert(Forecast), rows["forecasts"][start : start + INSERT_CHUNK])
        await s.commit()

    targets_out: list[dict[str, Any]] = []
    for r in results:
        fit: _Fit = r["fit"]
        targets_out.append(
            {
                "target": fit.spec.code,
                "description": fit.spec.description,
                "kind": fit.spec.kind,
                "horizon": fit.spec.horizon,
                "status": "computed",
                "anchor": fit.spec.anchor,
                "covariates": list(fit.spec.covariates),
                "benchmark": fit.benchmark,
                "observations": len(fit.ds.y),
                "eligible_rows": int(fit.ds.eligible.sum()),
                "models": {
                    code: {
                        "description": DESCRIPTIONS[code],
                        "is_benchmark": code == fit.benchmark,
                        "status": r["gates"][code]["status"],
                        "reasons": r["gates"][code]["reasons"],
                        "has_intervals": code in fit.lower,
                        "scores": r["evals"][code],
                    }
                    for code in fit.preds
                },
            }
        )
    passed = [
        {"target": t["target"], "model": code}
        for t in targets_out
        for code, m in t["models"].items()
        if m["status"] == "passed"
    ]

    record: dict[str, Any] = {
        "run_id": str(run_id),
        "started_at": started.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
        "data_mode": "latest_vintage",
        "data_mode_note": (
            "FRED and BLS history is not point-in-time before ingestion; forecasts use the latest "
            "vintage. Each observation is used only once its lag has elapsed (availability rule)."
        ),
        "availability_rule": "obs dated d with lag L is usable at origin o iff d + L <= o",
        "gates": GATES,
        "multiple_testing": {
            "method": "Benjamini-Hochberg on development HLN Diebold-Mariano p-values",
            "family_size": int(
                sum(1 for r in results for c in r["evals"] if c != r["fit"].benchmark)
            ),
        },
        "provenance": prov,
        "targets": targets_out + blocked,
        "passed": passed,
        "rows_persisted": {
            "forecast_models": len(rows["models"]),
            "forecast_evaluations": len(rows["evaluations"]),
            "forecasts": len(rows["forecasts"]),
        },
    }
    out_dir = settings.data_dir / "research"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"forecast_{run_id}.json"
    path.write_text(json.dumps(_jsonable(record), indent=2), encoding="utf-8")
    record["record_path"] = str(path)
    return record
