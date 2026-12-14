"""Provider adapter contract.

An adapter does two things and keeps them separate:

* ``fetch`` performs network I/O and returns raw payloads (bytes plus request metadata).
* ``parse`` is a pure function of the stored payloads and their metadata. Replaying a run calls
  only ``parse``, so the normalised output can be reproduced from disk with no network access.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from typing import ClassVar

from mia.config import Settings
from mia.ingestion.http import HttpFetcher
from mia.ingestion.types import FetchedPayload, ParseContext, ParseResult, StoredPayload


@dataclass(frozen=True)
class Availability:
    available: bool
    reason: str | None = None


@dataclass(frozen=True)
class FetchOptions:
    start: date
    end: date
    # Provider-specific identifiers, e.g. CIKs for SEC, symbols for Alpaca, market codes for CFTC.
    # Empty means the adapter's default set.
    targets: tuple[str, ...] = ()


class SourceAdapter(ABC):
    code: ClassVar[str]
    name: ClassVar[str]
    base_url: ClassVar[str]
    # Setting names (on Settings) that must be non-empty before the adapter may call the provider.
    required_settings: ClassVar[tuple[str, ...]] = ()
    # Minimum seconds between requests to the same host.
    min_interval_seconds: ClassVar[dict[str, float]] = {}
    # Licence and terms summary shown in the source registry and docs.
    license_notes: ClassVar[str] = ""
    # One of mia.db.models.LICENSE_STATUSES; "unknown" until verified.
    license_status: ClassVar[str] = "unknown"
    default_targets: ClassVar[tuple[str, ...]] = ()
    # True when the adapter cannot fetch anything without explicit targets (for example CSV paths
    # or a CIK list). The scheduler does not run such a source unattended.
    requires_targets: ClassVar[bool] = False

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def availability(self) -> Availability:
        missing = [name for name in self.required_settings if not getattr(self.settings, name)]
        if missing:
            env = ", ".join("MIA_" + name.upper() for name in missing)
            return Availability(False, f"missing credential(s): {env}")
        return Availability(True)

    def make_fetcher(self) -> HttpFetcher:
        return HttpFetcher(
            timeout_seconds=self.settings.http_timeout_seconds,
            user_agent=self.user_agent(),
            min_interval_seconds=self.min_interval_seconds,
        )

    def user_agent(self) -> str:
        contact = self.settings.contact_email or "contact not configured"
        return f"market-intelligence-ai research ({contact})"

    @abstractmethod
    async def fetch(self, http: HttpFetcher, options: FetchOptions) -> list[FetchedPayload]:
        """Download everything needed for ``options``. Raise ``IngestionError`` on failure."""

    @abstractmethod
    def parse(self, payloads: list[StoredPayload], ctx: ParseContext) -> ParseResult:
        """Normalise stored payloads into series definitions and bitemporal observations."""

    def targets_for(self, options: FetchOptions) -> tuple[str, ...]:
        return options.targets or self.default_targets


@dataclass
class AdapterRegistry:
    adapters: dict[str, type[SourceAdapter]] = field(default_factory=dict)

    def register(self, cls: type[SourceAdapter]) -> type[SourceAdapter]:
        if cls.code in self.adapters:
            raise ValueError(f"duplicate adapter code: {cls.code}")
        self.adapters[cls.code] = cls
        return cls

    def get(self, code: str) -> type[SourceAdapter]:
        try:
            return self.adapters[code]
        except KeyError as exc:
            raise KeyError(f"unknown source: {code}. Known: {sorted(self.adapters)}") from exc


registry = AdapterRegistry()
