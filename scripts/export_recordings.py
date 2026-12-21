"""Copy selected calls (audio.wav + call.json + judge result) into recordings/ for the submission.

python scripts/export_recordings.py runs/<run_id> [call_id ...]     # default: every scored call in the run
"""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    run = Path(sys.argv[1])
    ids = sys.argv[2:] or [p.stem for p in (run / "results").glob("*.json")]
    out = ROOT / "recordings"
    out.mkdir(exist_ok=True)
    index = []
    for cid in ids:
        src = run / "calls" / cid
        res = run / "results" / f"{cid}.json"
        if not (src / "call.json").exists():
            continue
        dst = out / cid
        dst.mkdir(exist_ok=True)
        shutil.copy(src / "audio.wav", dst / "audio.wav")
        shutil.copy(src / "call.json", dst / "call.json")
        r = json.loads(res.read_text()) if res.exists() else {}
        if res.exists():
            shutil.copy(res, dst / "judge.json")
        c = json.loads((src / "call.json").read_text())
        index.append(f"| {cid} | {c.get('version')} | {r.get('persona')} | {c.get('duration_s')} s | {c.get('outcome')} | "
                     f"{r.get('score')} | ${c.get('cost_usd')} | {(r.get('critique') or '')[:160]} |")
    md = out / "README.md"
    head = ["# Recorded calls", "", "Stereo 16 kHz: left = caller (simulated persona), right = Ria. `call.json` is the agent's own log; "
            "`judge.json` is the automatic review.", "", "| call | version | persona | length | outcome | score | cost | judge note |",
            "|---|---|---|---|---|---|---|---|"]
    old = [line for line in md.read_text().splitlines()[len(head):]] if md.exists() else []
    keep = [line for line in old if line.startswith("| ") and not any(f"| {i} |" in line for i in ids)]
    md.write_text("\n".join(head + keep + index) + "\n")
    print(f"exported {len(index)} calls to {out}")


if __name__ == "__main__":
    main()
