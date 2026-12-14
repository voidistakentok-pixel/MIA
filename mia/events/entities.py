"""Entity resolution: map a mention (CIK, identifier, ticker or name) to a known asset.

A mention resolves only when exactly one asset matches at the strongest tier that matches at all.
Tiers, strongest first: identifier (CIK, ISIN, CUSIP, FIGI and similar), ticker symbol, then
normalised name. Several matches return ``ambiguous`` with every candidate, and no asset is
chosen. Nothing is guessed from fuzzy similarity.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

Status = Literal["resolved", "ambiguous", "unresolved"]

_LEGAL_TOKENS = frozenset(
    {
        "THE", "INC", "INCORPORATED", "CORP", "CORPORATION", "CO", "COMPANY", "LTD", "LIMITED",
        "PLC", "HOLDINGS", "HOLDING", "GROUP", "LLC", "LP", "NV", "SA", "AG",
    }
)  # fmt: skip


def normalise_name(value: str) -> str:
    """Upper-case, punctuation removed, legal-form words dropped."""
    words = re.sub(r"[^A-Z0-9 ]+", " ", value.upper()).split()
    kept = [w for w in words if w not in _LEGAL_TOKENS]
    return " ".join(kept)


@dataclass(frozen=True)
class Candidate:
    asset_id: uuid.UUID
    symbol: str
    name: str
    match: str


@dataclass(frozen=True)
class Resolution:
    query: str
    status: Status
    asset_id: uuid.UUID | None
    match: str | None
    candidates: list[Candidate] = field(default_factory=list)


@dataclass
class EntityIndex:
    """In-memory index built once from the assets and their identifiers."""

    by_identifier: dict[str, list[Candidate]]
    by_symbol: dict[str, list[Candidate]]
    by_name: dict[str, list[Candidate]]

    @classmethod
    def build(
        cls,
        assets: Iterable[tuple[uuid.UUID, str, str]],
        identifiers: Iterable[tuple[uuid.UUID, str, str]],
    ) -> EntityIndex:
        """``assets``: (id, symbol, name). ``identifiers``: (asset_id, id_type, id_value)."""
        by_asset: dict[uuid.UUID, tuple[str, str]] = {}
        index = cls({}, {}, {})
        for asset_id, symbol, name in assets:
            by_asset[asset_id] = (symbol, name)
            index._add(index.by_symbol, symbol.upper(), asset_id, symbol, name, "ticker")
            index._add(index.by_name, normalise_name(name), asset_id, symbol, name, "name")
        for asset_id, _id_type, id_value in identifiers:
            if asset_id not in by_asset:
                continue
            symbol, name = by_asset[asset_id]
            index._add(index.by_identifier, id_value.upper(), asset_id, symbol, name, "identifier")
        return index

    @staticmethod
    def _add(
        table: dict[str, list[Candidate]],
        key: str,
        asset_id: uuid.UUID,
        symbol: str,
        name: str,
        match: str,
    ) -> None:
        if not key:
            return
        bucket = table.setdefault(key, [])
        if not any(c.asset_id == asset_id for c in bucket):
            bucket.append(Candidate(asset_id, symbol, name, match))

    def resolve(self, query: str) -> Resolution:
        q = query.strip()
        if not q:
            return Resolution(query, "unresolved", None, None)
        tiers = (
            ("identifier", self.by_identifier.get(q.upper(), [])),
            ("ticker", self.by_symbol.get(q.upper(), [])),
            ("name", self.by_name.get(normalise_name(q), [])),
        )
        for tier, found in tiers:
            if not found:
                continue
            if len(found) == 1:
                return Resolution(query, "resolved", found[0].asset_id, tier, found)
            return Resolution(query, "ambiguous", None, tier, found)
        return Resolution(query, "unresolved", None, None)
