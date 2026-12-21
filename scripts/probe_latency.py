"""Measure end-of-speech -> first Ria audio latency under different turn-detection settings.
python scripts/probe_latency.py MODEL caller.pcm"""
import asyncio, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ria.gemini_live import LiveSession
from ria.config import api_key

VARIANTS = {
    "default": ({}, False),
    "silence300": ({"automaticActivityDetection": {"silenceDurationMs": 300, "endOfSpeechSensitivity": "END_SENSITIVITY_HIGH"}}, False),
    "default+streamEnd": ({}, True),
    "silence500+streamEnd": ({"automaticActivityDetection": {"silenceDurationMs": 500}}, True),
}

async def run(model, pcm, name):
    rtc, stream_end = VARIANTS[name]
    setup = {"model": f"models/{model}", "generationConfig": {"responseModalities": ["AUDIO"]},
             "systemInstruction": {"parts": [{"text": "You are Ria, a Thomas Cook holiday consultant on a call. Reply in one short Hinglish sentence."}]}}
    if rtc: setup["realtimeInputConfig"] = rtc
    lats = []
    s = LiveSession(api_key()); await s.open(setup)
    first = asyncio.Event(); t_first = [0.0]
    async def rd():
        async for ev in s.events():
            if ev.audio and not first.is_set():
                t_first[0] = time.monotonic(); first.set()
    r = asyncio.create_task(rd())
    sil = b"\0" * 640
    for rep in range(2):
        first.clear()
        for i in range(0, len(pcm), 640):
            await s.send_audio(pcm[i:i+640]); await asyncio.sleep(0.02)
        t_end = time.monotonic()
        sent_end = False
        for k in range(300):
            if stream_end and not sent_end and k == 15:  # 300 ms after speech end, like a local VAD would
                await s.send_audio_stream_end(); sent_end = True
            if not (stream_end and sent_end):
                await s.send_audio(sil)
            await asyncio.sleep(0.02)
            if first.is_set(): break
        try: await asyncio.wait_for(first.wait(), 6)
        except asyncio.TimeoutError: pass
        lats.append(round(t_first[0] - t_end, 2) if first.is_set() else None)
        await asyncio.sleep(5)  # let reply play out
        for _ in range(50): await s.send_audio(sil); await asyncio.sleep(0.02)
    r.cancel(); await s.close()
    print(f"{model:40s} {name:22s} latency_s={lats}", flush=True)

async def main():
    model, f = sys.argv[1], sys.argv[2]
    pcm = Path(f).read_bytes()
    for name in (sys.argv[3].split(",") if len(sys.argv) > 3 else VARIANTS):
        await run(model, pcm, name)
asyncio.run(main())
