"""SEC EDGAR current-report events (``data.sec.gov/submissions``): Form 8-K and 8-K/A.

Each filing is an instant event at its EDGAR acceptance time, and it is known from that time.
The event type comes from the 8-K item codes, most specific first (an earnings release is item
2.02 even when the filing also carries item 9.01 exhibits).

For each company the adapter also writes one ``estimated`` event: the next earnings release,
taken as the last item 2.02 filing plus 91 days. It is a rule-based estimate, not a company
statement, and it is replaced by a new version whenever the last earnings filing changes.

Targets are CIKs. The submissions index lists recent filings inline and older filings in overflow
files named in ``filings.files``; both are fetched and stored.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

from mia.ingestion.base import FetchOptions, SourceAdapter, registry
from mia.ingestion.http import HttpFetcher, IngestionError
from mia.ingestion.sources.sec import parse_cik
from mia.ingestion.types import (
    EventRecord,
    FetchedPayload,
    ParseContext,
    ParseResult,
    StoredPayload,
)

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
OVERFLOW_URL = "https://data.sec.gov/submissions/{name}"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"
EARNINGS_ITEM = "2.02"
NEXT_EARNINGS_DAYS = 91
FORMS = ("8-K", "8-K/A")

# Item code -> (event type, label). Checked in this order; the first item present decides.
ITEM_TYPES: tuple[tuple[str, str, str], ...] = (
    ("2.02", "earnings_release", "Results of operations and financial condition"),
    ("4.02", "non_reliance_restatement", "Non-reliance on previously issued financial statements"),
    ("4.01", "auditor_change", "Changes in registrant's certifying accountant"),
    ("5.02", "officer_director_change", "Departure or election of directors or officers"),
    ("1.01", "material_agreement", "Entry into a material definitive agreement"),
    ("1.02", "agreement_termination", "Termination of a material definitive agreement"),
    ("1.03", "bankruptcy", "Bankruptcy or receivership"),
    ("2.01", "acquisition_disposition", "Completion of acquisition or disposition of assets"),
    ("3.01", "listing_notice", "Notice of delisting or failure to satisfy listing rule"),
    ("5.01", "change_in_control", "Changes in control of registrant"),
    ("5.07", "shareholder_vote", "Submission of matters to a vote of security holders"),
)
OTHER_TYPE = "other_8k"


@registry.register
class SecCurrentReports(SourceAdapter):
    code: ClassVar[str] = "SEC_8K"
    name: ClassVar[str] = "SEC EDGAR current reports (Form 8-K, 8-K/A) and next-earnings estimate"
    base_url: ClassVar[str] = "https://data.sec.gov"
    required_settings: ClassVar[tuple[str, ...]] = ("contact_email",)
    requires_targets: ClassVar[bool] = True
    min_interval_seconds: ClassVar[dict[str, float]] = {"data.sec.gov": 0.2}
    license_notes: ClassVar[str] = (
        "U.S. Government publication. SEC fair-access policy requires a descriptive User-Agent "
        "with a contact address and a request rate of at most 10 per second."
    )
    license_status: ClassVar[str] = "public_domain"

    async def fetch(self, http: HttpFetcher, options: FetchOptions) -> list[FetchedPayload]:
        payloads: list[FetchedPayload] = []
        for raw in self.targets_for(options):
            cik = parse_cik(raw)
            resp = await http.get(SUBMISSIONS_URL.format(cik=cik))
            payloads.append(
                FetchedPayload(
                    url=resp.url,
                    content_type=resp.content_type,
                    body=resp.body,
                    meta={"cik": cik, "kind": "index"},
                )
            )
            index = _load(resp.body, resp.url)
            for entry in (index.get("filings") or {}).get("files") or []:
                name = entry.get("name")
                if not isinstance(name, str) or not name:
                    raise IngestionError("submissions index lists an overflow file without a name")
                over = await http.get(OVERFLOW_URL.format(name=name))
                payloads.append(
                    FetchedPayload(
                        url=over.url,
                        content_type=over.content_type,
                        body=over.body,
                        meta={"cik": cik, "kind": "overflow"},
                    )
                )
        return payloads

    def parse(self, payloads: list[StoredPayload], ctx: ParseContext) -> ParseResult:
        result = ParseResult()
        seen: set[str] = set()
        last_earnings: dict[int, datetime] = {}
        for payload in payloads:
            doc = _load(payload.body, payload.url)
            cik = int(doc.get("cik") or payload.meta.get("cik") or 0)
            if cik <= 0:
                raise IngestionError(f"submissions response has no CIK: {payload.url}")
            columns = _columns(doc, payload.url)
            for row in _rows(columns):
                if row.get("form") not in FORMS:
                    continue
                event = _filing_event(row, cik, result)
                if event is None or event.external_id in seen:
                    continue
                seen.add(event.external_id)
                result.events.append(event)
                if "2.02" in _items(row) and (
                    cik not in last_earnings or event.occurred_at > last_earnings[cik]
                ):
                    last_earnings[cik] = event.occurred_at
        for cik, last in sorted(last_earnings.items()):
            estimate = _next_earnings(cik, last, ctx)
            if estimate is None:
                result.skip("next earnings estimate already in the past")
            else:
                result.events.append(estimate)
        result.events.sort(key=lambda e: (e.occurred_at, e.external_id))
        return result


def _load(body: bytes, url: str) -> dict[str, Any]:
    try:
        doc = json.loads(body)
    except json.JSONDecodeError as exc:
        raise IngestionError(f"SEC response is not JSON: {url}") from exc
    if not isinstance(doc, dict):
        raise IngestionError(f"unexpected SEC response shape: {url}")
    return doc


def _columns(doc: dict[str, Any], url: str) -> dict[str, list[Any]]:
    """Columnar filing table: ``filings.recent`` in the index, top level in overflow files."""
    filings = doc.get("filings")
    source = filings.get("recent") if isinstance(filings, dict) and "recent" in filings else doc
    if not isinstance(source, dict) or not isinstance(source.get("accessionNumber"), list):
        raise IngestionError(f"submissions response has no filing table: {url}")
    lengths = {len(v) for v in source.values() if isinstance(v, list)}
    if len(lengths) > 1:
        raise IngestionError(f"submissions filing columns have different lengths: {url}")
    return {k: v for k, v in source.items() if isinstance(v, list)}


def _rows(columns: dict[str, list[Any]]) -> list[dict[str, Any]]:
    count = len(columns["accessionNumber"])
    return [{key: values[i] for key, values in columns.items()} for i in range(count)]


def _items(row: dict[str, Any]) -> set[str]:
    raw = row.get("items") or ""
    return {part.strip() for part in str(raw).split(",") if part.strip()}


def _event_type(items: set[str]) -> tuple[str, str]:
    for code, event_type, label in ITEM_TYPES:
        if code in items:
            return event_type, label
    return OTHER_TYPE, "Other current report"


def _filing_event(row: dict[str, Any], cik: int, result: ParseResult) -> EventRecord | None:
    accession = row.get("accessionNumber")
    acceptance = row.get("acceptanceDateTime")
    if not accession or not acceptance:
        result.skip("8-K without accession or acceptance time")
        return None
    occurred = _parse_acceptance(str(acceptance))
    if occurred is None:
        result.skip("8-K with unreadable acceptance time")
        return None
    items = _items(row)
    event_type, label = _event_type(items)
    form = str(row["form"])
    document = row.get("primaryDocument")
    url = None
    if document:
        url = ARCHIVE_URL.format(
            cik=cik, accession=str(accession).replace("-", ""), document=document
        )
    return EventRecord(
        external_id=f"8-K:{accession}",
        event_type=event_type,
        status="confirmed",
        time_precision="instant",
        occurred_at=occurred,
        title=f"{form} filed: {label}",
        # Known from EDGAR acceptance. The bitemporal writer raises this to the ingestion time.
        first_available=occurred,
        url=url,
        category=", ".join(sorted(items)) or None,
        cik=f"{cik:010d}",
        attributes={
            "form": form,
            "items": sorted(items),
            "report_date": row.get("reportDate") or None,
        },
    )


def _parse_acceptance(raw: str) -> datetime | None:
    # EDGAR format: 2024-02-01T16:05:23.000Z
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        return None
    if value.tzinfo is None:
        return None
    return value.astimezone(UTC)


def _next_earnings(cik: int, last: datetime, ctx: ParseContext) -> EventRecord | None:
    expected = (last + timedelta(days=NEXT_EARNINGS_DAYS)).date()
    if expected <= ctx.ingested_at.date():
        return None
    return EventRecord(
        external_id=f"next-earnings:{cik:010d}",
        event_type="earnings_expected",
        status="estimated",
        time_precision="day",
        occurred_at=datetime.combine(expected, datetime.min.time(), tzinfo=UTC),
        title=f"Next earnings release (estimated, CIK {cik:010d})",
        first_available=ctx.ingested_at,
        url=None,
        category="earnings",
        cik=f"{cik:010d}",
        attributes={
            "basis": "last item 2.02 filing plus 91 days",
            "last_earnings_filed": last.date().isoformat(),
        },
    )
