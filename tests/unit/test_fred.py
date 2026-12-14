"""FRED vintage windows: every vintage is covered, and no request exceeds the cap. No network."""

import asyncio
import json
from datetime import date, timedelta

from mia.config import Settings
from mia.ingestion.base import FetchOptions
from mia.ingestion.http import Response
from mia.ingestion.sources import fred as fred_module
from mia.ingestion.sources.fred import ALL_VINTAGES_START, VINTAGE_CHUNK, Fred

FIRST = date(2005, 6, 28)
VINTAGES = [(FIRST + timedelta(days=i)).isoformat() for i in range(2500)]


class FakeFred:
    """Stands in for HttpFetcher. Enforces FRED's 2000-vintage cap on real-time windows."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str]]] = []

    async def get(self, url, *, params=None, headers=None):
        params = dict(params or {})
        self.calls.append((url, params))
        if url == fred_module.VINTAGE_DATES_URL:
            offset = int(params["offset"])
            page = VINTAGES[offset : offset + int(params["limit"])]
            body = {"count": len(VINTAGES), "vintage_dates": page}
        else:
            start, end = params["realtime_start"], params["realtime_end"]
            vintages = [v for v in VINTAGES if start <= v <= end]
            if len(vintages) > 2000:
                raise AssertionError("window exceeds FRED's 2000-vintage limit")
            body = {"count": 0, "observations": []}
        return Response(
            url=url, status=200, content_type="application/json", body=json.dumps(body).encode()
        )


def test_windows_cover_every_vintage_in_chunks():
    fetcher = FakeFred()
    fred = Fred(Settings(fred_api_key="test-key"))
    options = FetchOptions(start=date(2000, 1, 1), end=date(2026, 1, 1), targets=("DGS10",))
    asyncio.run(fred.fetch(fetcher, options))

    obs_calls = [p for url, p in fetcher.calls if url == fred_module.API_URL]
    assert obs_calls, "no observation requests were made"
    assert all(p["output_type"] == "1" for p in obs_calls)
    windows = sorted({(p["realtime_start"], p["realtime_end"]) for p in obs_calls})
    assert len(windows) == -(-len(VINTAGES) // VINTAGE_CHUNK)
    assert windows[0][0] == ALL_VINTAGES_START
    # Consecutive windows touch at vintage dates and together cover all of them.
    covered = {v for v in VINTAGES if any(s <= v <= e for s, e in windows)}
    assert covered == set(VINTAGES)
    assert max(windows, key=lambda w: w[1])[1] == VINTAGES[-1]
