"""Empirical probe: how does Live bill a multi-turn audio call?

Questions answered by measurement (results go in NOTES.md):
1. Is usageMetadata per turn or cumulative?
2. Does streaming pure silence cost input-audio tokens?
3. Is the whole context (system prompt + history) re-billed on every turn?
Usage: python scripts/probe_billing.py MODEL caller1.pcm caller2.pcm
"""
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dotenv import dotenv_values  # noqa: E402

from ria.gemini_live import LiveSession  # noqa: E402

KEY = dotenv_values(Path(__file__).resolve().parents[1] / ".env")["GEMINI_API_KEY"]
FRAME = 640  # 20 ms at 16 kHz s16


async def stream(s, pcm: bytes):
    for i in range(0, len(pcm), FRAME):
        await s.send_audio(pcm[i : i + FRAME])
        await asyncio.sleep(0.02)


async def main(model, f1, f2, sys_words=2000):
    sysprompt = "You are Ria, a travel consultant. Reply in one short sentence.\n" + ("filler fact. " * sys_words)
    setup = {
        "model": f"models/{model}",
        "generationConfig": {"responseModalities": ["AUDIO"]},
        "systemInstruction": {"parts": [{"text": sysprompt}]},
        "inputAudioTranscription": {},
        "outputAudioTranscription": {},
    }
    s = LiveSession(KEY)
    await s.open(setup)
    log = []

    async def reader():
        async for ev in s.events():
            t = round(time.monotonic() - s.opened_at, 2)
            if ev.usage:
                log.append(("usage", t, ev.usage))
            if ev.input_text:
                log.append(("in", t, ev.input_text))
            if ev.output_text:
                log.append(("out", t, ev.output_text))
            if ev.turn_complete:
                log.append(("turn_complete", t, None))

    rt = asyncio.create_task(reader())
    silence = b"\x00" * FRAME
    # phase A: 10 s of pure silence
    for _ in range(500):
        await s.send_audio(silence)
        await asyncio.sleep(0.02)
    log.append(("mark", "after 10s silence", None))
    await asyncio.sleep(1)
    for f in (f1, f2):
        await stream(s, Path(f).read_bytes())
        for _ in range(150):  # 3 s trailing silence so server VAD ends the turn
            await s.send_audio(silence)
            await asyncio.sleep(0.02)
        await asyncio.sleep(6)
        log.append(("mark", f"after {f}", None))
    # phase C: another 10 s silence after turns
    for _ in range(500):
        await s.send_audio(silence)
        await asyncio.sleep(0.02)
    await asyncio.sleep(2)
    rt.cancel()
    await s.close()
    for row in log:
        print(json.dumps(row, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2], sys.argv[3]))
