"""SEC EDGAR XBRL company facts (``data.sec.gov/api/xbrl/companyfacts``).

Requires a contact e-mail in the User-Agent (SEC fair-access policy). Each reported fact carries
the filing date it first appeared in. That date is the vintage. The value is treated as known two
days after filing, which covers EDGAR acceptance-time and review delays.

Targets are ten-digit or shorter CIKs. Only the curated ``us-gaap`` concepts below are ingested.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar

from mia.ingestion.base import FetchOptions, SourceAdapter, registry
from mia.ingestion.http import HttpFetcher, IngestionError
from mia.ingestion.types import (
    FetchedPayload,
    Observation,
    ParseContext,
    ParseResult,
    SeriesDef,
    StoredPayload,
)

FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
TAXONOMY = "us-gaap"
CONCEPTS: tuple[str, ...] = (
    "Revenues",
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "CostOfRevenue",
    "GrossProfit",
    "OperatingIncomeLoss",
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
    "IncomeTaxExpenseBenefit",
    "NetIncomeLoss",
    "EarningsPerShareDiluted",
    "WeightedAverageNumberOfDilutedSharesOutstanding",
    "CommonStockSharesOutstanding",
    "Assets",
    "Liabilities",
    "StockholdersEquity",
    "CashAndCashEquivalentsAtCarryingValue",
    "LongTermDebtCurrent",
    "LongTermDebtNoncurrent",
    "NetCashProvidedByUsedInOperatingActivities",
    "PaymentsToAcquirePropertyPlantAndEquipment",
)
# Apple, Microsoft, Alphabet
DEFAULT_CIKS: tuple[str, ...] = ("0000320193", "0000789019", "0001652044")
FILING_LAG_DAYS = 2


def parse_cik(raw: str) -> int:
    text = raw.strip()
    if not text.isdigit() or int(text) <= 0 or len(text) > 10:
        raise IngestionError(f"invalid CIK: {raw!r}")
    return int(text)


@registry.register
class SecCompanyFacts(SourceAdapter):
    code: ClassVar[str] = "SEC"
    name: ClassVar[str] = "SEC EDGAR XBRL company facts (us-gaap, curated concepts)"
    base_url: ClassVar[str] = "https://data.sec.gov"
    required_settings: ClassVar[tuple[str, ...]] = ("contact_email",)
    # SEC fair-access guidance: at most 10 requests per second; stay well below that.
    min_interval_seconds: ClassVar[dict[str, float]] = {"data.sec.gov": 0.2}
    license_notes: ClassVar[str] = (
        "U.S. Government publication. SEC fair-access policy requires a descriptive User-Agent "
        "with a contact address and a request rate of at most 10 per second."
    )
    license_status: ClassVar[str] = "public_domain"
    default_targets: ClassVar[tuple[str, ...]] = DEFAULT_CIKS

    async def fetch(self, http: HttpFetcher, options: FetchOptions) -> list[FetchedPayload]:
        payloads: list[FetchedPayload] = []
        for raw in self.targets_for(options):
            cik = parse_cik(raw)
            url = FACTS_URL.format(cik=cik)
            resp = await http.get(url)
            payloads.append(
                FetchedPayload(
                    url=resp.url,
                    content_type=resp.content_type,
                    body=resp.body,
                    meta={"cik": cik},
                )
            )
        return payloads

    def parse(self, payloads: list[StoredPayload], ctx: ParseContext) -> ParseResult:
        result = ParseResult()
        series: dict[str, SeriesDef] = {}
        observations: list[Observation] = []
        for payload in payloads:
            doc = _load(payload.body, payload.url)
            cik = int(doc.get("cik") or payload.meta.get("cik") or 0)
            if cik <= 0:
                raise IngestionError(f"companyfacts response has no CIK: {payload.url}")
            taxonomy = doc.get("facts", {}).get(TAXONOMY, {})
            for concept in CONCEPTS:
                concept_doc = taxonomy.get(concept)
                if concept_doc is None:
                    result.skip("concept not reported by company")
                    continue
                label = concept_doc.get("label", concept)
                for unit, facts in concept_doc.get("units", {}).items():
                    unit_slug = unit.replace("/", "-per-")
                    for fact in facts:
                        code, period_slug = _fact_code(cik, concept, unit_slug, fact)
                        if code not in series:
                            series[code] = SeriesDef(
                                code=code,
                                source_code=self.code,
                                source_series_id=f"CIK{cik:010d}:{TAXONOMY}:{concept}:{unit}",
                                name=f"{label} ({unit}), CIK {cik:010d}, {period_slug}",
                                unit=unit,
                                frequency=_frequency(period_slug),
                                availability_rule="vintage",
                            )
                        filed = _parse_date(fact.get("filed"))
                        end = _parse_date(fact.get("end"))
                        if filed is None or end is None:
                            result.skip("fact without filing or end date")
                            continue
                        raw_val = fact.get("val")
                        if raw_val is None:
                            result.skip("fact without value")
                            continue
                        try:
                            value = Decimal(str(raw_val))
                        except InvalidOperation:
                            result.skip("non-numeric fact value")
                            continue
                        observations.append(
                            Observation(
                                series_code=code,
                                obs_date=end,
                                value=value,
                                vintage=filed,
                                first_available=datetime.combine(
                                    filed + timedelta(days=FILING_LAG_DAYS), time(0), tzinfo=UTC
                                ),
                            )
                        )
        observations.sort(key=lambda o: (o.series_code, o.obs_date, o.vintage or date.min))
        result.series = sorted(series.values(), key=lambda s: s.code)
        result.observations = observations
        return result


def _fact_code(cik: int, concept: str, unit_slug: str, fact: dict[str, Any]) -> tuple[str, str]:
    period = _period_slug(fact)
    return f"SEC.CIK{cik:010d}.{TAXONOMY}.{concept}.{unit_slug}.{period}", period


def _period_slug(fact: dict[str, Any]) -> str:
    start = _parse_date(fact.get("start"))
    end = _parse_date(fact.get("end"))
    if start is None or end is None:
        return "I"  # instant
    days = (end - start).days
    if 80 <= days <= 100:
        return "Q"
    if 350 <= days <= 380:
        return "FY"
    return f"D{days}"  # cumulative or other duration


def _frequency(period_slug: str) -> str:
    if period_slug == "Q":
        return "Q"
    if period_slug == "FY":
        return "A"
    return "I"


def _parse_date(raw: Any) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(str(raw))
    except ValueError:
        return None


def _load(body: bytes, url: str) -> dict[str, Any]:
    try:
        doc = json.loads(body)
    except json.JSONDecodeError as exc:
        raise IngestionError(f"SEC response is not JSON: {url}") from exc
    if not isinstance(doc, dict):
        raise IngestionError(f"unexpected SEC response shape: {url}")
    return doc
