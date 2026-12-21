"""Evaluate one agent version: simulated callers over real audio -> call logs -> judge -> summary.

python -m improve.evaluate --version v3 --split train,select --parallel 3
"""
from __future__ import annotations

import argparse
import asyncio
import json
import socket
import statistics
import time
from pathlib import Path

import yaml

from ria.config import VERSIONS_DIR, api_key
from ria.server import serve

from .caller import run_sim_call
from .judge import Judge

ROOT = Path(__file__).resolve().parents[1]
RUNS_DIR = ROOT / "runs"


def load_personas(splits: str | list | None = None, ids: list | None = None) -> list[dict]:
    ps = yaml.safe_load((ROOT / "improve" / "personas.yaml").read_text())["personas"]
    if ids:
        ps = [p for p in ps if p["id"] in ids]
    if splits and splits != "all":
        want = splits.split(",") if isinstance(splits, str) else splits
        ps = [p for p in ps if p["split"] in want]
    return ps


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def summarize(results: list[dict]) -> dict:
    ok = [r for r in results if r.get("score") is not None and not r.get("infra_error")]
    by_split: dict = {}
    for r in ok:
        by_split.setdefault(r.get("split") or "?", []).append(r["score"])
    cpm = [r["det"]["metrics"]["cost_per_min_usd"] for r in ok if r["det"]["metrics"].get("cost_per_min_usd")]
    cost = [r["det"]["metrics"]["cost_usd"] for r in ok if r["det"]["metrics"].get("cost_usd") is not None]
    lat = [r["det"]["metrics"]["response_latency_ms_p50"] for r in ok if r["det"]["metrics"].get("response_latency_ms_p50") is not None]
    wpt = [r["det"]["metrics"]["agent_words_per_turn"] for r in ok if r["det"]["metrics"].get("agent_words_per_turn")]
    dur = [r["det"]["metrics"]["duration_s"] for r in ok if r["det"]["metrics"].get("duration_s")]
    total_min = sum(dur) / 60 if dur else 0
    return {
        "n_calls": len(results),
        "n_scored": len(ok),
        "infra_errors": [r.get("infra_error") for r in results if r.get("infra_error")],
        "mean_score": round(statistics.mean([r["score"] for r in ok]), 1) if ok else None,
        "by_split": {k: round(statistics.mean(v), 1) for k, v in by_split.items()},
        "pass_rate": round(sum(1 for r in ok if r["score"] >= 70 and not r["hard_fails"]) / len(ok), 2) if ok else None,
        "hard_fail_calls": sum(1 for r in ok if r["hard_fails"]),
        # cost per minute over the whole suite = total cost / total minutes (not a mean of ratios)
        "cost_per_min_usd": round(sum(cost) / total_min, 5) if total_min else None,
        "mean_cost_per_call_usd": round(statistics.mean(cost), 5) if cost else None,
        "median_call_cost_per_min_usd": round(statistics.median(cpm), 5) if cpm else None,
        "latency_p50_ms_median": int(statistics.median(lat)) if lat else None,
        "words_per_turn_mean": round(statistics.mean(wpt), 1) if wpt else None,
        "per_persona": {r["persona"]: r["score"] for r in ok},
        "judge_models": {m: sum(1 for r in ok if (r.get("judge_usage") or {}).get("judge_model", "?") == m)
                         for m in {(r.get("judge_usage") or {}).get("judge_model", "?") for r in ok}},
    }


