"""Phase 5 macro analysis: curve, overview and revisions on synthetic frames (test-only fixtures).

Values here are invented to check arithmetic and point-in-time rules. They are never stored and
never shown as macro data.
"""

from datetime import UTC, date, datetime

import polars as pl
import pytest

from mia.macro.curve import curve_history, curve_on
from mia.macro.overview import overview
from mia.macro.revisions import revision_detail, revision_summary
from mia.macro.store import FRAME_SCHEMA


def ts(day: str) -> datetime:
    return datetime.fromisoformat(f"{day}T00:00:00+00:00").astimezone(UTC)


def row(
    code,
    obs,
    value,
    filed,
    *,
    unit="index",
    name=None,
    source="BLS",
    frequency="M",
    vintage=None,
    revised=False,
):
    return {
        "code": code,
        "name": name or code,
        "source_code": source,
        "unit": unit,
        "frequency": frequency,
        "obs_date": date.fromisoformat(obs),
        "value": float(value),
        "first_available": ts(filed),
        "vintage": vintage,
        "revision_observed": revised,
    }


def frame(rows) -> pl.DataFrame:
    return pl.DataFrame(rows, schema=FRAME_SCHEMA)


def yield_row(tenor, day, value, filed):
    return row(
        f"UST.YC.{tenor}",
        day,
        value,
        filed,
        unit="percent",
        source="UST",
        frequency="D",
    )


# --- curve ---------------------------------------------------------------------------------


def test_curve_spreads_and_inversion_flags():
    day = "2025-03-03"
    f = frame(
        [
            yield_row("3M", day, 4.3, "2025-03-04"),
            yield_row("2Y", day, 4.0, "2025-03-04"),
            yield_row("10Y", day, 4.2, "2025-03-04"),
            yield_row("30Y", day, 4.5, "2025-03-04"),
        ]
    )
    view = curve_on(f, ts("2025-03-05"))
    assert view["status"] == "ok"
    assert view["date"] == day
    assert [p["tenor"] for p in view["points"]] == ["3M", "2Y", "10Y", "30Y"]
    spreads = view["spreads"]
    assert spreads["10y_2y"]["value"] == pytest.approx(0.2)
    assert spreads["10y_2y"]["inverted"] is False
    assert spreads["10y_3m"]["value"] == pytest.approx(-0.1)
    assert spreads["10y_3m"]["inverted"] is True
    assert spreads["2y_3m"]["inverted"] is True
    assert spreads["30y_10y"]["value"] == pytest.approx(0.3)
    assert "1M" in view["missing_tenors"]
    assert "10Y" not in view["missing_tenors"]


def test_curve_ignores_versions_first_published_after_as_of():
    day = "2025-03-03"
    f = frame(
        [
            yield_row("2Y", day, 4.0, "2025-03-04"),
            yield_row("2Y", day, 3.9, "2025-03-05"),  # newer version, public by as_of
            yield_row("10Y", day, 4.2, "2025-03-04"),
            yield_row("10Y", day, 4.9, "2025-03-10"),  # published after as_of: must be ignored
        ]
    )
    view = curve_on(f, ts("2025-03-05"))
    levels = {p["tenor"]: p["value"] for p in view["points"]}
    assert levels["10Y"] == pytest.approx(4.2)
    assert levels["2Y"] == pytest.approx(3.9)
    assert view["spreads"]["10y_2y"]["value"] == pytest.approx(0.3)


def test_curve_with_no_tenors_reports_no_data():
    f = frame([row("BLS.CPI", "2025-01-01", 300, "2025-02-01")])
    view = curve_on(f, ts("2025-03-05"))
    assert view["status"] == "no_data"
    assert view["points"] == []


def test_curve_history_with_no_known_rows_is_empty_not_an_error():
    assert curve_history(frame([]), ts("2025-03-05")) == []
    f = frame([row("BLS.CPI", "2025-01-01", 300, "2025-02-01")])
    assert curve_history(f, ts("2025-03-05")) == []


def test_curve_history_is_newest_first_and_lists_inverted_spreads():
    f = frame(
        [
            yield_row("3M", "2025-03-03", 4.3, "2025-03-04"),
            yield_row("10Y", "2025-03-03", 4.2, "2025-03-04"),
            yield_row("3M", "2025-03-04", 4.0, "2025-03-05"),
            yield_row("10Y", "2025-03-04", 4.4, "2025-03-05"),
        ]
    )
    hist = curve_history(f, ts("2025-03-06"))
    assert [h["date"] for h in hist] == ["2025-03-04", "2025-03-03"]
    assert hist[0]["10y_3m"] == pytest.approx(0.4)
    assert hist[0]["inverted"] == []
    assert hist[1]["inverted"] == ["10y_3m"]


# --- overview ------------------------------------------------------------------------------

CPI = "BLS.CPI"
UNEMP = "BLS.UNRATE"
FILED = "2025-02-15"


def cpi_rows(revised_last: bool = False):
    rows = []
    for month in range(1, 13):
        rows.append(row(CPI, f"2024-{month:02d}-01", 100 + month - 1, FILED, name="CPI"))
    rows.append(row(CPI, "2025-01-01", 110, FILED, name="CPI"))
    if revised_last:
        rows.append(row(CPI, "2025-01-01", 111, "2025-02-18", name="CPI", revised=True))
    return rows


