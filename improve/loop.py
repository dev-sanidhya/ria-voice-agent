"""The improvement loop (GEPA-style reflective evolution over real-audio simulated calls).

python -m improve.loop --start baseline --rounds 3

Each round:
  1. parent  = a version from the Pareto pool (best on at least one persona), weighted by wins
  2. minibatch = 3 train personas, the parent's weakest first (fresh calls if none cached)
  3. child   = optimizer(parent prompt, parent traces + critiques, history incl. rejections)
  4. gate 1: child on the SAME minibatch must beat the parent there, with no new hard fails
  5. gate 2: child on the `select` split must not be worse than the parent on `select`
  6. accepted children join the pool; every attempt (accepted or rejected) is in the ledger
The `holdout` split is only run at the end (--holdout) and never drives a decision.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import shutil
import statistics
import time
from pathlib import Path

from ria.config import VERSIONS_DIR, api_key
from ria.versions import list_versions, load_version

from . import ledger
from .evaluate import cached_results, evaluate, load_personas, summarize
from .optimizer import Optimizer


def refresh_row(version: str, base: dict | None = None) -> dict:
    res = cached_results(version)
    s = summarize(res) if res else {}
    r = ledger.get(version) or dict(base or {"version": version})
    if base:
        r.update({k: v for k, v in base.items() if k not in ("scores",)})
    if s:
        r["scores"] = s.get("by_split", {})
        r["pass_rate"] = s.get("pass_rate")
        r["hard_fail_calls"] = s.get("hard_fail_calls")
        r["cost_per_min_usd"] = s.get("cost_per_min_usd")
        r["latency_p50_ms"] = s.get("latency_p50_ms_median")
        r["words_per_turn"] = s.get("words_per_turn_mean")
        r["n_calls"] = s.get("n_scored")
    ledger.upsert(r)
    return r


def persona_scores(version: str) -> dict[str, float]:
    by: dict[str, list] = {}
    for r in cached_results(version):
        by.setdefault(r["persona"], []).append(r["score"])
    return {k: statistics.mean(v) for k, v in by.items()}


def pick_parent(pool: list[str]) -> str:
    """Pareto selection: versions that are best on >=1 persona, sampled by number of wins."""
    if len(pool) == 1:
        return pool[0]
    scores = {v: persona_scores(v) for v in pool}
    personas = set().union(*[set(s) for s in scores.values()])
    wins = {v: 0 for v in pool}
    for p in personas:
        best = max(scores[v].get(p, -1) for v in pool)
        for v in pool:
            if scores[v].get(p, -1) == best and best >= 0:
                wins[v] += 1
    cands = [v for v in pool if wins[v] > 0] or pool
    return random.choices(cands, weights=[wins[v] or 1 for v in cands])[0]


def next_name() -> str:
    nums = [int(n[1:]) for n in list_versions() if n.startswith("v") and n[1:].isdigit()]
    return f"v{(max(nums) + 1) if nums else 1}"


def load_calls(results: list[dict]) -> dict:
    calls = {}
    for r in results:
        try:
            calls[r["call_id"]] = json.loads(Path(r["call_path"]).read_text())
        except Exception:  # noqa: BLE001
            pass
    return calls


def mean(xs):
    return round(statistics.mean(xs), 1) if xs else 0.0


async def run(args) -> None:
    key = api_key()
    opt = Optimizer(key)
    train = load_personas("train")
    select = load_personas(args.gate_splits)
    ekw = dict(parallel=args.parallel, k=args.k, agent_model=args.agent_model, sim_model=args.sim_model,
               judge_model=args.judge_model)

    start = args.start
    refresh_row(start, {"version": start, "created_by": load_version(start).meta.get("created_by", "engineer"),
                        "parent": load_version(start).meta.get("parent"), "status": "accepted",
                        "summary": load_version(start).meta.get("summary", "")})
    pool = [start] + [r["version"] for r in ledger.rows() if r.get("status") == "accepted" and r["version"] != start
                      and r["version"] in list_versions() and args.reuse_pool]

    for rnd in range(1, args.rounds + 1):
        parent = pick_parent(pool)
        pv = load_version(parent)
        have = persona_scores(parent)
        # weakest personas first; personas never run for this parent count as weakest (unknown)
        mb = sorted(train, key=lambda p: (p["id"] in have, have.get(p["id"], 0), random.random()))[: args.minibatch]
        print(f"\n=== round {rnd}: parent {parent}; minibatch {[p['id'] for p in mb]}", flush=True)
        missing = [p for p in mb if p["id"] not in have]
        if missing:
            await evaluate(parent, missing, tag=f"r{rnd}-parent", **ekw)
            refresh_row(parent)
        parent_res = [r for r in cached_results(parent) if r["persona"] in {p["id"] for p in mb}]
        calls = load_calls(parent_res)
        hist = ledger.rows()
        print("  optimizer reflecting ...", flush=True)
        try:
            prop = await asyncio.to_thread(opt.propose, pv.prompt_template, pv.spec["toolset"], parent_res, calls, hist)
        except Exception as e:  # noqa: BLE001 - model capacity/quota: skip the round, keep everything so far
            print(f"  optimizer unavailable ({str(e)[:160]}); round skipped", flush=True)
            await asyncio.sleep(60)
            continue
        child = next_name()
        cdir = VERSIONS_DIR / child
        cdir.mkdir()
        (cdir / "prompt.md").write_text(prop["prompt"])
        cfg = json.loads((pv.path / "version.json").read_text()).get("config", {})
        meta = {"name": child, "parent": parent, "created_by": "optimizer", "optimizer_model": prop.get("model"),
                "created_at": time.strftime("%Y-%m-%d %H:%M"), "config": cfg,
                "changes": prop.get("changes", []), "diagnosis": prop.get("diagnosis", [])}
        (cdir / "version.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False))
        print(f"  child {child}: {prop.get('changes')}", flush=True)

        # gate 1: same minibatch
        await evaluate(child, mb, tag=f"r{rnd}-mb", **ekw)
        cs, ps_ = persona_scores(child), persona_scores(parent)
        c_mb = mean([cs[p["id"]] for p in mb if p["id"] in cs])
        p_mb = mean([ps_[p["id"]] for p in mb if p["id"] in ps_])
        c_hard = sum(1 for r in cached_results(child) if r["hard_fails"])
        p_hard = sum(1 for r in cached_results(parent) if r["hard_fails"] and r["persona"] in {p['id'] for p in mb})
        status = "rejected (minibatch)"
        if c_mb > p_mb and c_hard <= p_hard:
            # gate 2: selection split
            if not any(p["id"] in ps_ for p in select):
                await evaluate(parent, select, tag=f"r{rnd}-parent-select", **ekw)
            await evaluate(child, select, tag=f"r{rnd}-select", **ekw)
            cs, ps_ = persona_scores(child), persona_scores(parent)
            c_sel = mean([cs[p["id"]] for p in select if p["id"] in cs])
            p_sel = mean([ps_[p["id"]] for p in select if p["id"] in ps_])
            ids = {p["id"] for p in select}
            c_hsel = sum(1 for r in cached_results(child) if r["hard_fails"] and r["persona"] in ids)
            p_hsel = sum(1 for r in cached_results(parent) if r["hard_fails"] and r["persona"] in ids)
            if c_hsel > p_hsel:
                status = "rejected (new hard fail on select)"  # safety never trades against a better average
            else:
                status = "accepted" if c_sel >= p_sel - 1.0 else "rejected (select)"
            print(f"  select: child {c_sel} (hard {c_hsel}) vs parent {p_sel} (hard {p_hsel})", flush=True)
        print(f"  minibatch: child {c_mb} vs parent {p_mb} -> {status}", flush=True)
        refresh_row(parent)
        refresh_row(child, {"version": child, "parent": parent, "created_by": "optimizer", "status": status,
                            "changes": prop.get("changes", []), "diagnosis": prop.get("diagnosis", []),
                            "summary": f"round {rnd}: minibatch {c_mb} vs parent {p_mb}"})
        if status == "accepted":
            pool.append(child)

    if args.holdout:
        best = max(pool, key=lambda v: mean([s for p, s in persona_scores(v).items() if p in {x['id'] for x in select}]) or 0)
        print(f"\n=== holdout for best version {best}", flush=True)
        await evaluate(best, load_personas("holdout"), tag="holdout", **ekw)
        refresh_row(best)
    print("\nLedger: versions/LEDGER.md", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="baseline")
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--minibatch", type=int, default=3)
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--gate-splits", default="select",
                    help="personas for gate 2, e.g. select,edge to also block safety regressions on the edge cases")
    ap.add_argument("--k", type=int, default=1, help="calls per persona per evaluation (k>1 makes the gates less noisy)")
    ap.add_argument("--holdout", action="store_true")
    ap.add_argument("--reuse-pool", action="store_true", help="also consider earlier accepted versions as parents")
    ap.add_argument("--agent-model", default=None)
    ap.add_argument("--sim-model", default="gemini-3.1-flash-live-preview")
    ap.add_argument("--judge-model", default="gemini-3.5-flash-lite")
    asyncio.run(run(ap.parse_args()))


if __name__ == "__main__":
    main()
