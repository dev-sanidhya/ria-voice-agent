"""Version ledger: versions/ledger.jsonl (machine) + versions/LEDGER.md (human)."""
from __future__ import annotations

import json
import time

from ria.config import VERSIONS_DIR

LEDGER = VERSIONS_DIR / "ledger.jsonl"


def rows() -> list[dict]:
    if not LEDGER.exists():
        return []
    return [json.loads(line) for line in LEDGER.read_text().splitlines() if line.strip()]


def upsert(row: dict) -> None:
    rs = [r for r in rows() if r["version"] != row["version"]]
    row.setdefault("updated_at", time.strftime("%Y-%m-%d %H:%M"))
    rs.append(row)
    LEDGER.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rs))
    render()


def get(version: str) -> dict | None:
    return next((r for r in rows() if r["version"] == version), None)


def render() -> None:
    rs = rows()
    lines = [
        "# Version ledger",
        "",
        "Every agent version, who made the change (optimizer = the automated loop, engineer = us), and how quality and cost moved.",
        "Quality = mean judge score (0-100) on simulated real-audio calls; `train` personas feed the optimizer, `select` decides acceptance,",
        "`holdout` is never used for decisions, `edge` is the production edge-case suite (22 Dec). Cost = total Gemini cost / total call minutes, from the API usage reports.",
        "",
        "| version | parent | by | status | train | select | holdout | edge | pass rate | hard-fail calls | $/min | latency p50 | words/turn | change |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rs:
        s = r.get("scores", {})
        lines.append(
            f"| {r['version']} | {r.get('parent') or '-'} | {r.get('created_by')} | {r.get('status')} | {s.get('train', '-')} | "
            f"{s.get('select', '-')} | {s.get('holdout', '-')} | {s.get('edge', '-')} | {r.get('pass_rate', '-')} | {r.get('hard_fail_calls', '-')} | "
            f"{r.get('cost_per_min_usd', '-')} | {r.get('latency_p50_ms', '-')} | {r.get('words_per_turn', '-')} | "
            f"{(r.get('summary') or '; '.join(r.get('changes', [])[:3]))[:220]} |"
        )
    lines += ["", "## Details", ""]
    for r in rs:
        lines.append(f"### {r['version']} ({r.get('created_by')}, {r.get('status')})")
        if r.get("summary"):
            lines.append(r["summary"])
        for c in r.get("changes", []):
            lines.append(f"- {c}")
        if r.get("diagnosis"):
            lines.append("Diagnosis that motivated it:")
            lines += [f"  - {d}" for d in r["diagnosis"]]
        if r.get("evals"):
            lines.append(f"Eval runs: {', '.join(r['evals'])}")
        lines.append("")
    (VERSIONS_DIR / "LEDGER.md").write_text("\n".join(lines))


def record_eval(version: str, summary: dict, base: dict | None = None) -> dict:
    """Merge an evaluation summary into the version's ledger row."""
    r = get(version) or dict(base or {"version": version})
    scores = dict(r.get("scores", {}))
    scores.update(summary.get("by_split", {}))
    r["scores"] = scores
    for k_src, k_dst in (("cost_per_min_usd", "cost_per_min_usd"), ("pass_rate", "pass_rate"),
                         ("hard_fail_calls", "hard_fail_calls"), ("latency_p50_ms_median", "latency_p50_ms"),
                         ("words_per_turn_mean", "words_per_turn")):
        if summary.get(k_src) is not None:
            r[k_dst] = summary[k_src]
    r.setdefault("evals", []).append(summary.get("run_id"))
    upsert(r)
    return r