async def evaluate(version: str, personas: list[dict], parallel: int = 3, k: int = 1, agent_model: str | None = None,
                   sim_model: str = "gemini-3.1-flash-live-preview", judge_model: str = "gemini-3.5-flash-lite",
                   tag: str = "") -> dict:
    key = api_key()
    run_id = time.strftime("%Y%m%d-%H%M%S") + f"-{version}" + (f"-{tag}" if tag else "")
    run_dir = RUNS_DIR / run_id
    (run_dir / "results").mkdir(parents=True, exist_ok=True)
    calls_dir = run_dir / "calls"
    port = free_port()
    ready, stop = asyncio.Event(), asyncio.Event()
    server = asyncio.create_task(serve(version, "127.0.0.1", port, calls_dir=calls_dir, ready=ready, stop=stop,
                                       model_override=agent_model))
    await asyncio.wait_for(ready.wait(), 10)
    judge = Judge(key, judge_model)
    sem = asyncio.Semaphore(parallel)
    results: list[dict] = []

    def infra_problem(sim, call) -> str:
        """A call cut short by quota/network is an infrastructure failure, not an agent failure."""
        if call is None:
            return sim.error or "no call log written"
        if call.get("outcome") == "technical_error":
            return f"agent technical_error: {call.get('notes')}"
        fell_back = [n for n in call.get("notes", []) if str(n).startswith("fallback_model")]
        if fell_back:  # production keeps the call alive on another model; an evaluation must measure the version's own
            return f"ran on a fallback model, not the version's: {fell_back[0]}"
        if not call.get("transcript"):
            return f"empty call (sim error: {sim.error}; notes {call.get('notes')})"
        if sim.error and "quota" in sim.error.lower():
            return f"sim failed: {sim.error}"
        return ""

    async def one(p: dict, rep: int):
        for attempt in range(3):
            async with sem:
                cid = f"{run_id[9:15]}-{version}-{p['id']}-{rep}" + (f"-retry{attempt}" if attempt else "")
                print(f"  [{version}] calling as {p['id']} (#{rep}) ...", flush=True)
                sim = await run_sim_call(p, f"ws://127.0.0.1:{port}/call", key, cid, sim_model=sim_model)
            path = calls_dir / cid / "call.json"
            for _ in range(50):
                if path.exists():
                    break
                await asyncio.sleep(0.2)
            call = json.loads(path.read_text()) if path.exists() else None
            problem = infra_problem(sim, call)
            if not problem:
                break
            print(f"  [{version}] {p['id']}: infra problem ({problem[:120]}), retrying in 40 s", flush=True)
            await asyncio.sleep(40)
        if True:  # (kept flat for readability of the retry loop above)
            if problem:
                r = {"persona": p["id"], "split": p.get("split"), "call_id": cid, "score": None, "infra_error": problem}
            else:
                r = await asyncio.to_thread(judge.score, call, p)
                if r.get("error"):
                    r["infra_error"] = r["error"]
        r["call_path"] = str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)  # portable in the repo
        r["sim"] = {"model": sim.sim_model, "ended_by": sim.ended_by, "duration_s": sim.duration_s, "error": sim.error, "usage_reports": len(sim.sim_usage)}
        (run_dir / "results" / f"{cid}.json").write_text(json.dumps(r, ensure_ascii=False, indent=2))
        s = r.get("score")
        print(f"  [{version}] {p['id']}#{rep}: score={s} hard={r.get('hard_fails')} infra={r.get('infra_error')}", flush=True)
        results.append(r)

    try:
        await asyncio.gather(*(one(p, rep) for rep in range(k) for p in personas))
    finally:
        stop.set()
        await server
    summary = summarize(results)
    summary.update({"version": version, "run_id": run_id, "agent_model": agent_model, "sim_model": sim_model,
                    "judge_model": judge_model, "personas": [p["id"] for p in personas], "k": k})
    (run_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    # keep a pointer in the version folder so the loop can reuse results
    evals = VERSIONS_DIR / version / "evals"
    evals.mkdir(exist_ok=True)
    (evals / f"{run_id}.json").write_text(json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=2))
    return {"summary": summary, "results": results, "run_dir": str(run_dir)}


def cached_results(version: str) -> list[dict]:
    out: list[dict] = []
    d = VERSIONS_DIR / version / "evals"
    if d.exists():
        for f in sorted(d.glob("*.json")):
            out.extend(json.loads(f.read_text()).get("results", []))
    return [r for r in out if r.get("score") is not None and not r.get("infra_error")]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--split", default="train,select")
    ap.add_argument("--persona", action="append", help="limit to these persona ids")
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--k", type=int, default=1)
    ap.add_argument("--agent-model", default=None, help="override the version's Live model (dev)")
    ap.add_argument("--sim-model", default="gemini-3.1-flash-live-preview")
    ap.add_argument("--judge-model", default="gemini-3.5-flash-lite")
    a = ap.parse_args()
    ps = load_personas(a.split, a.persona)
    out = asyncio.run(evaluate(a.version, ps, a.parallel, a.k, a.agent_model, a.sim_model, a.judge_model))
    print(json.dumps(out["summary"], indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
