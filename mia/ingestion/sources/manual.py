"""User-supplied CSV files for daily prices, corporate actions and index membership.

No free, licence-clear, machine-readable feed covers these datasets for every listing, so these
adapters read files the user already holds. ``--targets`` names the CSV files to load. The raw
bytes are stored like any other payload, so a run can be replayed without the original file.

Rows are known from the time they were ingested (``ingested_at``), not from any date in the
file. That is conservative: a backtest never sees an action or a membership change earlier than
the system did. A bad row fails the whole run, with its line number, rather than being skipped.
"""

from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import ClassVar

from mia.db.models import CORPORATE_ACTION_TYPES
from mia.ingestion.base import FetchOptions, SourceAdapter, registry
from mia.ingestion.http import HttpFetcher, IngestionError
from mia.ingestion.types import (
    ActionRecord,
    FetchedPayload,
    MembershipRecord,
    ParseContext,
    ParseResult,
    PriceBar,
    StoredPayload,
)

PRICES_HEADER = ("symbol", "price_date", "open", "high", "low", "close")
ACTIONS_HEADER = ("symbol", "action_type", "ex_date")
MEMBERSHIP_HEADER = ("index_symbol", "member_symbol", "member_from")


class _ManualCsv(SourceAdapter):
    """Reads local CSV files named in ``targets``. Needs no credentials."""

    base_url: ClassVar[str] = "file://"
    requires_targets: ClassVar[bool] = True
    license_status: ClassVar[str] = "unknown"
    license_notes: ClassVar[str] = (
        "User-supplied file. Its licence is the user's responsibility and is not verified here."
    )
    header: ClassVar[tuple[str, ...]] = ()

    async def fetch(self, http: HttpFetcher, options: FetchOptions) -> list[FetchedPayload]:
        paths = self.targets_for(options)
        if not paths:
            raise IngestionError(f"{self.code} needs one or more CSV files: pass --targets FILE")
        payloads: list[FetchedPayload] = []
        for target in paths:
            path = Path(target).expanduser().resolve()
            if not path.is_file():
                raise IngestionError(f"not a file: {target}")
            payloads.append(
                FetchedPayload(
                    url=path.as_uri(),
                    content_type="text/csv",
                    body=path.read_bytes(),
                    meta={"filename": path.name},
                )
            )
        return payloads

    def _rows(self, payload: StoredPayload):
        """Yield (line_number, row) with stripped, non-empty header names checked."""
        reader = csv.DictReader(io.StringIO(payload.body.decode("utf-8-sig")))
        fields = [name.strip().lower() for name in (reader.fieldnames or [])]
        missing = [name for name in self.header if name not in fields]
        if missing:
            raise IngestionError(f"{payload.url}: missing column(s) {', '.join(missing)}")
        reader.fieldnames = fields
        for row in reader:
            text = {k: (v or "").strip() for k, v in row.items() if k is not None}
            yield reader.line_num, text


