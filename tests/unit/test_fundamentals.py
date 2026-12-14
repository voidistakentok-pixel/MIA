"""Phase 5 fundamentals: point-in-time statements, valuation and research (pure functions).

Facts are synthetic, test-only fixtures. They check the arithmetic and the point-in-time rules
only. They are never stored and never shown as company data.
"""

from datetime import UTC, date, datetime

import pytest

from mia.fundamentals.research import company_research
from mia.fundamentals.statements import METRICS, Fact, build_statements, points_for
from mia.fundamentals.valuation import valuation

CIK = 320193


def ts(day: str) -> datetime:
    return datetime.fromisoformat(f"{day}T00:00:00+00:00").astimezone(UTC)


def fact(concept, unit, period, end, value, filed, cik=CIK) -> Fact:
    return Fact(
        cik=cik,
        concept=concept,
        unit=unit,
        period=period,
        end=date.fromisoformat(end),
        value=float(value),
        first_available=ts(filed),
    )


def base_facts() -> list[Fact]:
    """2024 quarters and fiscal year, a Q1 2025 quarter, and balances at FY end."""
    return [
        fact("Revenues", "USD", "Q", "2024-03-31", 100, "2024-05-01"),
        fact("Revenues", "USD", "Q", "2024-06-30", 110, "2024-08-01"),
        fact("Revenues", "USD", "Q", "2024-09-30", 120, "2024-11-01"),
        fact("Revenues", "USD", "FY", "2024-12-31", 500, "2025-02-01"),
        fact("Revenues", "USD", "Q", "2025-03-31", 130, "2025-05-01"),
        fact("NetIncomeLoss", "USD", "Q", "2024-03-31", 20, "2024-05-01"),
        fact("NetIncomeLoss", "USD", "Q", "2024-06-30", 20, "2024-08-01"),
        fact("NetIncomeLoss", "USD", "Q", "2024-09-30", 20, "2024-11-01"),
        fact("NetIncomeLoss", "USD", "FY", "2024-12-31", 80, "2025-02-01"),
        fact("Assets", "USD", "I", "2024-12-31", 1000, "2025-02-01"),
        fact("StockholdersEquity", "USD", "I", "2024-12-31", 500, "2025-02-01"),
        fact("CashAndCashEquivalentsAtCarryingValue", "USD", "I", "2024-12-31", 100, "2025-02-01"),
        fact("LongTermDebtCurrent", "USD", "I", "2024-12-31", 20, "2025-02-01"),
        fact("LongTermDebtNoncurrent", "USD", "I", "2024-12-31", 30, "2025-02-01"),
        fact("CommonStockSharesOutstanding", "shares", "I", "2024-12-31", 10, "2025-02-01"),
    ]


def by_end(rows):
    return {r["end"]: r for r in rows}


AS_OF = ts("2025-06-01")


def test_q4_is_derived_as_fiscal_year_minus_first_three_quarters():
    rows = by_end(build_statements(base_facts(), AS_OF)["quarterly"])
    q4 = rows["2024-12-31"]
    assert q4["values"]["revenue"] == pytest.approx(170)
    assert q4["basis"]["revenue"] == "derived_q4"
    assert q4["values"]["net_income"] == pytest.approx(20)
    assert q4["basis"]["assets"] == "reported"


def test_facts_filed_after_as_of_are_not_used():
    out = build_statements(base_facts(), ts("2025-01-15"))
    assert out["annual"] == []  # the FY filing appeared on 2025-02-01
    ends = [r["end"] for r in out["quarterly"]]
    assert ends == ["2024-09-30", "2024-06-30", "2024-03-31"]


def test_restated_quarter_appears_only_after_its_own_filing():
    facts = base_facts() + [
        fact("Revenues", "USD", "Q", "2024-06-30", 115, "2024-12-01"),
    ]
    before = by_end(build_statements(facts, ts("2024-11-15"))["quarterly"])
    after = by_end(build_statements(facts, ts("2024-12-15"))["quarterly"])
    assert before["2024-06-30"]["values"]["revenue"] == pytest.approx(110)
    assert after["2024-06-30"]["values"]["revenue"] == pytest.approx(115)


def test_q2_and_q3_derive_from_year_to_date_values_when_quarters_are_not_reported():
    facts = [
        fact("Revenues", "USD", "Q", "2024-03-31", 100, "2024-05-01"),
        fact("Revenues", "USD", "D181", "2024-06-30", 210, "2024-08-01"),
        fact("Revenues", "USD", "D273", "2024-09-30", 330, "2024-11-01"),
        fact("Revenues", "USD", "FY", "2024-12-31", 500, "2025-02-01"),
    ]
    rows = by_end(build_statements(facts, AS_OF)["quarterly"])
    assert rows["2024-06-30"]["values"]["revenue"] == pytest.approx(110)
    assert rows["2024-06-30"]["basis"]["revenue"] == "derived_ytd"
    assert rows["2024-09-30"]["values"]["revenue"] == pytest.approx(120)
    # Q4 uses the derived Q2 and Q3 as well as the reported Q1
    assert rows["2024-12-31"]["values"]["revenue"] == pytest.approx(170)


