"""Where the money goes: aggregate cost_breakdown over every scored call of the given versions.
python scripts/cost_report.py baseline v1 v3"""
import json, sys
from collections import defaultdict
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from improve.evaluate import cached_results

for v in sys.argv[1:]:
    tot, mins, n, turns, prompt_tok, cached_tok = defaultdict(float), 0.0, 0, 0, 0, 0
    for r in cached_results(v):
        c = json.loads(Path(r["call_path"]).read_text())
        for k, x in c["cost_breakdown"]["breakdown_usd"].items():
            tot[k] += x
        mins += c["duration_s"] / 60
        n += 1
        turns += len(c["usage"])
        prompt_tok += c["cost_breakdown"]["tokens"]["prompt"]
        cached_tok += c["cost_breakdown"]["tokens"]["cached"]
    if not n:
        continue
    s = sum(tot.values())
    print(f"\n{v}: {n} calls, {mins:.1f} min, ${s:.4f} total, ${s/mins:.4f}/min, {turns/mins:.1f} model turns/min, "
          f"avg prompt {prompt_tok/max(turns,1):.0f} tokens/turn, cached {cached_tok/max(prompt_tok,1):.0%}")
    for k, x in sorted(tot.items(), key=lambda kv: -kv[1]):
        print(f"   {k:16s} ${x/mins:.4f}/min  {x/s:5.1%}")