def _date(text: str, field: str, where: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise IngestionError(f"{where}: {field} must be YYYY-MM-DD, got {text!r}") from exc


def _optional_date(text: str, field: str, where: str) -> date | None:
    return _date(text, field, where) if text else None


def _decimal(text: str, field: str, where: str) -> Decimal | None:
    if not text:
        return None
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise IngestionError(f"{where}: {field} is not a number: {text!r}") from exc
    if not value.is_finite():
        raise IngestionError(f"{where}: {field} must be finite, got {text!r}")
    return value


@registry.register
class ManualCorporateActions(_ManualCsv):
    code: ClassVar[str] = "MANUAL_ACTIONS"
    name: ClassVar[str] = "User-supplied corporate actions (CSV)"
    header: ClassVar[tuple[str, ...]] = ACTIONS_HEADER

    def parse(self, payloads: list[StoredPayload], ctx: ParseContext) -> ParseResult:
        result = ParseResult()
        for payload in payloads:
            for line, row in self._rows(payload):
                where = f"{payload.url} line {line}"
                action_type = row.get("action_type", "").lower()
                if action_type not in CORPORATE_ACTION_TYPES:
                    raise IngestionError(
                        f"{where}: action_type must be one of {', '.join(CORPORATE_ACTION_TYPES)}"
                    )
                symbol = row.get("symbol", "").upper()
                if not symbol:
                    raise IngestionError(f"{where}: symbol is empty")
                ratio = _decimal(row.get("ratio", ""), "ratio", where)
                cash = _decimal(row.get("cash_amount", ""), "cash_amount", where)
                if action_type == "split":
                    if ratio is None or ratio <= 0 or cash is not None:
                        raise IngestionError(f"{where}: a split needs ratio > 0 and no cash_amount")
                elif action_type == "cash_dividend":
                    if cash is None or cash < 0 or ratio is not None:
                        raise IngestionError(
                            f"{where}: a cash_dividend needs cash_amount >= 0 and no ratio"
                        )
                elif ratio is not None or cash is not None:
                    raise IngestionError(f"{where}: {action_type} takes no ratio or cash_amount")
                result.actions.append(
                    ActionRecord(
                        symbol=symbol,
                        action_type=action_type,
                        ex_date=_date(row.get("ex_date", ""), "ex_date", where),
                        first_available=ctx.ingested_at,
                        record_date=_optional_date(
                            row.get("record_date", ""), "record_date", where
                        ),
                        pay_date=_optional_date(row.get("pay_date", ""), "pay_date", where),
                        ratio=ratio,
                        cash_amount=cash,
                        currency=row.get("currency", "").upper() or None,
                    )
                )
        return result


@registry.register
class ManualIndexMembership(_ManualCsv):
    code: ClassVar[str] = "MANUAL_MEMBERSHIP"
    name: ClassVar[str] = "User-supplied index membership (CSV)"
    header: ClassVar[tuple[str, ...]] = MEMBERSHIP_HEADER

    def parse(self, payloads: list[StoredPayload], ctx: ParseContext) -> ParseResult:
        result = ParseResult()
        for payload in payloads:
            for line, row in self._rows(payload):
                where = f"{payload.url} line {line}"
                index_symbol = row.get("index_symbol", "").upper()
                member_symbol = row.get("member_symbol", "").upper()
                if not index_symbol or not member_symbol:
                    raise IngestionError(f"{where}: index_symbol and member_symbol are required")
                if index_symbol == member_symbol:
                    raise IngestionError(f"{where}: an index cannot be its own member")
                member_from = _date(row.get("member_from", ""), "member_from", where)
                member_to = _optional_date(row.get("member_to", ""), "member_to", where)
                if member_to is not None and member_to < member_from:
                    raise IngestionError(f"{where}: member_to is before member_from")
                result.memberships.append(
                    MembershipRecord(
                        index_symbol=index_symbol,
                        member_symbol=member_symbol,
                        member_from=member_from,
                        member_to=member_to,
                        first_available=ctx.ingested_at,
                    )
                )
        return result


@registry.register
class ManualDailyPrices(_ManualCsv):
    """Unadjusted daily bars. Columns: symbol, price_date, open, high, low, close, volume."""

    code: ClassVar[str] = "MANUAL_PRICES"
    name: ClassVar[str] = "User-supplied daily prices (CSV)"
    header: ClassVar[tuple[str, ...]] = PRICES_HEADER

    def parse(self, payloads: list[StoredPayload], ctx: ParseContext) -> ParseResult:
        result = ParseResult()
        for payload in payloads:
            for line, row in self._rows(payload):
                where = f"{payload.url} line {line}"
                symbol = row.get("symbol", "").upper()
                if not symbol:
                    raise IngestionError(f"{where}: symbol is empty")
                price_date = _date(row.get("price_date", ""), "price_date", where)
                prices = {
                    name: _decimal(row.get(name, ""), name, where)
                    for name in ("open", "high", "low", "close")
                }
                if any(value is None for value in prices.values()):
                    raise IngestionError(f"{where}: open, high, low and close are required")
                if any(value <= 0 for value in prices.values()):  # type: ignore[operator]
                    raise IngestionError(f"{where}: prices must be greater than zero")
                o, h, lo, c = (prices[k] for k in ("open", "high", "low", "close"))
                if not (lo <= min(o, c) and h >= max(o, c) and lo <= h):  # type: ignore[operator]
                    raise IngestionError(f"{where}: OHLC values are inconsistent")
                volume = _decimal(row.get("volume", ""), "volume", where)
                if volume is not None and volume < 0:
                    raise IngestionError(f"{where}: volume must not be negative")
                result.prices.append(
                    PriceBar(
                        symbol=symbol,
                        price_date=price_date,
                        open=o,  # type: ignore[arg-type]
                        high=h,  # type: ignore[arg-type]
                        low=lo,  # type: ignore[arg-type]
                        close=c,  # type: ignore[arg-type]
                        volume=volume,
                        first_available=ctx.ingested_at,
                    )
                )
        return result
