"""Simulated caller: a Gemini Live persona that phones Ria through INTERFACE.md.

Real speech-to-speech on both sides. The caller:
- streams its "microphone" to Ria in real time, 20 ms frames, silence included;
- "hears" Ria in real time (a playback queue drained at 1x), drops unplayed audio on
  {"type":"clear"}, exactly like the graders' player;
- hangs up through a hang_up tool or a time limit.
So every simulated call is also an end-to-end conformance test of the interface.
"""
from __future__ import annotations

import asyncio
import copy
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

import websockets

from ria.audio import Resampler
from ria.gemini_live import LiveSession

FRAME = 640  # 20 ms at 16 kHz s16
ROOT = Path(__file__).resolve().parents[1]

SIM_RULES = """You are role-playing a CUSTOMER who is receiving a phone call on their mobile. Stay fully in character.
- You are NOT an assistant. Never offer help, never summarise, never say you are an AI.
- Talk like a real person on the phone: short, natural turns (usually 1-2 sentences), fillers like "haan", "acha", "hmm" are fine.
- React to what the agent actually says. Don't reveal everything at once; answer what you are asked.
- Prices and facts come from the agent; don't invent offers from Thomas Cook.
- When the conversation is over (you have agreed a next step, or you want to stop), say a short bye and then call the hang_up tool.
- If the agent ends the call, that's fine.
"""

HANG_UP_TOOL = {
    "functionDeclarations": [{
        "name": "hang_up",
        "description": "Hang up the phone after saying bye.",
        "parameters": {"type": "OBJECT", "properties": {"reason": {"type": "STRING"}}},
    }]
}


@dataclass
class SimResult:
    persona_id: str
    call_id: str
    ended_by: str = ""
    agent_outcome: str = ""
    actions: list = field(default_factory=list)
    sim_transcript: list = field(default_factory=list)
    sim_usage: list = field(default_factory=list)
    duration_s: float = 0.0
    error: str = ""
    sim_model: str = ""


def build_lead(persona: dict) -> dict:
    lead = copy.deepcopy(json.loads((ROOT / "data" / "lead.json").read_text())["lead"])
    lead.update(persona.get("lead_patch") or {})
    return lead


def sim_prompt(persona: dict, lead: dict) -> str:
    return (f"{SIM_RULES}\n## Who you are\n{persona['profile'].strip()}\n\n## How you behave on this call\n"
            f"{persona['behaviour'].strip()}\n\n## What you entered on thomascook.in two minutes ago\n"
            + "\n".join(f"- {k}: {v}" for k, v in lead.items()))


