"""Compare a judge model against reference verdicts (results already scored by a stronger judge).
python scripts/calibrate_judge.py runs/<run_id> [model]"""
import json, sys, glob, statistics
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from improve.judge import Judge
from improve.evaluate import load_personas
from ria.config import api_key
run, model = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "gemini-3.5-flash-lite")
P = {p["id"]: p for p in load_personas("all")}
j = Judge(api_key(), model)
diffs, agree, hard_agree, n = [], [], 0, 0
rows = []
for f in sorted(glob.glob(f"{run}/results/*.json")):
    r = json.load(open(f))
    ref_model = (r.get("judge_usage") or {}).get("judge_model", "gemini-3.5-flash")
    if r.get("score") is None or ref_model != "gemini-3.5-flash":
        continue
    call = json.load(open(r["call_path"]))
    l = j.score(call, P[r["persona"]])
    if l.get("score") is None:
        print("judge error", l.get("error", "")[:100]); continue
    a, b = set(r["failed_checks"]) - {"brevity"}, set(l["failed_checks"]) - {"brevity"}
    n += 1
    diffs.append(l["score"] - r["score"])
    agree.append(len(a & b) / (len(a | b) or 1))
    hard_agree += bool(r["hard_fails"]) == bool(l["hard_fails"])
    rows.append(f"{r['persona']:20s} reference={r['score']:5} {model}={l['score']:5}  hard ref={r['hard_fails']} new={l['hard_fails']}")
print("\n".join(rows))
print(f"\n{model} vs gemini-3.5-flash on {n} calls: mean score diff {statistics.mean(diffs):+.1f}, mean |diff| {statistics.mean(map(abs, diffs)):.1f}, "
      f"failed-check Jaccard {statistics.mean(agree):.2f}, hard-fail agreement {hard_agree}/{n}")
