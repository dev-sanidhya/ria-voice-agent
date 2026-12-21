"""Re-score saved calls (no new calls): fills in results whose judge step failed, or all with --all.

python -m improve.rejudge runs/<run_id> [--all]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from ria.config import VERSIONS_DIR, api_key

from .evaluate import load_personas, summarize
from .judge import Judge


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--judge-model", default="gemini-3.5-flash-lite")
    a = ap.parse_args()
    run = Path(a.run)
    personas = {p["id"]: p for p in load_personas("all")}
    judge = Judge(api_key(), a.judge_model)
    results = []
    # calls that never got a result file (e.g. the run was stopped while judging)
    for cd in sorted((run / "calls").iterdir()):
        f = run / "results" / f"{cd.name}.json"
        if not f.exists() and (cd / "call.json").exists():
            pid = next((p for p in sorted(personas, key=len, reverse=True) if f"-{p}-" in cd.name), None)
            if pid:
                f.write_text(json.dumps({"persona": pid, "split": personas[pid].get("split"), "call_id": cd.name,
                                         "score": None, "infra_error": "judge failed: not judged",
                                         "call_path": str(cd / "call.json")}))
    for f in sorted((run / "results").glob("*.json")):
        r = json.loads(f.read_text())
        redo = a.all or (r.get("infra_error", "") or "").startswith("judge failed")
        cp = Path(r.get("call_path", run / "calls" / r["call_id"] / "call.json"))
        if redo and cp.exists():
            call = json.loads(cp.read_text())
            nr = judge.score(call, personas[r["persona"]])
            if nr.get("error"):
                nr["infra_error"] = nr["error"]
            nr["call_path"], nr["sim"] = str(cp), r.get("sim")
            r = nr
            f.write_text(json.dumps(r, ensure_ascii=False, indent=2))
            print(f"{r['call_id']}: {r.get('score')} {r.get('hard_fails')} {r.get('infra_error', '')}")
        results.append(r)
    sp = run / "summary.json"
    s = json.loads(sp.read_text()) if sp.exists() else {"version": run.name.split("-", 2)[2].split("-")[0], "run_id": run.name}
    s.update(summarize(results))
    (run / "summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=2))
    ev = VERSIONS_DIR / s["version"] / "evals" / f"{s['run_id']}.json"
    ev.parent.mkdir(parents=True, exist_ok=True)
    if True:
        ev.write_text(json.dumps({"summary": s, "results": results}, ensure_ascii=False, indent=2))
    print(json.dumps({k: s[k] for k in ("mean_score", "by_split", "pass_rate", "cost_per_min_usd")}, indent=1))


if __name__ == "__main__":
    main()
