"""Database and archive wrapper around the autonomous engine.

``run_autonomous`` loads the latest-vintage panel, evaluates every candidate, persists the run and
writes the full record to ``<data_dir>/research/autonomous/<run_id>.json``. ``monitor_validated``
re-scores Validated hypotheses on observations after their holdout and records each check.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime
from typing import Any

import polars as pl
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mia.config import Settings
from mia.db.models import (
    AutonomousRun,
    ResearchExperiment,
    ResearchHypothesis,
    ResearchMonitorCheck,
    ResearchResult,
    ResearchStatusEvent,
)
from mia.research.autonomous.engine import evaluate, monitor_outcomes, monitor_stats
from mia.research.autonomous.statuses import DEGRADED, VALIDATED
from mia.research.data import load_economic_panel
from mia.research.discovery import UNIVERSE
from mia.research.runner import _jsonable

Sessions = async_sessionmaker[AsyncSession]
MODE = "latest_vintage"
MODE_NOTE = "FRED and Treasury history is not point-in-time before ingestion; latest vintage used."
_TYPED_KEYS = frozenset(
    {
        "hypothesis_key",
        "left",
        "right",
        "lag",
        "rank",
        "rank_score",
        "novelty",
        "importance",
        "testability",
        "status",
        "status_reason",
        "events",
        "results",
        "experiment",
    }
)


def _day(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


async def run_autonomous(sessions: Sessions, settings: Settings) -> dict[str, Any]:
    run_id = uuid.uuid4()
    started = datetime.now(UTC)
    codes = sorted({code for code, _ in UNIVERSE})
    async with sessions() as s:
        s.add(
            AutonomousRun(
                id=run_id,
                status="running",
                data_mode=MODE,
                started_at=started,
                panel={"mode_note": MODE_NOTE},
            )
        )
        await s.commit()

    try:
        async with sessions() as s:
            panel = await load_economic_panel(s, codes, mode=MODE)
            prior = (
                await s.execute(
                    select(
                        ResearchHypothesis.hypothesis_key,
                        ResearchHypothesis.left_code,
                        ResearchHypothesis.right_code,
                    )
                )
            ).all()
        if panel.frame.is_empty():
            raise RuntimeError(
                "no economic observations are stored for the research universe; ingest first"
            )
        prior_keys = frozenset(r.hypothesis_key for r in prior)
        prior_pairs = frozenset(frozenset((r.left_code, r.right_code)) for r in prior)
        result = evaluate(panel.frame, prior_keys=prior_keys, prior_pairs=prior_pairs)
        finished = datetime.now(UTC)

        out_dir = settings.data_dir / "research" / "autonomous"
        out_dir.mkdir(parents=True, exist_ok=True)
        archive = out_dir / f"{run_id}.json"
        record = {
            "run_id": str(run_id),
            "started_at": started.isoformat(),
            "finished_at": finished.isoformat(),
            "data_mode": MODE,
            "data_mode_note": MODE_NOTE,
            "panel": panel.provenance,
            "codes_requested": codes,
            "panel_start": result["panel_start"],
            "panel_end": result["panel_end"],
            "split_date": result["split_date"],
            "holdout_end": result["holdout_end"],
            "scan": result["scan"],
            "candidates": result["candidates"],
            "tested": result["tested"],
            "selected_in_sample": result["selected_in_sample"],
            "validated": result["validated"],
            "status_counts": result["status_counts"],
            "short_pairs": result["short_pairs"],
            "hypotheses": result["hypotheses"],
        }
        archive.write_text(json.dumps(_jsonable(record), indent=2), encoding="utf-8")

        async with sessions() as s:
            run = await s.get(AutonomousRun, run_id)
            assert run is not None
            run.status = "completed"
            run.finished_at = finished
            run.panel_start = _day(result["panel_start"])
            run.panel_end = _day(result["panel_end"])
            run.split_date = _day(result["split_date"])
            run.holdout_end = _day(result["holdout_end"])
            run.candidate_count = result["candidates"]
            run.tested_count = result["tested"]
            run.validated_count = result["validated"]
            run.status_counts = _jsonable(result["status_counts"])
            run.panel = _jsonable(panel.provenance | {"mode_note": MODE_NOTE})
            run.archive_path = str(archive)
            for rec in result["hypotheses"]:
                await _persist_hypothesis(s, run_id, rec)
            await s.commit()
    except Exception as exc:
        async with sessions() as s:
            run = await s.get(AutonomousRun, run_id)
            if run is not None:
                run.status = "failed"
                run.error = str(exc)
                run.finished_at = datetime.now(UTC)
                await s.commit()
        raise

    return {
        "run_id": str(run_id),
        "status": "completed",
        "started_at": started.isoformat(),
        "finished_at": finished.isoformat(),
        "panel_start": result["panel_start"],
        "panel_end": result["panel_end"],
        "split_date": result["split_date"],
        "holdout_end": result["holdout_end"],
        "candidates": result["candidates"],
        "tested": result["tested"],
        "validated": result["validated"],
        "status_counts": result["status_counts"],
        "archive_path": str(archive),
    }


async def _persist_hypothesis(s: AsyncSession, run_id: uuid.UUID, rec: dict[str, Any]) -> None:
    # Flush each parent before adding its children: the models carry no ORM relationships, so the
    # unit of work would otherwise be free to insert experiments before their hypothesis rows.
    hyp = ResearchHypothesis(
        id=uuid.uuid4(),
        run_id=run_id,
        hypothesis_key=rec["hypothesis_key"],
        rank=rec["rank"],
        left_code=rec["left"],
        right_code=rec["right"],
        lag_days=rec["lag"],
        status=rec["status"],
        status_reason=rec["status_reason"],
        rank_score=float(rec["rank_score"]),
        novelty=float(rec["novelty"]),
        importance=float(rec["importance"]),
        testability=float(rec["testability"]),
        payload=_jsonable({k: v for k, v in rec.items() if k not in _TYPED_KEYS}),
    )
    s.add(hyp)
    await s.flush()
    for seq, event in enumerate(rec["events"], start=1):
        s.add(
            ResearchStatusEvent(
                hypothesis_id=hyp.id,
                seq=seq,
                status=event["status"],
                reason=event["reason"],
            )
        )
    if rec["experiment"] is None:
        return
    exp = ResearchExperiment(
        id=uuid.uuid4(),
        hypothesis_id=hyp.id,
        design=_jsonable(rec["experiment"]["design"]),
        data_hash=rec["experiment"]["data_hash"],
    )
    s.add(exp)
    await s.flush()
    for stage, row in rec["results"].items():
        s.add(
            ResearchResult(
                experiment_id=exp.id,
                stage=stage,
                n=int(row["n"]),
                r=row.get("r"),
                p_value=row.get("p_value"),
                q_value=row.get("q_value"),
                ci_low=row.get("ci_low"),
                ci_high=row.get("ci_high"),
                passed=row.get("passed"),
            )
        )


async def monitor_validated(sessions: Sessions) -> dict[str, Any]:
    """Re-score every Validated hypothesis on data after its holdout end.

    A check is recorded for each one. A sign flip or a non-significant result on enough new data
    moves the hypothesis to Degraded, with the reason appended to its status history.
    """
    checked_at = datetime.now(UTC)
    async with sessions() as s:
        rows = (
            await s.execute(
                select(ResearchHypothesis, ResearchExperiment.design)
                .join(ResearchExperiment, ResearchExperiment.hypothesis_id == ResearchHypothesis.id)
                .where(ResearchHypothesis.status == VALIDATED)
                .order_by(ResearchHypothesis.hypothesis_key)
            )
        ).all()
        targets = [
            {
                "id": h.id,
                "key": h.hypothesis_key,
                "left": h.left_code,
                "right": h.right_code,
                "lag": h.lag_days,
                "design": design,
            }
            for h, design in rows
        ]
        if not targets:
            return {
                "checked_at": checked_at.isoformat(),
                "through_date": None,
                "checked": 0,
                "decisions": {},
                "checks": [],
            }
        codes = sorted({t["left"] for t in targets} | {t["right"] for t in targets})
        panel = await load_economic_panel(s, codes, mode=MODE)

    frame: pl.DataFrame = panel.frame
    through = frame["obs_date"].max() if not frame.is_empty() else None
    items: list[dict[str, Any]] = []
    for t in targets:
        d = t["design"]
        if frame.is_empty() or t["left"] not in frame.columns or t["right"] not in frame.columns:
            stats = {"n": 0, "r": None, "p_value": None, "ci_low": None, "ci_high": None}
            stats["data_hash"] = ""
        else:
            stats = monitor_stats(
                frame,
                left=t["left"],
                right=t["right"],
                lag=t["lag"],
                after=date.fromisoformat(d["holdout_end"]),
            )
        items.append({"key": t["key"], "expected_sign": d["expected_sign"], "stats": stats})
    outcomes = monitor_outcomes(items)
    by_key = {t["key"]: t for t in targets}

    async with sessions() as s:
        for out in outcomes:
            t = by_key[out["key"]]
            after = date.fromisoformat(t["design"]["holdout_end"])
            s.add(
                ResearchMonitorCheck(
                    hypothesis_id=t["id"],
                    checked_at=checked_at,
                    after_date=after,
                    through_date=through,
                    decision=out["decision"],
                    reason=out["reason"],
                    n=int(out["n"]),
                    r=out["r"],
                    p_value=out["p_value"],
                    q_value=out["q_value"],
                    data_hash=out["data_hash"],
                )
            )
            if out["decision"] == "degraded":
                last = await s.execute(
                    select(func.max(ResearchStatusEvent.seq)).where(
                        ResearchStatusEvent.hypothesis_id == t["id"]
                    )
                )
                seq = (last.scalar_one() or 0) + 1
                s.add(
                    ResearchStatusEvent(
                        hypothesis_id=t["id"],
                        seq=seq,
                        status=DEGRADED,
                        reason=out["reason"],
                    )
                )
                hyp = await s.get(ResearchHypothesis, t["id"])
                assert hyp is not None
                hyp.status = DEGRADED
                hyp.status_reason = out["reason"]
        await s.commit()

    decisions: dict[str, int] = {}
    for out in outcomes:
        decisions[out["decision"]] = decisions.get(out["decision"], 0) + 1
    return {
        "checked_at": checked_at.isoformat(),
        "through_date": through.isoformat() if through is not None else None,
        "checked": len(outcomes),
        "decisions": decisions,
        "checks": [
            {
                "hypothesis_key": out["key"],
                "decision": out["decision"],
                "reason": out["reason"],
                "n": out["n"],
                "r": out["r"],
                "q_value": out["q_value"],
            }
            for out in outcomes
        ],
    }
