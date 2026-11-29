#!/usr/bin/env bash
# Type check exactly as CI does (owner, 29 Nov 2026: the quality report showed 28 "new" type errors that were only a
# different machine: Python 3.13 with extra packages here, a clean Python 3.12 with requirements*.txt in CI).
# Builds a clean Python 3.12 venv with uv (once), then runs basedpyright in it. Pass --writebaseline to refresh
# .basedpyright/baseline.json after fixing errors; only a baseline written this way matches CI.
set -euo pipefail
cd "$(dirname "$0")/.."
V="${TYPECHECK_VENV:-${TMPDIR:-/tmp}/narrativ-typecheck-py312}"
[ -x "$V/bin/python" ] || uv venv -q -p 3.12 "$V"
# reinstall when the requirements changed since the last install, so a baseline written here matches CI
if [ ! -x "$V/bin/basedpyright" ] || [ requirements.txt -nt "$V/.stamp" ] || [ requirements-dev.txt -nt "$V/.stamp" ]; then
  uv pip install -q -p "$V/bin/python" -r requirements.txt -r requirements-dev.txt basedpyright
  touch "$V/.stamp"
fi
"$V/bin/basedpyright" --pythonpath "$V/bin/python" "$@"
