"""Content-addressed raw payload storage on local disk.

Every provider response is written once under ``<root>/<source>/<sha256>`` before parsing.
Payloads are immutable; the same bytes always map to the same file. Reads verify the digest.
"""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from mia.ingestion.http import IngestionError

_SOURCE = re.compile(r"^[A-Z][A-Z0-9_]{0,31}$")


@dataclass(frozen=True)
class PutResult:
    sha256: str
    path: Path
    byte_size: int
    created: bool


class RawStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _dir(self, source: str) -> Path:
        if not _SOURCE.fullmatch(source):
            raise IngestionError(f"invalid source code: {source!r}")
        return self.root / source

    def path_for(self, source: str, sha256: str) -> Path:
        return self._dir(source) / sha256

    def put(self, source: str, body: bytes) -> PutResult:
        digest = hashlib.sha256(body).hexdigest()
        final = self.path_for(source, digest)
        if final.exists():
            return PutResult(digest, final, len(body), created=False)
        final.parent.mkdir(parents=True, exist_ok=True)
        tmp = final.parent / f".tmp-{uuid.uuid4().hex}"
        try:
            tmp.write_bytes(body)
            os.replace(tmp, final)
        finally:
            if tmp.exists():
                tmp.unlink()
        return PutResult(digest, final, len(body), created=True)

    def read(self, source: str, sha256: str) -> bytes:
        path = self.path_for(source, sha256)
        if not path.exists():
            raise IngestionError(f"raw payload missing: {source}/{sha256}")
        body = path.read_bytes()
        if hashlib.sha256(body).hexdigest() != sha256:
            raise IngestionError(f"raw payload corrupted (digest mismatch): {source}/{sha256}")
        return body
