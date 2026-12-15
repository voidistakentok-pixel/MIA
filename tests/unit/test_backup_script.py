"""The backup script's checksum gate. These cases stop before any database is touched."""

import hashlib
import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "backup_db.sh"


def _run_verify(dump: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "MIA_DATABASE_URL": "postgresql+psycopg://u:p@127.0.0.1:1/none"}
    return subprocess.run(
        ["bash", str(SCRIPT), "--verify", str(dump)],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )


def _write_dump_with_checksum(directory: Path) -> Path:
    dump = directory / "mia-test.dump"
    dump.write_bytes(b"original dump bytes")
    digest = hashlib.sha256(dump.read_bytes()).hexdigest()
    (directory / "mia-test.dump.sha256").write_text(f"{digest}  mia-test.dump\n")
    return dump


@pytest.mark.skipif(not SCRIPT.exists(), reason="backup script not present")
def test_tampered_dump_fails_checksum(tmp_path: Path) -> None:
    dump = _write_dump_with_checksum(tmp_path)
    dump.write_bytes(b"tampered dump bytes")

    result = _run_verify(dump)

    assert result.returncode != 0
    assert "checksum mismatch" in result.stderr


@pytest.mark.skipif(not SCRIPT.exists(), reason="backup script not present")
def test_missing_checksum_file_fails(tmp_path: Path) -> None:
    dump = tmp_path / "mia-nock.dump"
    dump.write_bytes(b"bytes")

    result = _run_verify(dump)

    assert result.returncode != 0
    assert "checksum mismatch" in result.stderr


@pytest.mark.skipif(not SCRIPT.exists(), reason="backup script not present")
def test_tampered_encrypted_dump_fails_checksum_before_decrypting(tmp_path: Path) -> None:
    dump = tmp_path / "mia-test.dump.enc"
    dump.write_bytes(b"Salted__original encrypted bytes")
    digest = hashlib.sha256(dump.read_bytes()).hexdigest()
    (tmp_path / "mia-test.dump.enc.sha256").write_text(f"{digest}  mia-test.dump.enc\n")
    dump.write_bytes(b"Salted__tampered encrypted bytes")

    result = _run_verify(dump)

    assert result.returncode != 0
    assert "checksum mismatch" in result.stderr
