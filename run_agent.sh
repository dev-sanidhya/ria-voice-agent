#!/usr/bin/env bash
# Start Ria on ws://localhost:8765/call.
#   GEMINI_API_KEY=... ./run_agent.sh --version final      (best agent)
#   GEMINI_API_KEY=... ./run_agent.sh --version baseline   (starter prompt, unchanged)
# Any version folder name under versions/ also works (e.g. --version v4). Optional: --port N.
set -euo pipefail
cd "$(dirname "$0")"
VERSION="final"
while [ $# -gt 0 ]; do
  case "$1" in
    --version) VERSION="$2"; shift 2 ;;
    --version=*) VERSION="${1#*=}"; shift ;;
    --port) export RIA_PORT="$2"; shift 2 ;;
    -h|--help) sed -n '2,6p' "$0"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
./scripts/bootstrap.sh requirements.txt
exec .venv/bin/python -m ria.server --version "$VERSION"
