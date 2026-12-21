"""Scripted caller for smoke tests: plays PCM files as the caller, in real time, over the interface.

python scripts/smoke_call.py --call-id smoke1 --say hello.pcm --say q1.pcm --gap 8 --max 60
Each --say file is streamed after Ria has finished speaking (or after --gap seconds).
"""
import argparse
import asyncio
import json
import time
from pathlib import Path

import websockets

FRAME = 640


async def main(a):
    lead = json.loads(Path(a.lead).read_text())["lead"]
    says = [Path(p).read_bytes() for p in a.say]
    got = {"audio_bytes": 0, "events": []}
    last_agent_audio = [0.0]
    async with websockets.connect(a.url, max_size=None) as ws:
        await ws.send(json.dumps({"type": "start", "call_id": a.call_id, "lead": lead}))
        t0 = time.monotonic()

        async def reader():
            async for m in ws:
                if isinstance(m, bytes):
                    got["audio_bytes"] += len(m)
                    last_agent_audio[0] = time.monotonic() + len(m) / 32000
                else:
                    ev = json.loads(m)
                    got["events"].append(ev)
                    print(f"[{time.monotonic()-t0:6.1f}s] <- {ev}")
                    if ev.get("type") == "end":
                        return

        rt = asyncio.create_task(reader())
        queue = list(says)
        silence = b"\x00" * FRAME
        next_t = time.monotonic()
        speaking = b""
        while not rt.done() and time.monotonic() - t0 < a.max:
            now = time.monotonic()
            if not speaking and queue and now > last_agent_audio[0] + 0.8 and (now - t0) > a.first_delay:
                speaking = queue.pop(0)
                print(f"[{now-t0:6.1f}s] -> caller speaks ({len(speaking)/32000:.1f}s)")
            if speaking:
                chunk, speaking = speaking[:FRAME], speaking[FRAME:]
                chunk = chunk.ljust(FRAME, b"\x00")
            else:
                chunk = silence
            try:
                await ws.send(chunk)
            except websockets.ConnectionClosed:
                break
            next_t += 0.02
            await asyncio.sleep(max(0, next_t - time.monotonic()))
            if not queue and not speaking and a.hangup_after_last and now > last_agent_audio[0] + a.gap:
                break
        if not rt.done():
            await ws.send(json.dumps({"type": "hangup"}))
            print("-> hangup")
            rt.cancel()
    print("agent audio seconds:", round(got["audio_bytes"] / 32000, 1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="ws://localhost:8765/call")
    ap.add_argument("--call-id", default="smoke")
    ap.add_argument("--lead", default=str(Path(__file__).resolve().parents[1] / "data" / "lead.json"))
    ap.add_argument("--say", action="append", default=[])
    ap.add_argument("--gap", type=float, default=6)
    ap.add_argument("--first-delay", type=float, default=0.0)
    ap.add_argument("--max", type=float, default=90)
    ap.add_argument("--hangup-after-last", action="store_true")
    asyncio.run(main(ap.parse_args()))
