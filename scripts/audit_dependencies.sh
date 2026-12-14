#!/usr/bin/env bash
# Scan the locked dependency set (uv.lock) against the PyPI advisory database with pip-audit.
# Needs network access and uv. Exits non-zero when a vulnerability is reported.
set -euo pipefail
cd "$(dirname "$0")/.."
req=$(mktemp)
trap 'rm -f "$req"' EXIT
# The project itself (-e .) is not a published dependency and cannot be audited as one.
uv export --frozen --no-hashes --no-emit-project --format requirements-txt >"$req"
uvx --python 3.12 pip-audit -r "$req" --progress-spinner off
