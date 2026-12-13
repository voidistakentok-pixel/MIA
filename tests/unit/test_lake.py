import polars as pl
import pytest

from mia.storage.lake import DataLake, LakeError


@pytest.fixture
def lake(tmp_path) -> DataLake:
    return DataLake(tmp_path / "lake")


@pytest.fixture
def prices() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "asset_class": ["equity", "equity", "fx", "equity"],
            "year": [2024, 2024, 2024, 2025],
            "symbol": ["AAA", "BBB", "EURUSD", "AAA"],
            "close": [10.5, 20.0, 1.09, 11.0],
        }
    )


def test_round_trip_through_duckdb_and_polars(lake, prices):
    paths = lake.write_partitioned(prices, "prices_daily", ["asset_class", "year"])
    assert len(paths) == 3
    assert all(p.parent.parent.name.startswith("asset_class=") for p in paths)
    assert (lake.root / "prices_daily" / "asset_class=equity" / "year=2025").is_dir()

    result = lake.query(
        "prices_daily", "SELECT count(*) AS n, sum(close) AS total FROM prices_daily"
    )
    assert result.row(0) == (4, pytest.approx(10.5 + 20.0 + 1.09 + 11.0))

    scanned = lake.scan("prices_daily").filter(pl.col("asset_class") == "fx").collect()
    assert scanned.get_column("symbol").to_list() == ["EURUSD"]


def test_identical_rewrite_is_a_no_op(lake, prices):
    first = sorted(lake.write_partitioned(prices, "prices_daily", ["asset_class", "year"]))
    second = sorted(lake.write_partitioned(prices, "prices_daily", ["asset_class", "year"]))
    assert first == second
    assert not list(lake.root.glob("**/.tmp-*"))


def test_changed_data_adds_a_file_and_keeps_the_original(lake, prices):
    original = lake.write_partitioned(prices, "prices_daily", ["asset_class", "year"])
    revised = prices.with_columns(pl.col("close") * 1.1)
    updated = lake.write_partitioned(revised, "prices_daily", ["asset_class", "year"])
    assert set(original).isdisjoint(updated)
    for path in original:
        assert path.exists(), "original raw file must never be overwritten"


@pytest.mark.parametrize("bad_name", ["Prices", "x; DROP TABLE y", "", "1abc", "a" * 65])
def test_rejects_unsafe_dataset_names(lake, prices, bad_name):
    with pytest.raises(LakeError):
        lake.write_partitioned(prices, bad_name, ["asset_class"])


def test_rejects_null_partition_values(lake):
    frame = pl.DataFrame({"venue": [None, "X"], "v": [1, 2]})
    with pytest.raises(LakeError, match="nulls"):
        lake.write_partitioned(frame, "quotes", ["venue"])


def test_missing_dataset_raises(lake):
    with pytest.raises(LakeError, match="no data"):
        lake.scan("does_not_exist")
    with pytest.raises(LakeError, match="no data"):
        lake.query("does_not_exist", "SELECT 1")
