"""Remembered research. Recall returns earlier answers as context only: a memory is never evidence
for a new claim, and every memory points at the report it came from."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from mia.db.models import ResearchMemory

WORD = re.compile(r"[a-z]{3,}")
STOP = frozenset({"what", "when", "does", "that", "this", "with", "from", "have", "about", "will"})
SCAN_LIMIT = 500
ANSWER_CHARS = 400


def tokens(text: str) -> set[str]:
    return {w for w in WORD.findall(text.lower()) if w not in STOP}


async def remember(
    session: AsyncSession,
    *,
    report_id: uuid.UUID,
    question: str,
    topics: list[str],
    answer: str,
    evidence_keys: list[str],
    known_at: datetime,
) -> None:
    session.add(
        ResearchMemory(
            report_id=report_id,
            question=question[:2000],
            topics=list(topics),
            answer=answer[:4000],
            evidence_keys=sorted(set(evidence_keys)),
            known_at=known_at,
        )
    )


async def recall(session: AsyncSession, question: str, limit: int = 5) -> list[dict[str, Any]]:
    """Earlier answers whose question shares words with this one, best match first."""
    wanted = tokens(question)
    if not wanted:
        return []
    rows = (
        (
            await session.execute(
                select(ResearchMemory).order_by(ResearchMemory.created_at.desc()).limit(SCAN_LIMIT)
            )
        )
        .scalars()
        .all()
    )
    scored: list[tuple[int, ResearchMemory]] = []
    for row in rows:
        overlap = len(wanted & (tokens(row.question) | set(row.topics)))
        if overlap:
            scored.append((overlap, row))
    scored.sort(key=lambda pair: (-pair[0], pair[1].created_at))
    return [
        {
            "report_id": str(row.report_id),
            "question": row.question,
            "answer": row.answer[:ANSWER_CHARS],
            "known_at": row.known_at.isoformat(),
            "shared_terms": overlap,
            "note": "context from an earlier run; not evidence for this answer",
        }
        for overlap, row in scored[:limit]
    ]