def test_overview_reports_year_on_year_percent_change_for_index_series():
    as_of = ts("2025-02-20")
    out = {r["code"]: r for r in overview(frame(cpi_rows()), as_of)}
    cpi = out[CPI]
    assert cpi["obs_date"] == "2025-01-01"
    assert cpi["value"] == pytest.approx(110)
    assert cpi["year_ago"] == {"obs_date": "2024-01-01", "value": 100}
    assert cpi["yoy_change"] == pytest.approx(10)
    assert cpi["yoy_pct"] == pytest.approx(0.10)
    assert cpi["yoy_basis"] == "percent_change"
    assert cpi["previous"]["obs_date"] == "2024-12-01"
    assert cpi["change"] == pytest.approx(-1)  # Dec 2024 was 111, Jan 2025 is 110
    assert cpi["revised"] is False
    assert cpi["vintage_status"] == "not_recorded"


def test_overview_uses_percentage_point_difference_for_percent_series():
    as_of = ts("2025-02-20")
    f = frame(
        [
            row(UNEMP, "2024-01-01", 3.7, FILED, unit="percent", name="Unemployment"),
            row(UNEMP, "2025-01-01", 4.0, FILED, unit="percent", name="Unemployment"),
        ]
    )
    unemp = overview(f, as_of)[0]
    assert unemp["yoy_change"] == pytest.approx(0.3)
    assert unemp["yoy_pct"] is None
    assert unemp["yoy_basis"] == "difference"


def test_overview_reports_no_year_ago_when_history_is_too_short():
    f = frame([row(CPI, "2024-06-01", 100, FILED), row(CPI, "2024-07-01", 101, FILED)])
    cpi = overview(f, ts("2025-02-20"))[0]
    assert cpi["year_ago"] is None
    assert cpi["yoy_pct"] is None


def test_overview_uses_newest_known_version_and_counts_versions():
    as_of = ts("2025-02-20")
    cpi = overview(frame(cpi_rows(revised_last=True)), as_of)[0]
    assert cpi["value"] == pytest.approx(111)
    assert cpi["versions"] == 2
    assert cpi["revised"] is True


def test_overview_before_a_revision_shows_the_original_value():
    as_of = ts("2025-02-16")
    cpi = overview(frame(cpi_rows(revised_last=True)), as_of)[0]
    assert cpi["value"] == pytest.approx(110)
    assert cpi["revised"] is False


def test_overview_excludes_series_with_nothing_public_at_as_of():
    f = frame([row("BLS.LATE", "2025-01-01", 5, "2025-06-01")])
    assert overview(f, ts("2025-02-20")) == []


# --- revisions -----------------------------------------------------------------------------


def test_revision_summary_reports_revised_dates_and_status():
    f = frame(cpi_rows(revised_last=True) + [row(UNEMP, "2025-01-01", 4.0, FILED, unit="percent")])
    out = {r["code"]: r for r in revision_summary(f, ts("2025-03-01"))}
    cpi = out[CPI]
    assert cpi["status"] == "revisions_observed"
    assert cpi["revised_dates"] == 1
    assert cpi["max_versions"] == 2
    assert cpi["observation_dates"] == 13
    assert out[UNEMP]["status"] == "no_revision_history"


def test_revision_status_is_vintage_history_when_source_gives_vintages_only():
    f = frame(
        [row("FRED.GDP", "2025-01-01", 20000, FILED, vintage=date(2025, 2, 10), source="FRED_CSV")]
    )
    summary = revision_summary(f, ts("2025-03-01"))[0]
    assert summary["status"] == "vintage_history"
    assert summary["vintage_rows"] == 1


def test_revision_status_is_not_claimed_as_absence_when_nothing_is_recorded():
    f = frame([row(UNEMP, "2025-01-01", 4.0, FILED, unit="percent")])
    summary = revision_summary(f, ts("2025-03-01"))[0]
    assert summary["status"] == "no_revision_history"
    assert summary["revised_dates"] == 0


def test_revision_summary_ignores_versions_public_only_after_as_of():
    f = frame(cpi_rows(revised_last=True))
    summary = revision_summary(f, ts("2025-02-16"))[0]
    assert summary["status"] == "no_revision_history"


def test_revision_detail_gives_the_size_of_each_revision():
    detail = revision_detail(frame(cpi_rows(revised_last=True)), CPI, ts("2025-03-01"))
    assert detail["status"] == "revisions_observed"
    assert len(detail["revised"]) == 1
    rev = detail["revised"][0]
    assert rev["obs_date"] == "2025-01-01"
    assert rev["revision"] == pytest.approx(1)
    assert [v["value"] for v in rev["versions"]] == [110, 111]


def test_revision_detail_for_unknown_series_is_not_found():
    detail = revision_detail(frame(cpi_rows()), "BLS.NOPE", ts("2025-03-01"))
    assert detail == {"code": "BLS.NOPE", "status": "not_found", "revised": []}


def test_empty_frames_give_empty_results():
    empty = pl.DataFrame(schema=FRAME_SCHEMA)
    assert overview(empty, ts("2025-03-01")) == []
    assert revision_summary(empty, ts("2025-03-01")) == []
    assert curve_on(empty, ts("2025-03-01"))["status"] == "no_data"