async def run_sim_call(persona: dict, agent_url: str, api_key: str, call_id: str,
                       sim_model: str = "gemini-3.1-flash-live-preview", max_s: float = 420.0) -> SimResult:
    res = SimResult(persona_id=persona["id"], call_id=call_id)
    lead = build_lead(persona)
    sim = LiveSession(api_key)
    setup = {
        "model": f"models/{sim_model}",
        "generationConfig": {"responseModalities": ["AUDIO"]},
        "systemInstruction": {"parts": [{"text": sim_prompt(persona, lead)}]},
        "tools": [HANG_UP_TOOL],
        "outputAudioTranscription": {},
    }
    if persona.get("voice"):
        setup["generationConfig"]["speechConfig"] = {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": persona["voice"]}}}
    # the simulated caller falls back to another Live model when its own is over quota, so a capacity blip on the
    # test side is not scored as (or retried like) an agent problem
    last = None
    for m in dict.fromkeys([sim_model, "gemini-live-1", "gemini-2.5-flash-native-audio-preview-12-2025"]):
        setup["model"] = f"models/{m}"
        sim = LiveSession(api_key)
        try:
            await sim.open(setup)
            res.sim_model = m
            last = None
            break
        except Exception as e:  # noqa: BLE001
            last = e
            if "quota" not in str(e).lower():
                break
    if last is not None:
        res.error = f"sim open failed: {last}"
        return res

    mic = bytearray()  # caller -> Ria, 16 kHz
    ear = bytearray()  # Ria -> caller playback queue, 16 kHz
    rs = Resampler()
    state = {"hangup_pending": False, "done": False, "cur": ""}
    t0 = time.monotonic()

    try:
        ws = await websockets.connect(agent_url, max_size=None, open_timeout=10)
    except Exception as e:  # noqa: BLE001
        res.error = f"agent connect failed: {e}"
        await sim.close()
        return res

    async def agent_reader():
        try:
            async for m in ws:
                if isinstance(m, bytes):
                    ear.extend(m)
                    continue
                ev = json.loads(m)
                if ev.get("type") == "clear":
                    ear.clear()
                elif ev.get("type") == "action":
                    res.actions.append(ev)
                elif ev.get("type") == "end":
                    res.agent_outcome = ev.get("outcome", "")
                    res.ended_by = res.ended_by or "agent"
                    # let the last words play to the caller, then stop
                    await asyncio.sleep(min(len(ear) / 32000, 5))
                    state["done"] = True
                    return
        except websockets.ConnectionClosed:
            pass
        state["done"] = True

    async def sim_reader():
        try:
            async for ev in sim.events():
                if ev.usage:
                    res.sim_usage.append(ev.usage)
                if ev.interrupted:
                    mic.clear()
                if ev.audio:
                    mic.extend(rs(ev.audio))
                if ev.output_text:
                    state["cur"] += ev.output_text
                if ev.turn_complete and state["cur"].strip():
                    res.sim_transcript.append({"t_s": round(time.monotonic() - t0, 1), "text": state["cur"].strip()})
                    state["cur"] = ""
                for fc in ev.tool_calls:
                    if fc.get("name") == "hang_up":
                        state["hangup_pending"] = True
                        await sim.send_tool_response([{"id": fc.get("id"), "name": "hang_up", "response": {"ok": True}}])
        except Exception as e:  # noqa: BLE001
            if not state["done"]:
                res.error = res.error or f"sim stream: {e}"

    await ws.send(json.dumps({"type": "start", "call_id": call_id, "lead": lead}))
    ar = asyncio.create_task(agent_reader())
    sr = asyncio.create_task(sim_reader())
    if persona.get("speaks_first", True):
        async def pick_up():
            await asyncio.sleep(0.3)
            await sim.send_text("[Your phone rang and you just picked up. Say hello the way you would.]")
        asyncio.create_task(pick_up())

    silence = b"\x00" * FRAME
    nxt = time.monotonic()
    try:
        while not state["done"]:
            if time.monotonic() - t0 > max_s:
                res.ended_by = "sim_time_limit"
                break
            if mic:
                chunk = bytes(mic[:FRAME]).ljust(FRAME, b"\x00")
                del mic[:FRAME]
            else:
                chunk = silence
                if state["hangup_pending"]:
                    res.ended_by = "caller_hangup"
                    break
            heard = bytes(ear[:FRAME]).ljust(FRAME, b"\x00") if ear else silence
            if ear:
                del ear[:FRAME]
            try:
                await ws.send(chunk)
            except websockets.ConnectionClosed:
                break
            await sim.send_audio(heard)
            nxt += 0.02
            delay = nxt - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            else:
                nxt = time.monotonic()  # fell behind; don't burst
        if res.ended_by in ("caller_hangup", "sim_time_limit") and not state["done"]:
            try:
                await ws.send(json.dumps({"type": "hangup"}))
            except websockets.ConnectionClosed:
                pass
    finally:
        res.duration_s = round(time.monotonic() - t0, 1)
        await asyncio.sleep(0.3)
        for t in (ar, sr):
            t.cancel()
        try:
            await ws.close()
        except Exception:  # noqa: BLE001
            pass
        await sim.close()
    return res
