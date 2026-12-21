#!/usr/bin/env bash
# Manual testing: starts Ria agents + a browser console, all on localhost. Ctrl-C stops everything.
#   ./run_console.sh                                   # final (v5), candidate v6, baseline
#   MODEL=gemini-3.1-flash-live-preview ./run_console.sh   # run final and v6 on another Live model (e.g. quota)
# Ports: console 8800, final 8790, baseline 8791, v6 8792 (8765 is left alone for the graders' setup).
set -euo pipefail
cd "$(dirname "$0")"
./scripts/bootstrap.sh requirements-improve.txt
PY=.venv/bin/python
pids=()
cleanup() { echo; echo "stopping..."; kill "${pids[@]}" 2>/dev/null || true; wait 2>/dev/null || true; }
trap cleanup EXIT INT TERM
FINAL="$(cat versions/FINAL)"
start_agent() {  # version port model-override
  if [ -n "$3" ]; then RIA_AGENT_MODEL="$3" RIA_PORT="$2" $PY -m ria.server --version "$1" & else RIA_PORT="$2" $PY -m ria.server --version "$1" & fi
  pids+=($!)
}
start_agent final 8790 "${MODEL:-}"
start_agent v6 8792 "${MODEL:-}"
start_agent baseline 8791 ""
fm="${MODEL:-gemini-live-1}"
export RIA_CONSOLE_TARGETS="[{\"label\":\"Final ($FINAL, $fm)\",\"url\":\"ws://localhost:8790/call\"},{\"label\":\"Candidate v6 ($fm)\",\"url\":\"ws://localhost:8792/call\"},{\"label\":\"Baseline (starter prompt, 3.1 flash live)\",\"url\":\"ws://localhost:8791/call\"}]"
$PY scripts/console_server.py --port 8800 &
pids+=($!)
sleep 2
echo
echo "Open http://localhost:8800 in Chrome (allow the microphone). Use headphones."
echo "Call logs: calls/<call_id>/  |  Ctrl-C to stop everything."
wait
