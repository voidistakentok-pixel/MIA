"""The evidence store (filled once per run by retrieval) and the per-agent view.

An agent never sees the store directly. Its view refuses kinds outside the agent's data access,
records every key it reads, and records every evidence request it makes. Claims may cite only
keys the agent read, which is checked again after the agent returns.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from mia.agents.schemas import EVIDENCE_KINDS, EvidenceItem, EvidenceRequest


@dataclass
class EvidenceStore:
    items: dict[str, EvidenceItem] = field(default_factory=dict)
    by_kind: dict[str, list[str]] = field(default_factory=dict)
    gaps: dict[str, list[str]] = field(default_factory=dict)
    loaded_kinds: set[str] = field(default_factory=set)

    def add(self, kind: str, items: list[EvidenceItem], gaps: list[str]) -> None:
        self.loaded_kinds.add(kind)
        self.gaps[kind] = list(gaps)
        keys = self.by_kind.setdefault(kind, [])
        for item in items:
            if item.key not in self.items:
                self.items[item.key] = item
                keys.append(item.key)


class EvidenceView:
    """What one agent may read during one execution."""

    def __init__(self, data_access: tuple[str, ...], store: EvidenceStore, max_items: int) -> None:
        self._allowed = set(data_access)
        self._store = store
        self._max_items = max_items
        self.read_keys: set[str] = set()
        self.requests: list[EvidenceRequest] = []
        self.log: list[str] = []

    def items(self, kind: str) -> list[EvidenceItem]:
        self._check(kind)
        if kind not in self._store.loaded_kinds:
            self.log.append(f"{kind} was not loaded for this round")
            return []
        keys = self._store.by_kind.get(kind, [])
        if len(keys) > self._max_items:
            self.log.append(f"{kind}: showing {self._max_items} of {len(keys)} items")
        out = [self._store.items[k] for k in keys[: self._max_items]]
        self.read_keys.update(item.key for item in out)
        return out

    def loaded(self, kind: str) -> bool:
        self._check(kind)
        return kind in self._store.loaded_kinds

    def gaps(self, kind: str) -> list[str]:
        self._check(kind)
        return list(self._store.gaps.get(kind, []))

    def request(self, kind: str, reason: str) -> None:
        """Ask the orchestrator for another kind in the next round. Only permitted kinds may be
        requested; the orchestrator decides whether the request is granted."""
        if kind not in EVIDENCE_KINDS:
            raise ValueError(f"unknown evidence kind {kind!r}")
        self._check(kind)
        self.requests.append(EvidenceRequest(kind=kind, reason=reason[:200]))

    def _check(self, kind: str) -> None:
        if kind not in self._allowed:
            raise PermissionError(f"agent is not permitted to read {kind!r}")
