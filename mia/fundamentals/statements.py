"""Point-in-time company statements built from stored SEC facts.

Pure functions. Inputs are ``Fact`` rows for one company, each a single filed value for one
period, with ``first_available`` set to when the filing became public. Nothing here reads the
database or the clock, so the same facts and ``as_of`` always produce the same output.

Rules that keep the output honest:

- A value is known at ``as_of`` only if its filing was public by then. Among filings known at
  ``as_of`` for the same period, the newest is used. Restated values appear only after their
  own filing.
- Q4 is never reported by a company as a quarter. It is derived as fiscal year minus Q1-Q3.
  Q2 and Q3 are derived from year-to-date (six- and nine-month) cumulative values where no
  quarterly value is reported. Derivation applies only to additive flows. Ratios, per-share
  figures and point-in-time balances are never derived.
- Each metric takes its value from the first concept in ``METRICS`` that reports the period.
  The row records the concept and whether the value was reported or derived.
- Ratios on a quarterly row use trailing twelve months (TTM) flows and the balance at the row's
  end date. Ratios on an annual row use that fiscal year.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal

Kind = Literal["flow", "instant", "reported_flow"]


@dataclass(frozen=True)
class Metric:
    name: str
    unit: str
    kind: Kind
    concepts: tuple[str, ...]


METRICS: tuple[Metric, ...] = (
    Metric(
        "revenue",
        "USD",
        "flow",
        ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax"),
    ),
    Metric("cost_of_revenue", "USD", "flow", ("CostOfRevenue",)),
    Metric("gross_profit", "USD", "flow", ("GrossProfit",)),
    Metric("operating_income", "USD", "flow", ("OperatingIncomeLoss",)),
    Metric(
        "pretax_income",
        "USD",
        "flow",
        (
            "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
        ),
    ),
    Metric("income_tax", "USD", "flow", ("IncomeTaxExpenseBenefit",)),
    Metric("net_income", "USD", "flow", ("NetIncomeLoss",)),
    Metric("operating_cash_flow", "USD", "flow", ("NetCashProvidedByUsedInOperatingActivities",)),
    Metric("capex", "USD", "flow", ("PaymentsToAcquirePropertyPlantAndEquipment",)),
    Metric("diluted_eps", "USD-per-shares", "reported_flow", ("EarningsPerShareDiluted",)),
    Metric(
        "diluted_shares",
        "shares",
        "reported_flow",
        ("WeightedAverageNumberOfDilutedSharesOutstanding",),
    ),
    Metric("assets", "USD", "instant", ("Assets",)),
    Metric("liabilities", "USD", "instant", ("Liabilities",)),
    Metric("equity", "USD", "instant", ("StockholdersEquity",)),
    Metric("cash", "USD", "instant", ("CashAndCashEquivalentsAtCarryingValue",)),
    Metric("debt_current", "USD", "instant", ("LongTermDebtCurrent",)),
    Metric("debt_noncurrent", "USD", "instant", ("LongTermDebtNoncurrent",)),
    Metric("shares_outstanding", "shares", "instant", ("CommonStockSharesOutstanding",)),
)

FLOW_METRICS: tuple[str, ...] = tuple(m.name for m in METRICS if m.kind == "flow")
# Q4 and TTM sums are defined only for these. Per-share and balance items are never summed.
DERIVABLE_FLOWS = FLOW_METRICS

QUARTER_DAYS = (80, 100)  # a 10-Q covers roughly three months
YTD6_DAYS = (150, 210)  # cumulative six months, reported in the second-quarter 10-Q
YTD9_DAYS = (240, 300)  # cumulative nine months, reported in the third-quarter 10-Q
TTM_SPAN_DAYS = (255, 300)  # four consecutive quarters end-to-end
YOY_DAYS = (345, 385)
MAX_TAX_RATE = 0.5


@dataclass(frozen=True)
class Fact:
    cik: int
    concept: str
    unit: str
    period: str  # "Q", "FY", "I", or "D<days>" (not used for statements)
    end: date
    value: float
    first_available: datetime


@dataclass(frozen=True)
class Point:
    metric: str
    concept: str
    priority: int
    ptype: str  # "Q", "FY" or "I"
    end: date
    value: float
    basis: str  # "reported", "derived_q4" (FY minus Q1-Q3) or "derived_ytd" (YTD differences)
    first_available: datetime


def known_facts(facts: Iterable[Fact], as_of: datetime) -> list[Fact]:
    """Newest version of each (concept, unit, period, end) that was public at ``as_of``."""
    latest: dict[tuple[str, str, str, date], Fact] = {}
    for fact in facts:
        if fact.first_available > as_of:
            continue
        key = (fact.concept, fact.unit, fact.period, fact.end)
        current = latest.get(key)
        if current is None or fact.first_available > current.first_available:
            latest[key] = fact
    return list(latest.values())


def original_facts(facts: Iterable[Fact], as_of: datetime) -> list[Fact]:
    """First version of each key public at ``as_of``: the figures as originally reported.

    Derived quarters use these so that Q2-Q4 sum to the FY figure as first filed, rather
    than mixing a later restatement of the FY with the original quarters.
    """
    first: dict[tuple[str, str, str, date], Fact] = {}
    for fact in facts:
        if fact.first_available > as_of:
            continue
        key = (fact.concept, fact.unit, fact.period, fact.end)
        current = first.get(key)
        if current is None or fact.first_available < current.first_available:
            first[key] = fact
    return list(first.values())


def _prior_quarters(fy_end: date, quarter_ends: set[date]) -> list[date] | None:
    """The three quarter ends before ``fy_end`` in a consecutive chain, or None if broken."""
    chain: list[date] = []
    cursor = fy_end
    for _ in range(3):
        candidates = [
            q for q in quarter_ends if QUARTER_DAYS[0] <= (cursor - q).days <= QUARTER_DAYS[1]
        ]
        if not candidates:
            return None
        cursor = max(candidates)
        chain.append(cursor)
    return chain


def _ytd_quarters(
    metric: str,
    concept: str,
    priority: int,
    quarters: dict[date, Fact],
    rows: dict[tuple[str, date], Fact],
) -> list[Point]:
    """Q2 = six-month YTD minus Q1; Q3 = nine-month YTD minus six-month YTD. Flows only."""
    out: list[Point] = []
    for (period, end), fact in rows.items():
        if not period.startswith("D"):
            continue
        days = int(period[1:])
        if YTD6_DAYS[0] <= days <= YTD6_DAYS[1]:
            prior_end = _quarter_before(end, quarters)
            if prior_end is None or end in quarters:
                continue
            base = quarters[prior_end].value
        elif YTD9_DAYS[0] <= days <= YTD9_DAYS[1]:
            prior = _find_ytd(rows, end, YTD6_DAYS)
            if prior is None or end in quarters:
                continue
            base = prior.value
        else:
            continue
        out.append(
            Point(
                metric=metric,
                concept=concept,
                priority=priority,
                ptype="Q",
                end=end,
                value=fact.value - base,
                basis="derived_ytd",
                first_available=fact.first_available,
            )
        )
    return out


def _quarter_before(end: date, quarters: dict[date, Fact]) -> date | None:
    """The quarter that ends about three months before ``end``, if one is known."""
    for q in quarters:
        if QUARTER_DAYS[0] <= (end - q).days <= QUARTER_DAYS[1]:
            return q
    return None


def _find_ytd(rows: dict[tuple[str, date], Fact], end: date, span: tuple[int, int]) -> Fact | None:
    for (period, prior_end), fact in rows.items():
        if not period.startswith("D"):
            continue
        in_span = span[0] <= int(period[1:]) <= span[1]
        if in_span and QUARTER_DAYS[0] <= (end - prior_end).days <= QUARTER_DAYS[1]:
            return fact
    return None


def derive_q4(
    metric: str,
    concept: str,
    priority: int,
    quarters: dict[date, Fact],
    years: dict[date, Fact],
) -> list[Point]:
    """Q4 = fiscal year minus the three prior quarters, for additive flows only."""
    out: list[Point] = []
    for fy_end, year in years.items():
        if fy_end in quarters:
            continue  # a reported quarter ends here, so no derivation is needed
        chain = _prior_quarters(fy_end, set(quarters))
        if chain is None:
            continue
        parts = [quarters[e] for e in chain]
        out.append(
            Point(
                metric=metric,
                concept=concept,
                priority=priority,
                ptype="Q",
                end=fy_end,
                value=year.value - sum(p.value for p in parts),
                basis="derived_q4",
                first_available=max([year.first_available] + [p.first_available for p in parts]),
            )
        )
    return out


def _as_fact(point: Point) -> Fact:
    """A derived quarter re-entered as a fact so later derivations can use it."""
    return Fact(
        cik=0,
        concept=point.concept,
        unit="",
        period="Q",
        end=point.end,
        value=point.value,
        first_available=point.first_available,
    )


def _concept_index() -> dict[tuple[str, str], tuple[Metric, int]]:
    index: dict[tuple[str, str], tuple[Metric, int]] = {}
    for metric in METRICS:
        for priority, concept in enumerate(metric.concepts):
            index.setdefault((concept, metric.unit), (metric, priority))
    return index


def points_for(facts: Iterable[Fact], originals: Iterable[Fact] | None = None) -> list[Point]:
    """Every reported and derived point for the metrics above, before selection.

    Reported points use ``facts`` (newest version). Derived points use ``originals``
    (as first filed) when given, so they stay within one vintage.
    """
    index = _concept_index()
    groups: dict[tuple[str, str], dict[tuple[str, date], Fact]] = defaultdict(dict)
    for fact in facts:
        if (fact.concept, fact.unit) in index:
            groups[(fact.concept, fact.unit)][(fact.period, fact.end)] = fact
    first_groups: dict[tuple[str, str], dict[tuple[str, date], Fact]] = defaultdict(dict)
    for fact in originals if originals is not None else facts:
        if (fact.concept, fact.unit) in index:
            first_groups[(fact.concept, fact.unit)][(fact.period, fact.end)] = fact

    out: list[Point] = []
    for (concept, unit), rows in groups.items():
        metric, priority = index[(concept, unit)]
        if metric.kind == "instant":
            for (period, end), fact in rows.items():
                if period == "I":
                    out.append(
                        Point(
                            metric.name,
                            concept,
                            priority,
                            "I",
                            end,
                            fact.value,
                            "reported",
                            fact.first_available,
                        )
                    )
            continue
        for (period, end), fact in rows.items():
            if period in ("Q", "FY"):
                out.append(
                    Point(
                        metric.name,
                        concept,
                        priority,
                        period,
                        end,
                        fact.value,
                        "reported",
                        fact.first_available,
                    )
                )
        if metric.kind == "flow":
            first = first_groups.get((concept, unit), rows)
            quarters = {end: f for (p, end), f in first.items() if p == "Q"}
            years = {end: f for (p, end), f in first.items() if p == "FY"}
            ytd = _ytd_quarters(metric.name, concept, priority, quarters, first)
            out.extend(ytd)
            quarters.update({p.end: _as_fact(p) for p in ytd})
            out.extend(derive_q4(metric.name, concept, priority, quarters, years))
    return out


def select_points(points: Iterable[Point]) -> dict[tuple[str, str, date], Point]:
    """One point per (metric, period type, end): first concept, then reported over derived."""
    best: dict[tuple[str, str, date], tuple[tuple[int, int], Point]] = {}
    for point in points:
        key = (point.metric, point.ptype, point.end)
        rank = (point.priority, 0 if point.basis == "reported" else 1)
        current = best.get(key)
        if current is None or rank < current[0]:
            best[key] = (rank, point)
    return {key: value[1] for key, value in best.items()}


def _ratio(num: float | None, den: float | None) -> float | None:
    if num is None or den is None or den == 0:
        return None
    return num / den


def _positive(value: float | None) -> float | None:
    return value if value is not None and value > 0 else None


def with_computed(values: dict[str, float | None]) -> dict[str, float | None]:
    """Add derived line items: gross profit, free cash flow, total debt, net debt."""
    out = dict(values)
    if out.get("gross_profit") is None:
        rev, cor = out.get("revenue"), out.get("cost_of_revenue")
        if rev is not None and cor is not None:
            out["gross_profit"] = rev - cor
    ocf, capex = out.get("operating_cash_flow"), out.get("capex")
    out["free_cash_flow"] = ocf - abs(capex) if ocf is not None and capex is not None else None
    cur, lt = out.get("debt_current"), out.get("debt_noncurrent")
    out["total_debt"] = cur + lt if cur is not None and lt is not None else None
    debt, cash = out.get("total_debt"), out.get("cash")
    out["net_debt"] = debt - cash if debt is not None and cash is not None else None
    return out


def ratios(flows: dict[str, float | None], balance: dict[str, float | None]) -> dict[str, Any]:
    """Margins, returns, leverage and cash conversion: flows for one period, balances at its end."""
    rev = flows.get("revenue")
    tax_rate = _ratio(flows.get("income_tax"), flows.get("pretax_income"))
    if tax_rate is not None and not (0 <= tax_rate <= MAX_TAX_RATE):
        tax_rate = None
    op = flows.get("operating_income")
    nopat = op * (1 - tax_rate) if op is not None and tax_rate is not None else None
    equity = _positive(balance.get("equity"))
    debt = balance.get("total_debt")
    cash = balance.get("cash")
    invested = (
        debt + equity - cash
        if debt is not None and equity is not None and cash is not None
        else None
    )
    liab, assets = balance.get("liabilities"), balance.get("assets")
    return {
        "gross_margin": _ratio(flows.get("gross_profit"), rev),
        "operating_margin": _ratio(op, rev),
        "net_margin": _ratio(flows.get("net_income"), rev),
        "fcf_margin": _ratio(flows.get("free_cash_flow"), rev),
        "effective_tax_rate": tax_rate,
        "nopat": nopat,
        "roe": _ratio(flows.get("net_income"), equity),
        "roic": _ratio(nopat, _positive(invested)),
        "debt_to_equity": _ratio(debt, equity),
        "net_debt": balance.get("net_debt"),
        "liabilities_to_assets": _ratio(liab, assets),
        "invested_capital": invested,
    }


def _ttm(quarters: list[dict[str, Any]], index: int) -> dict[str, float | None] | None:
    """Sum of the four quarters ending at ``index``, or None if they are not consecutive."""
    if index < 3:
        return None
    window = quarters[index - 3 : index + 1]
    span = (window[-1]["_end"] - window[0]["_end"]).days
    if not TTM_SPAN_DAYS[0] <= span <= TTM_SPAN_DAYS[1]:
        return None
    flows: dict[str, float | None] = {}
    for metric in DERIVABLE_FLOWS:
        values = [w["values"].get(metric) for w in window]
        flows[metric] = sum(values) if all(v is not None for v in values) else None  # type: ignore[arg-type]
    return with_computed(flows)


def _growth(current: float | None, prior: float | None) -> float | None:
    if current is None or prior is None or prior == 0:
        return None
    return current / prior - 1


def build_statements(facts: Iterable[Fact], as_of: datetime) -> dict[str, list[dict[str, Any]]]:
    """Quarterly and annual statement rows for one company, newest first."""
    facts = list(facts)
    chosen = select_points(points_for(known_facts(facts, as_of), original_facts(facts, as_of)))

    balances: dict[date, dict[str, Any]] = defaultdict(dict)
    rows: dict[tuple[str, date], dict[str, Any]] = {}

    for (metric, ptype, end), point in chosen.items():
        if ptype == "I":
            balances[end][metric] = point.value
            continue
        row = rows.setdefault(
            (ptype, end),
            {"period": ptype, "end": end, "values": {}, "basis": {}, "concepts": {}, "_known": []},
        )
        row["values"][metric] = point.value
        row["basis"][metric] = point.basis
        row["concepts"][metric] = point.concept
        row["_known"].append(point.first_available)

    for (_ptype, end), row in rows.items():
        for metric, value in balances.get(end, {}).items():
            row["values"][metric] = value
            row["basis"][metric] = "reported"
        row["values"] = with_computed(row["values"])
        row["_end"] = end
        row["known_at"] = max(row["_known"]).isoformat()
        del row["_known"]

    quarterly = sorted((r for r in rows.values() if r["period"] == "Q"), key=lambda r: r["_end"])
    annual = sorted((r for r in rows.values() if r["period"] == "FY"), key=lambda r: r["_end"])

    for series in (quarterly, annual):
        for i, row in enumerate(series):
            prior = _find_prior(series, i)
            row["growth"] = _growth_row(row, prior)
            if series is quarterly:
                ttm = _ttm(quarterly, i)
                row["ttm"] = ttm
                row["ratios"] = ratios(ttm, row["values"]) if ttm is not None else None
                row["ratios_basis"] = "ttm"
            else:
                row["ttm"] = None
                row["ratios"] = ratios(row["values"], row["values"])
                row["ratios_basis"] = "fiscal_year"

    def finish(series: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for row in reversed(series):
            row = dict(row)
            row["end"] = row.pop("_end").isoformat()
            out.append(row)
        return out

    return {"quarterly": finish(quarterly), "annual": finish(annual)}


def _find_prior(series: list[dict[str, Any]], index: int) -> dict[str, Any] | None:
    """The row one year earlier, in the same series, with a matching end date."""
    end = series[index]["_end"]
    for other in series[:index]:
        if YOY_DAYS[0] <= (end - other["_end"]).days <= YOY_DAYS[1]:
            return other
    return None


GROWTH_METRICS = (
    "revenue",
    "operating_income",
    "net_income",
    "diluted_eps",
    "diluted_shares",
    "shares_outstanding",
)


def _growth_row(row: dict[str, Any], prior: dict[str, Any] | None) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    for metric in GROWTH_METRICS:
        out[f"{metric}_yoy"] = _growth(
            row["values"].get(metric), prior["values"].get(metric) if prior else None
        )
    return out
