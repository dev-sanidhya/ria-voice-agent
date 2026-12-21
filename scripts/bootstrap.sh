#!/usr/bin/env bash
# Creates .venv (Python 3.10+) and installs a requirements file once (re-installs when it changes).
set -euo pipefail
REQ="${1:-requirements.txt}"
cd "$(dirname "$0")/.."
pick_python() {
  for c in "${PYTHON:-}" python3.13 python3.12 python3.11 python3.10 python3; do
    [ -n "$c" ] || continue
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
      echo "$c"; return 0
    fi
  done
  echo "Python 3.10+ is required (set PYTHON=/path/to/python3.x)" >&2; return 1
}
if [ ! -x .venv/bin/python ]; then
  PY="$(pick_python)"
  "$PY" -m venv .venv
fi
hash_of() { (command -v sha1sum >/dev/null && sha1sum "$@" || shasum "$@") | awk '{print $1}' | tr -d '\n'; }
STAMP=".venv/.installed-$(basename "$REQ")-$(hash_of "$REQ" requirements.txt)"
if [ ! -f "$STAMP" ]; then
  .venv/bin/python -m pip install --quiet --disable-pip-version-check --upgrade pip >/dev/null
  .venv/bin/python -m pip install --quiet --disable-pip-version-check -r "$REQ"
  touch "$STAMP"
fi
