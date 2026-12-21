"""Human review helper: read a run or a single call the way a reviewer would.

python -m improve.review runs/<run_id>                 # table of calls: score, fails, critique
python -m improve.review runs/<run_id> --call <id>     # full transcript + judge verdicts (+ --play to listen, macOS)
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from .judge import render_transcript


def show_run(run: Path) -> None:
    s = json.loads((run / "summary.json").read_text()) if (run / "summary.json").exists() else {}
    print(f"run {run.name}: version {s.get('version')}  mean {s.get('mean_score')}  by split {s.get('by_split')}  "
          f"pass {s.get('pass_rate')}  $/min {s.get('cost_per_min_usd')}  latency p50 {s.get('latency_p50_ms_median')} ms\n")
    for f in sorted((run / "results").glob("*.json")):
        r = json.loads(f.read_text())
        print(f"- {r['call_id']}: score {r.get('score')}  hard {r.get('hard_fails')}  failed {r.get('failed_checks')}")
        if r.get("infra_error"):
            print(f"    infra: {r['infra_error'][:160]}")
        if r.get("critique"):
            print(f"    {r['critique']}")


def show_call(run: Path, cid: str, play: bool) -> None:
    call = json.loads((run / "calls" / cid / "call.json").read_text())
    res = run / "results" / f"{cid}.json"
    print(render_transcript(call))
    print(f"\noutcome {call.get('outcome')}  duration {call.get('duration_s')} s  cost ${call.get('cost_usd')}  metrics {call.get('metrics')}")
    if res.exists():
        r = json.loads(res.read_text())
        print(f"\nscore {r.get('score')}  hard fails {r.get('hard_fails')}")
        for c in r.get("checks", []):
            print(f"  [{c['verdict']:4s}] {c['id']}: {c['evidence'][:200]}")
        print(f"\ncritique: {r.get('critique')}")
    if play and sys.platform == "darwin":
        subprocess.run(["afplay", str(run / "calls" / cid / "audio.wav")])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--call")
    ap.add_argument("--play", action="store_true")
    a = ap.parse_args()
    run = Path(a.run)
    if a.call:
        show_call(run, a.call, a.play)
    else:
        show_run(run)


if __name__ == "__main__":
    main()
