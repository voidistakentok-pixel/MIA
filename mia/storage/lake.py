"""Local Parquet data lake with DuckDB and Polars access.

Layout:  <root>/<dataset>/<col1>=<val1>/<col2>=<val2>/part-<sha256[:16]>.parquet

Files are immutable and content-addressed. Writing identical data is a no-op; writing different
data for an existing partition adds a new file rather than overwriting the old one. This keeps
raw data recoverable; resolving which version was known at a given time belongs to the
bitemporal layer (see docs/DATABASE.md), not to the storage layer.
"""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from collections.abc import Sequence
from pathlib import Path

import duckdb
import polars as pl

_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class LakeError(Exception):
    """Raised for invalid lake operations (bad names, missing partitions, missing data)."""


class DataLake:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _dataset_dir(self, dataset: str) -> Path:
        if not _NAME.fullmatch(dataset):
            raise LakeError(f"invalid dataset name: {dataset!r}")
        return self.root / dataset

    def write_partitioned(
        self, frame: pl.DataFrame, dataset: str, partition_by: Sequence[str]
    ) -> list[Path]:
        """Write ``frame`` split by ``partition_by``. Returns the written partition file paths."""
        if not partition_by:
            raise LakeError("partition_by must name at least one column")
        missing = [c for c in partition_by if c not in frame.columns]
        if missing:
            raise LakeError(f"partition columns not in frame: {missing}")
        for col in partition_by:
            if not _NAME.fullmatch(col):
                raise LakeError(f"invalid partition column name: {col!r}")
            if frame.get_column(col).null_count() > 0:
                raise LakeError(f"partition column {col!r} contains nulls")

        dataset_dir = self._dataset_dir(dataset)
        written: list[Path] = []
        for key, group in frame.group_by(list(partition_by), maintain_order=True):
            values = key if isinstance(key, tuple) else (key,)
            part_dir = dataset_dir
            for col, val in zip(partition_by, values, strict=True):
                part_dir = part_dir / f"{col}={val}"
            part_dir.mkdir(parents=True, exist_ok=True)
            data = group.drop(list(partition_by))
            written.append(self._write_immutable(data, part_dir))
        return written

    def _write_immutable(self, data: pl.DataFrame, part_dir: Path) -> Path:
        tmp = part_dir / f".tmp-{uuid.uuid4().hex}.parquet"
        try:
            data.write_parquet(tmp, compression="zstd")
            digest = hashlib.sha256(tmp.read_bytes()).hexdigest()[:16]
            final = part_dir / f"part-{digest}.parquet"
            if final.exists():
                tmp.unlink()
            else:
                os.replace(tmp, final)
            return final
        finally:
            if tmp.exists():
                tmp.unlink()

    def scan(self, dataset: str) -> pl.LazyFrame:
        glob = self._glob(dataset)
        if not self._has_files(dataset):
            raise LakeError(f"no data for dataset {dataset!r}")
        return pl.scan_parquet(glob, hive_partitioning=True)

    def query(self, dataset: str, sql: str) -> pl.DataFrame:
        """Run SQL against a dataset. The dataset is exposed as a view named after the dataset.

        Only the dataset name is interpolated (validated against a strict pattern); user input
        should be passed as ``sql`` only when it comes from trusted code.
        """
        if not self._has_files(dataset):
            raise LakeError(f"no data for dataset {dataset!r}")
        con = duckdb.connect(database=":memory:")
        try:
            # DuckDB cannot bind parameters in DDL, so the path is embedded as a quoted literal.
            glob_literal = self._glob(dataset).replace("'", "''")
            con.execute(
                f"CREATE VIEW {dataset} AS "
                f"SELECT * FROM read_parquet('{glob_literal}', hive_partitioning=true)"
            )
            return con.sql(sql).pl()
        finally:
            con.close()

    def _glob(self, dataset: str) -> str:
        return str(self._dataset_dir(dataset) / "**" / "*.parquet")

    def _has_files(self, dataset: str) -> bool:
        base = self._dataset_dir(dataset)
        return base.exists() and any(base.glob("**/*.parquet"))
