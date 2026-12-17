"""SPY 1-minute loader: NYSE early-close calendar and RTH filter, on synthetic bars."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from mia.research.quant_lab import minute
from mia.research.quant_lab.minute import load_spy_rth_1m, nyse_early_close

ET = ZoneInfo("America/New_York")


@pytest.mark.parametrize(
    "day, expected",
    [
        (date(2018, 11, 23), True),  # day after Thanksgiving 2018
        (date(2025, 11, 28), True),  # day after Thanksgiving 2025
        (date(2024, 12, 24), True),  # Christmas Eve, Tuesday
        (date(2025, 12, 24), True),  # Christmas Eve, Wednesday
        (date(2019, 7, 3), True),  # July 3, Wednesday
        (date(2024, 7, 3), True),  # July 3, Wednesday
        (date(2023, 7, 3), False),  # July 3, Monday: no early close
        (date(2026, 7, 3), False),  # July 3, Friday observed holiday: no bars anyway
        (date(2019, 11, 25), False),  # regular Monday before Thanksgiving
        (date(2022, 12, 24), False),  # Christmas Eve on a Saturday: no session
        (date(2019, 6, 27), False),  # ordinary Thursday
    ],
)
def test_early_close_calendar(day: date, expected: bool) -> None:
    assert nyse_early_close(day) is expected


def _minute_bars(session: date, start_hm: tuple[int, int], n: int) -> list[dict]:
    """Consecutive 1-minute bars for `session` starting at the ET clock time `start_hm`."""
    start = datetime(session.year, session.month, session.day, *start_hm, tzinfo=ET)
    rows = []
    for i in range(n):
        ts = start + timedelta(minutes=i)
        rows.append(
            {
                "ts_event": ts.astimezone(UTC),
                "open": 100.0,
                "high": 100.5,
                "low": 99.5,
                "close": 100.0 + i * 0.01,
                "volume": 10,
            }
        )
    return rows


def _write_archive(root: Path, rows: list[dict]) -> None:
    """Write one-day synthetic bars in the DBN-shaped frame the loader decodes."""
    folder = root / "databento" / minute.SPY_ARCHIVE
    folder.mkdir(parents=True)
    # The loader globs *.ohlcv-1m.dbn.zst; the decoder is patched to return the frame below.
    (folder / "arcx-pillar-test.ohlcv-1m.dbn.zst").write_bytes(b"")


def test_regular_day_keeps_0930_to_1559_et(tmp_path: Path, monkeypatch) -> None:
    """Full day: bars from 09:30 through 15:59 ET (390), with the 16:00+ extended hours dropped."""
    rows = _minute_bars(date(2019, 6, 27), (9, 30), 480)  # 09:30 through 17:29 ET
    _patch_decode(monkeypatch, tmp_path, rows)
    out = load_spy_rth_1m(tmp_path)
    assert out.height == 390
    assert out["session"].unique().to_list() == [date(2019, 6, 27)]


def test_early_close_keeps_0930_to_1259_et(tmp_path: Path, monkeypatch) -> None:
    """Early close: bars from 09:30 through 12:59 ET (210); the afternoon prints are dropped."""
    rows = _minute_bars(date(2019, 11, 29), (9, 30), 480)
    _patch_decode(monkeypatch, tmp_path, rows)
    out = load_spy_rth_1m(tmp_path)
    assert out.height == 210


def test_duplicate_timestamps_keep_one_bar(tmp_path: Path, monkeypatch) -> None:
    rows = _minute_bars(date(2019, 6, 27), (9, 30), 390)
    _patch_decode(monkeypatch, tmp_path, rows + rows[:5])
    out = load_spy_rth_1m(tmp_path)
    assert out.height == 390


def test_missing_archive_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_spy_rth_1m(tmp_path)


def _patch_decode(monkeypatch, tmp_path: Path, rows: list[dict]) -> None:
    """Stand in for databento decoding: one synthetic file yielding `rows` as a SPY frame."""
    import pandas as pd

    _write_archive(tmp_path, rows)
    frame = pd.DataFrame(rows)
    frame["ts_event"] = pd.to_datetime(frame["ts_event"], utc=True)
    frame["symbol"] = "SPY"
    frame = frame.set_index("ts_event").reset_index()

    class _Store:
        @staticmethod
        def from_file(_path: str):
            return _Store()

        def to_df(self):
            return frame.set_index("ts_event")

    monkeypatch.setattr(minute.db, "DBNStore", _Store)
