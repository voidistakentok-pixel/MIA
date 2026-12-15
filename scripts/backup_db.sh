#!/usr/bin/env bash
# Back up the MIA PostgreSQL database and prove the dump restores.
#
#   scripts/backup_db.sh [backup_dir]        # write a custom-format dump + SHA-256 checksum
#   scripts/backup_db.sh --verify <dump>     # restore into a throwaway database and compare row counts
#
# Reads MIA_DATABASE_URL (the SQLAlchemy form postgresql+psycopg:// is accepted). Requires pg_dump,
# pg_restore and openssl on PATH. Dumps contain research data: keep backup_dir out of Git (it is in .gitignore).
#
# Set MIA_BACKUP_PASSPHRASE to encrypt the dump at rest (AES-256-CBC, PBKDF2). The dump is streamed
# straight into openssl, so no plaintext copy is written. The file is then named *.dump.enc. Keep the
# passphrase somewhere other than the backup directory: without it the backup cannot be read.
set -euo pipefail

raw_url="${MIA_DATABASE_URL:?set MIA_DATABASE_URL}"
pg_url="${raw_url/postgresql+psycopg:\/\//postgresql://}"
base="${pg_url%/*}"

scratch_db=""
plain_dir=""
cleanup() {
  if [[ -n "$scratch_db" ]]; then
    psql "$base/postgres" -qc "DROP DATABASE IF EXISTS \"$scratch_db\"" >/dev/null || true
  fi
  if [[ -n "$plain_dir" ]]; then
    rm -rf "$plain_dir"
  fi
}
trap cleanup EXIT

if [[ "${1:-}" == "--verify" ]]; then
  dump="${2:?usage: backup_db.sh --verify <dump>}"
  [[ -f "$dump" ]] || { echo "no such dump: $dump" >&2; exit 1; }
  # The checksum file names the dump by basename, so verify from the dump's directory.
  (cd "$(dirname "$dump")" && shasum -a 256 -c "$(basename "$dump").sha256") \
    || { echo "checksum mismatch: $dump" >&2; exit 1; }

  restore_src="$dump"
  if [[ "$dump" == *.enc ]]; then
    : "${MIA_BACKUP_PASSPHRASE:?set MIA_BACKUP_PASSPHRASE to verify an encrypted dump}"
    plain_dir=$(mktemp -d)
    restore_src="$plain_dir/restore.dump"
    openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass env:MIA_BACKUP_PASSPHRASE \
      -in "$dump" -out "$restore_src"
  fi

  # Scratch database on the same server; the dev database is never touched.
  scratch_db="mia_restore_check_$$"
  psql "$base/postgres" -v ON_ERROR_STOP=1 -qc "CREATE DATABASE \"$scratch_db\"" >/dev/null
  pg_restore --no-owner --no-privileges --exit-on-error -d "$base/$scratch_db" "$restore_src"

  tables=$(psql "$pg_url" -tAc "SELECT table_schema || '.' || table_name FROM information_schema.tables
    WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY 1")
  failures=0
  while read -r table; do
    [[ -z "$table" ]] && continue
    src=$(psql "$pg_url" -tAc "SELECT count(*) FROM $table")
    dst=$(psql "$base/$scratch_db" -tAc "SELECT count(*) FROM $table")
    if [[ "$src" != "$dst" ]]; then
      echo "MISMATCH $table: source=$src restored=$dst" >&2
      failures=$((failures + 1))
    fi
  done <<<"$tables"
  if [[ "$failures" -gt 0 ]]; then
    echo "restore check FAILED ($failures tables differ)" >&2
    exit 1
  fi
  echo "restore check OK: $(printf '%s\n' "$tables" | grep -c .) tables match"
  exit 0
fi

out_dir="${1:-backups}"
mkdir -p "$out_dir"
stamp=$(date -u +%Y%m%dT%H%M%SZ)
dump="$out_dir/mia-$stamp.dump"
if [[ -n "${MIA_BACKUP_PASSPHRASE:-}" ]]; then
  dump="$dump.enc"
  pg_dump --format=custom --no-owner --no-privileges "$pg_url" \
    | openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -salt -pass env:MIA_BACKUP_PASSPHRASE -out "$dump"
else
  pg_dump --format=custom --no-owner --no-privileges --file="$dump" "$pg_url"
fi
(cd "$out_dir" && shasum -a 256 "$(basename "$dump")" >"$(basename "$dump").sha256")
echo "$dump"
