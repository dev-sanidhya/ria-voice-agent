#!/usr/bin/env bash
# Run the improvement system from the starter prompt, in a fresh workspace (our own versions/ record is untouched).
#   GEMINI_API_KEY=... ./run_improve.sh                 # 2 rounds from baseline
#   GEMINI_API_KEY=... ./run_improve.sh --rounds 3 --holdout
# All extra flags go to `python -m improve.loop` (see --help). Results: runs/loop-<time>/versions/LEDGER.md
set -euo pipefail
cd "$(dirname "$0")"
./scripts/bootstrap.sh requirements-improve.txt
WS="runs/loop-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$WS/versions"
cp -R versions/baseline "$WS/versions/baseline"
rm -rf "$WS/versions/baseline/evals"
echo "workspace: $WS"
RIA_VERSIONS_DIR="$PWD/$WS/versions" exec .venv/bin/python -u -m improve.loop --start baseline --parallel "${PARALLEL:-2}" "$@"