def test_ttm_sums_four_consecutive_quarters():
    rows = by_end(build_statements(base_facts(), AS_OF)["quarterly"])
    assert rows["2024-12-31"]["ttm"]["revenue"] == pytest.approx(500)
    assert rows["2025-03-31"]["ttm"]["revenue"] == pytest.approx(530)
    assert rows["2024-09-30"]["ttm"] is None  # only three quarters are known


def test_ratios_use_ttm_on_quarters_and_fiscal_year_on_annual_rows():
    out = build_statements(base_facts(), AS_OF)
    q4 = by_end(out["quarterly"])["2024-12-31"]
    assert q4["ratios_basis"] == "ttm"
    assert q4["ratios"]["net_margin"] == pytest.approx(80 / 500)
    assert q4["ratios"]["debt_to_equity"] == pytest.approx(50 / 500)
    fy = out["annual"][0]
    assert fy["ratios_basis"] == "fiscal_year"
    assert fy["ratios"]["net_margin"] == pytest.approx(80 / 500)


def test_per_share_figures_are_never_derived_into_quarters():
    facts = base_facts() + [
        fact("EarningsPerShareDiluted", "USD-per-shares", "FY", "2024-12-31", 2.5, "2025-02-01"),
    ]
    out = build_statements(facts, AS_OF)
    assert "diluted_eps" not in by_end(out["quarterly"])["2024-12-31"]["values"]
    fy = out["annual"][0]
    assert fy["values"]["diluted_eps"] == pytest.approx(2.5)
    assert fy["basis"]["diluted_eps"] == "reported"


def test_year_on_year_growth_matches_the_same_quarter_one_year_earlier():
    rows = by_end(build_statements(base_facts(), AS_OF)["quarterly"])
    assert rows["2025-03-31"]["growth"]["revenue_yoy"] == pytest.approx(0.3)
    assert rows["2024-03-31"]["growth"]["revenue_yoy"] is None


def test_metrics_table_is_unique_by_concept_and_unit():
    seen = set()
    for metric in METRICS:
        for concept in metric.concepts:
            assert (concept, metric.unit) not in seen, concept
            seen.add((concept, metric.unit))


def test_points_for_ignores_concepts_outside_the_metric_table():
    facts = [fact("SomethingElse", "USD", "Q", "2024-03-31", 1, "2024-05-01")]
    assert points_for(facts) == []


def price(close=200.0, day="2025-02-14"):
    return {
        "price_date": date.fromisoformat(day),
        "close": close,
        "source_code": "test_prices",
        "first_available": ts(day),
    }


def test_valuation_multiples_use_raw_close_times_same_period_shares():
    as_of = ts("2025-02-15")  # the Q4 filing is public; Q1 2025 is not yet
    statements = build_statements(base_facts(), as_of)
    view = valuation(statements, price(), as_of)
    assert view["status"] == "ok"
    assert view["statement_period_end"] == "2024-12-31"
    assert view["market_cap"] == pytest.approx(2000)
    assert view["net_debt"] == pytest.approx(-50)
    assert view["enterprise_value"] == pytest.approx(1950)
    assert view["price"]["age_days"] == 1
    m = view["multiples"]
    assert m["pe_ttm"] == pytest.approx(2000 / 80)
    assert m["price_to_sales_ttm"] == pytest.approx(4)
    assert m["price_to_book"] == pytest.approx(4)
    assert m["ev_to_ebit_ttm"] is None  # no operating income in the fixture


def test_valuation_without_a_price_is_price_required_not_a_guess():
    as_of = ts("2025-02-15")
    view = valuation(build_statements(base_facts(), as_of), None, as_of)
    assert view["status"] == "price_required"
    assert "market_cap" not in view


def test_valuation_without_statements_reports_no_statements():
    as_of = ts("2024-01-01")
    view = valuation(build_statements([], as_of), price(), as_of)
    assert view["status"] == "no_statements"


def test_research_lists_missing_metrics_and_oldest_first_trend():
    as_of = ts("2025-06-01")
    statements = build_statements(base_facts(), as_of)
    view = company_research("0000320193", statements, {"status": "price_required"})
    assert view["status"] == "ok"
    assert view["coverage"]["metrics_total"] == len(METRICS)
    assert "cost_of_revenue" in view["coverage"]["missing"]
    assert "revenue" not in view["coverage"]["missing"]
    trend_ends = [t["end"] for t in view["trend"]]
    assert trend_ends == ["2024-03-31", "2024-06-30", "2024-09-30", "2024-12-31", "2025-03-31"]
    assert view["valuation"] == {"status": "price_required"}


def test_research_without_statements_reports_no_statements():
    view = company_research("0000320193", {"quarterly": [], "annual": []}, {})
    assert view["status"] == "no_statements"
