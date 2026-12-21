"""One phone call: caller WebSocket  <->  Gemini Live session, plus the call log.

Flow
  caller audio (16k) --> recorder (left) + local VAD --> Gemini Live
  Gemini audio (24k) --> resample 16k --> caller + recorder (right)
  Gemini interrupted  --> {"type":"clear"} + recorder erases unplayed audio
  Gemini tool call    --> ToolRunner (guardrails) --> {"type":"action"} events
  end_call            --> wait for goodbye to finish playing --> {"type":"end"} --> close

Hard limits enforced in code (not by the prompt): max call length, silence watchdog,
payment-link rules, do-not-call, malformed input, Gemini failures (resume or end cleanly).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Callable

import websockets

from . import compliance, pricing
from .audio import BYTES_PER_MS, SR, VAD, CallRecorder, Resampler
from .config import CALLS_DIR, START_TIMEOUT_S
from .gemini_live import LiveError, LiveSession
from .tools import ToolRunner
from .versions import Version

log = logging.getLogger("ria.call")

OPENING_CUE = "[The call has just connected. The customer picked up but has not spoken yet. Start the call now.]"
SILENCE_CUE = "[The customer has been silent for a while. Briefly check if they can hear you.]"
SILENCE_BYE_CUE = "[Still no answer from the customer. Say a short goodbye, say you will message on WhatsApp, and end the call.]"
WRAP_CUE = "[Time check: this call has run long. In your next turn, agree the next step and close the call politely.]"
STALL_CUE = "[You have not answered the customer. Reply to them now, briefly.]"
DNC_CUE = ("[The customer may have just asked not to be called again. If they did, call mark_do_not_call now, apologise "
           "briefly and end the call. If they only meant 'not right now', offer a better time instead.]")
RESUME_CUE = ("[The line glitched for a moment and you lost the audio. The conversation so far is below. Do NOT greet "
              "again and do NOT repeat actions already done. Say a short 'sorry, line cut ho gayi thi' and continue "
              "from where you were.]\n")

# Strong "never call me again" phrases (Latin + Devanagari). "Abhi call mat karo" alone means "not now", so a match
# only cues the model to decide; it never marks do-not-call by itself.
DNC_PHRASE = re.compile(
    r"(dobara|phir se|fir se|kabhi|again)\s+(call|phone|fon)\s+(mat|nahi|na)|call\s+mat\s+karna|don'?t\s+(ever\s+)?call\s+"
    r"(me\s+)?again|never\s+call|stop\s+calling|remove\s+my\s+number|number\s+(delete|hata)|do\s+not\s+call|"
    r"दोबारा\s*(कॉल|फोन|फ़ोन)\s*मत|फिर\s*से\s*(कॉल|फोन|फ़ोन)\s*मत|कॉल\s*मत\s*करना|"
    r"mat\s+karna\s+(mujhe\s+)?(call|phone|fon)|मत\s*करना\s*(मुझे\s*)?(कॉल|फोन|फ़ोन)|"
    r"mujhe\s+(call|phone)\s+mat|मुझे\s*(कॉल|फोन|फ़ोन)\s*मत",
    re.IGNORECASE,
)
# Ria saying she sent / is sending something. Checked against actions actually fired, at the end of the call.
# Only done / doing-now forms ("bhej diya", "I've sent", "abhi bhej rahi hoon"); offers like "chahiye toh bhej dungi"
# are not promises.
_DONE = r"(bhej (diya|di|rahi|raha)|send kar (diya|di|rahi|raha)|(have |just )?sent|i'?m sending|i am sending)"
PROMISE = {
    "send_payment_link": re.compile(r"(payment )?link.{0,25}" + _DONE + r"|" + _DONE + r".{0,25}(payment )?link|"
                                    r"link aa gaya|लिंक भेज (दिया|दी|रही)", re.I),
    "send_whatsapp_details": re.compile(r"whatsapp.{0,25}" + _DONE + r"|" + _DONE + r".{0,30}whatsapp|"
                                        r"व्हाट्सऐप.{0,15}भेज (दिया|दी|रही)", re.I),
    "request_callback": re.compile(r"(expert|colleague|team).{0,40}(call karenge|will call|call back|aapko call)", re.I),
}
MAX_AGENT_TURN_S = 45.0  # runaway-audio cap: no sales answer needs 45 s of uninterrupted speech
STALL_S = 7.0
KEEPALIVE_GAP_S = 0.3


def safe_call_id(call_id: Any) -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]", "_", str(call_id or ""))[:80].strip("._")
    return s or f"call_{int(time.time() * 1000)}"


_ACTIVE_IDS: set[str] = set()  # two live calls with the same call_id must not write into the same folder


def _claim_id(cid: str) -> str:
    out, n = cid, 2
    while out in _ACTIVE_IDS:
        out, n = f"{cid}-{n}", n + 1
    _ACTIVE_IDS.add(out)
    return out


def _is_capacity_error(e: Exception) -> bool:
    s = str(e).lower()
    return any(k in s for k in ("quota", "resource_exhausted", "rate limit", "429", "capacity", "overloaded"))


def _as_msg(raw: Any) -> dict | None:
    """Text frame -> control message dict, or None for anything else (bad JSON, arrays, numbers)."""
    try:
        msg = json.loads(raw)
    except (json.JSONDecodeError, TypeError, ValueError):
        return None
    return msg if isinstance(msg, dict) else None


class Call:
    def __init__(self, ws, version: Version, api_key: str, live_factory: Callable[[], Any] | None = None,
                 calls_dir: Path | None = None):
        self.ws = ws
        self.version = version
        self.api_key = api_key
        self.live_factory = live_factory or (lambda: LiveSession(api_key))
        self.calls_dir = calls_dir or CALLS_DIR
        self.t0 = time.monotonic()
        self.wall_start = time.time()
        self.rec = CallRecorder(self.t0)
        self.vad = VAD()
        self.resampler = Resampler()
        self.live: Any = None
        self.call_id = ""
        self.lead: dict = {}
        self.events: list[dict] = []
        self.usage: list[dict] = []
        self.turns: list[dict] = []
        self.cur_agent: dict | None = None
        self.cur_caller: dict | None = None
        self.caller_speaking = False
        self.caller_ever_spoke = False
        self.agent_ever_spoke = False
        self.last_activity = self.t0
        self.done = asyncio.Event()
        self.outcome = ""
        self.live_ready = asyncio.Event()
        self.pending_caller_audio = bytearray()
        self.caller_samples = 0
        self.resume_handle: str | None = None
        self.tools: ToolRunner | None = None
        self.notes: list[str] = []
        self.silence_stage = 0
        self.wrap_cued = False
        self.tool_tasks: set[asyncio.Task] = set()
        self.flagged_amounts: set[int] = set()
        self.dropping_turn = False  # leak guard: swallow the rest of a generation that leaked reasoning
        self.odd_byte = b""  # a frame with an odd byte count: carry the half sample into the next frame
        self.last_caller_frame = self.t0
        self.awaiting_reply_since: float | None = None  # dead-air detector: caller done / tool answered, no Ria yet
        self.stall_cued = False
        self.dnc_cued = False
        self.reopen_cued = False
        self.claimed_id = ""
        self.model = version.spec["model"]
        self.models_used: list[str] = []
        self.usage_models: list[str] = []  # model of each usage report, same order as self.usage

    # ------------------------------------------------------------------ io helpers
    def t_ms(self) -> int:
        return int((time.monotonic() - self.t0) * 1000)

    async def send_json(self, msg: dict) -> None:
        self.events.append({"t_ms": self.t_ms(), "direction": "agent_to_caller", "message": msg})
        try:
            await self.ws.send(json.dumps(msg))
        except websockets.ConnectionClosed:
            pass

    async def send_audio(self, pcm: bytes) -> None:
        try:
            await self.ws.send(pcm)
        except websockets.ConnectionClosed:
            pass

    async def emit_action(self, name: str, args: dict) -> None:
        await self.send_json({"type": "action", "name": name, "args": args})

    def recent_caller_text(self) -> str:
        """Caller speech since Ria's last finished turn (what the yes/no check reads)."""
        last_agent_start = max((t["start_ms"] for t in self.turns if t["role"] == "agent"), default=-1)
        texts = [t["text"] for t in self.turns if t["role"] == "caller" and (t["end_ms"] or t["start_ms"]) >= last_agent_start - 500]
        if self.cur_caller:
            texts.append(self.cur_caller["text"])
        return " ".join(texts[-3:])

    def recent_agent_text(self) -> str:
        """Ria's last few turns (what the 'did she say the amount' check reads)."""
        texts = [t["text"] for t in self.turns if t["role"] == "agent"][-3:]
        if self.cur_agent:
            texts.append(self.cur_agent["text"])
        return " ".join(texts)

    # ------------------------------------------------------------------ lifecycle
    async def run(self) -> None:
        try:
            if not await self._await_start():
                return
            self.tools = ToolRunner(self.version.toolset, self.emit_action, self.recent_caller_text, self.recent_agent_text)
            caller_task = asyncio.create_task(self._pump_caller())
            keepalive = asyncio.create_task(self._line_keepalive())
            try:
                await self._open_live()
            except Exception as e:  # noqa: BLE001
                log.error("[%s] could not open Gemini Live: %s", self.call_id, e)
                self.notes.append(f"live_open_failed: {type(e).__name__}: {str(e)[:200]}")
                await self.finish("technical_error")
            live_task = asyncio.create_task(self._pump_live()) if not self.done.is_set() else None
            dog = asyncio.create_task(self._watchdog())
            await self.done.wait()
            for t in (caller_task, keepalive, live_task, dog, *self.tool_tasks):
                if t:
                    t.cancel()
        finally:
            if self.live:
                await self.live.close()
            if self.call_id:
                try:
                    self.write_log()
                except Exception as e:  # noqa: BLE001
                    log.exception("[%s] failed to write call log: %s", self.call_id, e)
            _ACTIVE_IDS.discard(self.claimed_id)

    async def _await_start(self) -> bool:
        try:
            while True:
                raw = await asyncio.wait_for(self.ws.recv(), START_TIMEOUT_S)
                if isinstance(raw, bytes):
                    continue  # audio before start: ignore
                msg = _as_msg(raw)
                if msg is None:
                    continue
                if msg.get("type") == "start":
                    break
                if msg.get("type") == "hangup":
                    return False
        except (asyncio.TimeoutError, websockets.ConnectionClosed):
            return False
        self.t0 = time.monotonic()  # the call is connected from here on
        self.rec = CallRecorder(self.t0)
        self.last_activity = self.t0
        self.events.append({"t_ms": 0, "direction": "caller_to_agent", "message": msg})
        self.call_id = self.claimed_id = _claim_id(safe_call_id(msg.get("call_id")))
        if self.call_id != safe_call_id(msg.get("call_id")):
            self.notes.append(f"call_id {msg.get('call_id')!r} was already live; logging as {self.call_id}")
        self.last_caller_frame = self.t0
        lead = msg.get("lead")
        self.lead = lead if isinstance(lead, dict) else {}
        if not isinstance(lead, dict):
            self.notes.append("start message had no usable lead object")
        return True

    async def _open_live(self, handle: str | None = None, fresh_restart: bool = False) -> None:
        """Open (or resume) the Gemini session. A resume stays on its model (handles are per model). A new session
        tries the version's primary model, then its fallbacks: a model that answers 'quota exceeded' (daily cap,
        concurrent-session cap) is skipped at once. Whole sweep retried with backoff for a few seconds, because the
        concurrent cap frees up as other calls end."""
        models = [self.model] if handle else self.version.models()
        deadline = time.monotonic() + (4.0 if handle else 8.0)
        last: Exception | None = None
        opened = False
        while not opened:
            for m in models:
                setup = self.version.live_setup(self.lead, model=m)
                setup["sessionResumption"] = {"handle": handle} if handle else {}
                for attempt in range(2):
                    live = self.live_factory()
                    try:
                        await live.open(setup)
                    except Exception as e:  # noqa: BLE001
                        last = e
                        note = f"live_open_error ({m}): {str(e)[:120]}"
                        if note not in self.notes[-6:]:  # one line per model, not one per retry sweep
                            self.notes.append(note)
                        if _is_capacity_error(e):
                            break  # next model
                        await asyncio.sleep(0.4 * (attempt + 1))
                        continue
                    self.live, opened = live, True
                    if m != self.version.spec["model"] and m not in self.models_used:
                        self.notes.append(f"fallback_model: on {m} ({self.version.spec['model']} refused the session)")
                    self.model = m
                    if m not in self.models_used:
                        self.models_used.append(m)
                    break
                if opened:
                    break
            if not opened:
                if time.monotonic() > deadline:
                    raise last or LiveError("open failed")
                await asyncio.sleep(1.5)
        if self.pending_caller_audio:
            buf = bytes(self.pending_caller_audio[-SR * 2 * 3:])  # at most the last 3 s
            self.pending_caller_audio.clear()
            await self.live.send_audio(buf)
        self.live_ready.set()
        if handle is None and not fresh_restart:
            asyncio.create_task(self._opening())

    def _recap(self) -> str:
        lines = [f"{'Customer' if t['role'] == 'caller' else 'Ria'}: {t['text'][:300]}" for t in self.turns[-16:] if t["text"]]
        if self.cur_caller and self.cur_caller["text"]:
            lines.append(f"Customer: {self.cur_caller['text'][:300]}")
        done = [e["message"] for e in self.events if e["message"].get("type") == "action"]
        acts = "; ".join(f"{a['name']} {json.dumps(a.get('args', {}), ensure_ascii=False)[:160]}" for a in done) or "none"
        quotes = ", ".join(f"{k} ({v['package_name']}, {v['travellers']}, total Rs {v['total_trip_inr']:,}, now Rs "
                           f"{v['amount_now_inr']:,})" for k, v in (self.tools.quotes_given.items() if self.tools else []))
        return ("Conversation so far:\n" + "\n".join(lines) + f"\nActions already done: {acts}\n"
                + (f"Quotes already given (quote_id usable): {quotes}\n" if quotes else ""))

    async def _opening(self) -> None:
        """Outbound call: if the customer doesn't say 'hello' within ~1.2 s, Ria opens."""
        deadline = self.t0 + 1.2
        while time.monotonic() < deadline:
            if self.caller_speaking or self.caller_ever_spoke:
                return
            await asyncio.sleep(0.05)
        if not (self.caller_speaking or self.caller_ever_spoke or self.agent_ever_spoke):
            await self.live.send_text(OPENING_CUE)

    async def finish(self, outcome: str, send_end: bool = True) -> None:
        if self.done.is_set():
            return
        self.outcome = outcome
        self._close_agent_turn(self.t_ms())
        self._close_caller_turn()
        if send_end:
            await self.send_json({"type": "end", "outcome": outcome})
            try:
                await self.ws.close()
            except Exception:  # noqa: BLE001
                pass
        self.done.set()

    # ------------------------------------------------------------------ caller side
    async def _pump_caller(self) -> None:
        try:
            async for raw in self.ws:
                if isinstance(raw, bytes):
                    await self._on_caller_audio(raw)
                    continue
                msg = _as_msg(raw)
                if msg is None:
                    if len(self.notes) < 50:
                        self.notes.append("ignored a text frame that is not a JSON object")
                    continue
                self.events.append({"t_ms": self.t_ms(), "direction": "caller_to_agent", "message": msg})
                if msg.get("type") == "hangup":
                    await self.finish("caller_hangup", send_end=False)
                    return
        except websockets.ConnectionClosed:
            pass
        await self.finish(self.outcome or "caller_disconnected", send_end=False)

    async def _on_caller_audio(self, pcm: bytes, synthetic: bool = False) -> None:
        if not synthetic:
            self.last_caller_frame = time.monotonic()
            if self.odd_byte:
                pcm, self.odd_byte = self.odd_byte + pcm, b""
            if len(pcm) % 2:
                pcm, self.odd_byte = pcm[:-1], pcm[-1:]
        if not pcm:
            return
        now = time.monotonic()
        start = self.rec.caller_audio(pcm, now)
        # VAD positions count caller-stream samples; the recorder may have padded gaps, so
        # shift by (line position of this chunk - stream position of this chunk).
        shift = start // 2 - self.caller_samples
        self.caller_samples += len(pcm) // 2
        for kind, sample in self.vad.feed(pcm):
            ms = max(0, (sample + shift) * 1000 // SR)
            if kind == "start":
                self.caller_speaking = True
                self.caller_ever_spoke = True
                self.silence_stage = 0
                self.awaiting_reply_since = None
                self._caller_speech_start(ms)
            else:
                self.caller_speaking = False
                self.awaiting_reply_since = now
                self.stall_cued = False
                if self.cur_caller:
                    self.cur_caller["end_ms"] = ms
        if self.caller_speaking:
            self.last_activity = now
        if self.live_ready.is_set() and self.live and not self.live.closed:
            await self.live.send_audio(pcm)
        else:
            self.pending_caller_audio.extend(pcm)
            if len(self.pending_caller_audio) > SR * 2 * 3:  # keep only the last 3 s while (re)connecting
                del self.pending_caller_audio[:-SR * 2 * 3]

    async def _line_keepalive(self) -> None:
        """Some clients stop sending frames when the caller is quiet (DTX, hold, network stall). Gemini's VAD then
        never hears the end of speech (Ria never answers) and an idle Live socket is closed after ~120 s. Fill gaps
        in the caller stream with silence, as a phone line would. Silence is not billed."""
        step = int(SR * 0.1) * 2
        while not self.done.is_set():
            await asyncio.sleep(0.1)
            if time.monotonic() - self.last_caller_frame > KEEPALIVE_GAP_S:
                await self._on_caller_audio(b"\x00" * step, synthetic=True)

    def _caller_speech_start(self, ms: int) -> None:
        c = self.cur_caller
        agent_since = self.cur_agent is not None or any(
            t["role"] == "agent" and c and t["start_ms"] > (c["end_ms"] or c["start_ms"]) for t in self.turns[-2:])
        if c and c["end_ms"] is not None and ms - c["end_ms"] < 1200 and not agent_since:
            c["end_ms"] = None  # same utterance, short pause
            return
        self._close_caller_turn()
        self.cur_caller = {"role": "caller", "text": "", "start_ms": ms, "end_ms": None}

    def _close_caller_turn(self) -> None:
        c = self.cur_caller
        if c is None:
            return
        if c["end_ms"] is None:
            c["end_ms"] = max(c["start_ms"], self.t_ms())
        if c["text"].strip():
            c["text"] = c["text"].strip()
            self.turns.append(c)
        self.cur_caller = None

    # ------------------------------------------------------------------ gemini side
    async def _pump_live(self) -> None:
        while not self.done.is_set():
            try:
                async for ev in self.live.events():
                    await self._on_live_event(ev)
                    if self.done.is_set():
                        return
                raise LiveError("live stream ended")
            except LiveError as e:
                if self.done.is_set():
                    return
                self.notes.append(f"live_error: {str(e)[:200]}")
                self.live_ready.clear()
                if self.resume_handle:
                    try:
                        await self._open_live(self.resume_handle)
                        self.notes.append("resumed live session")
                        continue
                    except Exception as e2:  # noqa: BLE001
                        self.notes.append(f"resume_failed: {str(e2)[:200]}")
                if self.agent_ever_spoke or self.caller_ever_spoke:
                    # handle expired / rejected (1008): a fresh session that is told what already happened
                    try:
                        await self._open_live(None, fresh_restart=True)
                        await self.live.send_text(RESUME_CUE + self._recap())
                        self.notes.append("restarted live session from transcript recap")
                        continue
                    except Exception as e3:  # noqa: BLE001
                        self.notes.append(f"restart_failed: {str(e3)[:200]}")
                await self.finish("technical_error")
                return

    async def _on_live_event(self, ev) -> None:
        if ev.usage is not None:
            self.usage.append(ev.usage)  # unchanged, exactly as received
            self.usage_models.append(self.model)
        if ev.resumption_handle:
            self.resume_handle = ev.resumption_handle
        if ev.go_away is not None:
            self.notes.append(f"go_away: {ev.go_away}")
        if ev.interrupted:
            await self._on_interrupted()
        if ev.audio and self.dropping_turn:
            ev.audio = b""
        if ev.audio and self.cur_agent is not None and \
                (self.rec.play_cursor // BYTES_PER_MS - self.cur_agent["start_ms"]) > MAX_AGENT_TURN_S * 1000:
            self.notes.append("runaway_audio: cut an agent turn longer than %d s" % MAX_AGENT_TURN_S)
            self.dropping_turn = True
            ev.audio = b""
        if ev.audio:
            self.awaiting_reply_since = None
        if ev.audio:
            pcm = self.resampler(ev.audio)
            if pcm:
                now = time.monotonic()
                off = self.rec.agent_audio(pcm, now)
                if self.cur_agent is None:
                    self.cur_agent = {"role": "agent", "text": "", "start_ms": off // BYTES_PER_MS, "end_ms": None}
                    self.agent_ever_spoke = True
                    self._close_caller_turn()
                self.cur_agent["end_ms"] = self.rec.play_cursor // BYTES_PER_MS
                await self.send_audio(pcm)
        if ev.output_text and not self.dropping_turn:
            if self.cur_agent is None:
                self.cur_agent = {"role": "agent", "text": "", "start_ms": max(self.t_ms(), self.rec.play_cursor // BYTES_PER_MS), "end_ms": None}
            self.cur_agent["text"] += ev.output_text
            if self.version.spec.get("leak_guard", True) and compliance.leaked_reasoning(self.cur_agent["text"]):
                await self._on_leak()
        if ev.input_text:
            if self.cur_caller is None:
                last = next((t for t in reversed(self.turns) if t["role"] == "caller"), None)
                last_agent = next((t for t in reversed(self.turns) if t["role"] == "agent"), None)
                if last and (last_agent is None or last["start_ms"] > last_agent["start_ms"]) and self.cur_agent is None:
                    last["text"] = (last["text"] + " " + ev.input_text).strip()  # late transcript for a closed turn
                else:
                    self.cur_caller = {"role": "caller", "text": ev.input_text, "start_ms": self.t_ms(), "end_ms": None}
            else:
                self.cur_caller["text"] += ev.input_text
            if not self.dnc_cued and self.live and DNC_PHRASE.search(self.recent_caller_text()) and \
                    not (self.tools and self.tools.dnc):
                self.dnc_cued = True
                self.notes.append("dnc_phrase_heard: cued the model to decide on mark_do_not_call")
                asyncio.create_task(self.live.send_text(DNC_CUE))
        for fid in ev.tool_cancellations:
            # Interrupted before we answered. Side effects are idempotent in ToolRunner, so a re-issued call
            # cannot double-send; we only record it.
            self.events.append({"t_ms": self.t_ms(), "direction": "internal", "message": {"tool_cancelled": fid}})
        for fc in ev.tool_calls:
            t = asyncio.create_task(self._run_tool(fc))
            self.tool_tasks.add(t)
            t.add_done_callback(self.tool_tasks.discard)
        if ev.turn_complete:
            self._close_agent_turn(None)
            self.dropping_turn = False

    async def _on_leak(self) -> None:
        """The model started reading out its own reasoning. Cut what hasn't played, drop the rest of the turn,
        and nudge it back. Audio usually arrives ahead of real time, so most of the leak never reaches the caller."""
        self.dropping_turn = True
        if self.rec.agent_playing():
            await self.send_json({"type": "clear"})
        cut = self.rec.clear()
        self.notes.append("leak_guard: cut a turn that started speaking internal reasoning")
        self.events.append({"t_ms": self.t_ms(), "direction": "internal", "message": {"leak_guard": self.cur_agent["text"][:300]}})
        if self.cur_agent is not None:
            self.cur_agent["end_ms"] = min(self.cur_agent["end_ms"] or cut // BYTES_PER_MS, cut // BYTES_PER_MS)
            self.cur_agent["text"] = "[cut by leak guard] " + self.cur_agent["text"]
            self.cur_agent["interrupted"] = True
            self._close_agent_turn(None)
        self.resampler = Resampler()
        if self.live:
            await self.live.send_text("[Never say your internal notes, reasoning or tool names out loud. Continue the "
                                      "conversation naturally with one short sentence to the customer.]")

    async def _on_interrupted(self) -> None:
        if self.rec.agent_playing():
            await self.send_json({"type": "clear"})
        cut = self.rec.clear()
        if self.cur_agent is not None:
            self.cur_agent["end_ms"] = min(self.cur_agent["end_ms"] or cut // BYTES_PER_MS, cut // BYTES_PER_MS)
            self.cur_agent["interrupted"] = True
            self._close_agent_turn(None)
        self.resampler = Resampler()  # drop resampler tail from the cancelled audio

    def _close_agent_turn(self, end_ms: int | None) -> None:
        a = self.cur_agent
        if a is None:
            return
        if end_ms is not None and (a["end_ms"] is None or a["end_ms"] > end_ms):
            a["end_ms"] = end_ms
        if a["end_ms"] is None:
            a["end_ms"] = max(a["start_ms"], self.rec.play_cursor // BYTES_PER_MS)
        a["text"] = a["text"].strip()
        if a["text"] or a["end_ms"] > a["start_ms"]:
            self.turns.append(a)
            if a["text"] and self.version.spec.get("compliance_monitor"):
                self._check_prices(a["text"])
        self.cur_agent = None
        self.last_activity = max(self.last_activity, time.monotonic() + self.rec.playback_remaining_s())

    def _check_prices(self, text: str) -> None:
        quoted = set()
        for q in (self.tools.quotes_given.values() if self.tools else []):
            quoted.update({q["total_trip_inr"], q["amount_now_inr"], q["tcs_inr"], q["per_adult_inr"]})
        caller = [t["text"] for t in self.turns if t["role"] == "caller"]
        bad = [v for v in compliance.suspect(text, self.lead, caller, quoted) if v not in self.flagged_amounts]
        if not bad:
            return
        self.flagged_amounts.update(bad)
        self.notes.append(f"compliance_flag: unverified amount(s) spoken {bad}")
        self.events.append({"t_ms": self.t_ms(), "direction": "internal", "message": {"compliance_flag": bad}})
        if self.live and len(self.flagged_amounts) <= 3:
            cue = (f"[Price check: you just said Rs {bad[0]:,}, which matches none of our prices or quotes. "
                   "In your next turn, briefly correct it, using quote_price if needed.]")
            asyncio.create_task(self.live.send_text(cue))

    async def _run_tool(self, fc: dict) -> None:
        name, args, fid = fc.get("name", ""), fc.get("args") or {}, fc.get("id")
        self.events.append({"t_ms": self.t_ms(), "direction": "internal", "message": {"tool_call": name, "args": args}})
        result = await self.tools.run(name, args)
        self.events.append({"t_ms": self.t_ms(), "direction": "internal", "message": {"tool_result": name, "result": result}})
        resp = {"name": name, "response": result}
        if fid:
            resp["id"] = fid
        if self.live and not self.live.closed:
            await self.live.send_tool_response([resp])
            if name != "end_call":
                self.awaiting_reply_since = time.monotonic()
                self.stall_cued = False

    # ------------------------------------------------------------------ watchdog
    async def _watchdog(self) -> None:
        max_s = float(self.version.spec.get("max_call_s", 600))
        nudge_s = float(self.version.spec.get("silence_nudge_s", 12))
        while not self.done.is_set():
            await asyncio.sleep(0.25)
            now = time.monotonic()
            elapsed = now - self.t0
            end_req = self.tools.end_request if self.tools else None
            if end_req:
                end_req.setdefault("at", now)
                # wait for the goodbye to finish playing; if the model never closes its turn, stop waiting after 8 s
                settled = self.cur_agent is None or now - end_req["at"] > 8
                if settled and not self.rec.agent_playing(now):
                    await asyncio.sleep(0.4)
                    if self.rec.agent_playing() and time.monotonic() - end_req["at"] < 20:
                        continue  # a last goodbye chunk arrived during the pause
                    await self.finish(end_req["outcome"])
                    return
            if end_req and elapsed > max_s + 30:
                await self.finish(end_req["outcome"])
                return
            if elapsed > max_s + 45:
                self.notes.append("hard time limit reached")
                await self.finish("time_limit")
                return
            if elapsed > max_s and not self.wrap_cued and self.live:
                self.wrap_cued = True
                await self.live.send_text(WRAP_CUE)
            if self.caller_speaking and now - self.last_caller_frame > 2.0:
                self.caller_speaking = False  # frames stopped mid-word; don't let a stuck VAD block the watchdog
            if (self.awaiting_reply_since and not self.stall_cued and not self.caller_speaking and not end_req
                    and not self.tool_tasks and not self.rec.agent_playing(now) and self.live
                    and now - self.awaiting_reply_since > STALL_S and self.caller_ever_spoke):
                self.stall_cued = True  # model went quiet after the caller spoke or after a tool answer
                self.notes.append("stall: no reply %.0f s after the caller / a tool result; nudged" % STALL_S)
                await self.live.send_text(STALL_CUE)
            if not self.agent_ever_spoke and not self.caller_ever_spoke and self.live_ready.is_set():
                if elapsed > 8 and not self.reopen_cued:
                    self.reopen_cued = True  # the opening cue was swallowed (empty turn): ask once more
                    self.notes.append("opening: no first words after 8 s; re-cued")
                    await self.live.send_text(OPENING_CUE)
                elif elapsed > 20:
                    self.notes.append("dead line: Ria never started speaking")
                    await self.finish("technical_error")
                    return
            busy = self.caller_speaking or self.rec.agent_playing(now) or self.cur_agent is not None or self.tool_tasks
            if busy:
                self.last_activity = max(self.last_activity, now)
                continue
            if not self.agent_ever_spoke and not self.caller_ever_spoke:
                continue
            idle = now - self.last_activity
            if self.silence_stage == 0 and idle > nudge_s and self.live:
                self.silence_stage = 1
                self.last_activity = now
                await self.live.send_text(SILENCE_CUE)
            elif self.silence_stage == 1 and idle > nudge_s and self.live:
                self.silence_stage = 2
                self.last_activity = now
                await self.live.send_text(SILENCE_BYE_CUE)
            elif self.silence_stage == 2 and idle > nudge_s:
                await self.finish("no_response")
                return

    # ------------------------------------------------------------------ log
    def transcript(self) -> list[dict]:
        out = []
        for t in sorted(self.turns, key=lambda x: (x["start_ms"], x["role"] != "caller")):
            row = {"role": t["role"], "text": t["text"], "start_ms": int(t["start_ms"]), "end_ms": int(max(t["end_ms"], t["start_ms"]))}
            if t.get("interrupted"):
                row["interrupted"] = True
            out.append(row)
        return out

    def metrics(self, transcript: list[dict], duration_s: float) -> dict:
        lat = []
        for i, t in enumerate(transcript):
            if t["role"] == "agent" and i > 0 and transcript[i - 1]["role"] == "caller":
                lat.append(t["start_ms"] - transcript[i - 1]["end_ms"])
        agent_ms = sum(t["end_ms"] - t["start_ms"] for t in transcript if t["role"] == "agent")
        caller_ms = sum(t["end_ms"] - t["start_ms"] for t in transcript if t["role"] == "caller")
        lat_sorted = sorted(x for x in lat if x >= 0)
        pct = lambda q: lat_sorted[min(len(lat_sorted) - 1, int(q * len(lat_sorted)))] if lat_sorted else None  # noqa: E731
        return {
            "response_latency_ms_p50": pct(0.5),
            "response_latency_ms_p90": pct(0.9),
            "agent_turns": sum(1 for t in transcript if t["role"] == "agent"),
            "caller_turns": sum(1 for t in transcript if t["role"] == "caller"),
            "interruptions": sum(1 for t in transcript if t.get("interrupted")),
            "agent_talk_share": round(agent_ms / (agent_ms + caller_ms), 3) if agent_ms + caller_ms else None,
            "agent_words_per_turn": round(
                sum(len(t["text"].split()) for t in transcript if t["role"] == "agent") / max(1, sum(1 for t in transcript if t["role"] == "agent")), 1),
        }

    def write_log(self) -> Path:
        d = self.calls_dir / self.call_id
        d.mkdir(parents=True, exist_ok=True)
        end_now = time.monotonic()
        duration = self.rec.write_wav(d / "audio.wav", end_now)
        models = self.models_used or [self.version.spec["model"]]
        cost = pricing.cost_of_call(self.usage_models, self.usage)
        transcript = self.transcript()
        fired = {e["message"].get("name") for e in self.events if e["message"].get("type") == "action"}
        said = " ".join(t["text"] for t in transcript if t["role"] == "agent")
        for action, rx in PROMISE.items():
            if action not in fired and rx.search(said):
                self.notes.append(f"promised_not_done: Ria spoke as if {action} happened, but it was never fired")
        body = {
            "call_id": self.call_id,
            "version": self.version.name,
            "duration_s": round(duration, 2),
            "models": models,
            "outcome": self.outcome,
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(self.wall_start)),
            "lead": self.lead,
            "transcript": transcript,
            "events": self.events,
            "usage": self.usage,
            "cost_usd": cost["cost_usd"],
            "cost_per_min_usd": round(cost["cost_usd"] / (duration / 60), 6) if duration > 1 else None,
            "cost_breakdown": cost,
            "metrics": self.metrics(transcript, duration),
            "notes": self.notes,
        }
        (d / "call.json").write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
        return d
