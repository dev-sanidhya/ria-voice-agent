"""A scripted stand-in for Gemini Live, so the whole server can be tested offline."""
from __future__ import annotations

import asyncio
import base64

import numpy as np

from ria.gemini_live import parse_server_message


def tone_24k(seconds: float, freq: float = 440.0) -> bytes:
    t = np.arange(int(24_000 * seconds)) / 24_000
    return (np.sin(2 * np.pi * freq * t) * 8000).astype(np.int16).tobytes()


def audio_msg(pcm: bytes) -> dict:
    return {"serverContent": {"modelTurn": {"parts": [{"inlineData": {"mimeType": "audio/pcm;rate=24000",
                                                                       "data": base64.b64encode(pcm).decode()}}]}}}


USAGE = {"promptTokenCount": 3000, "cachedContentTokenCount": 2048, "responseTokenCount": 75, "totalTokenCount": 3075,
         "promptTokensDetails": [{"modality": "TEXT", "tokenCount": 2900}, {"modality": "AUDIO", "tokenCount": 100}],
         "cacheTokensDetails": [{"modality": "TEXT", "tokenCount": 2048}],
         "responseTokensDetails": [{"modality": "AUDIO", "tokenCount": 75}], "thoughtsTokenCount": 40}


class FakeLive:
    """Script: list of (trigger, [raw server messages]).
    trigger: "text" (any realtime text), ("audio", n_bytes) cumulative caller audio, ("tool", name) tool response.
    """

    def __init__(self, script):
        self.script = list(script)
        self.q: asyncio.Queue = asyncio.Queue()
        self.audio_in = 0
        self.texts: list[str] = []
        self.tool_responses: list = []
        self.setup = None
        self.closed = False

    async def open(self, setup):
        self.setup = setup

    def _fire(self, kind, value=None):
        while self.script:
            trig, msgs = self.script[0]
            hit = (trig == "text" and kind == "text") or \
                  (isinstance(trig, tuple) and trig[0] == "audio" and kind == "audio" and value >= trig[1]) or \
                  (isinstance(trig, tuple) and trig[0] == "tool" and kind == "tool" and value == trig[1]) or \
                  (trig == "now")
            if not hit:
                return
            self.script.pop(0)
            for m in msgs:
                self.q.put_nowait(m)

    async def send_audio(self, pcm):
        self.audio_in += len(pcm)
        self._fire("audio", self.audio_in)

    async def send_audio_stream_end(self):
        pass

    async def send_text(self, text):
        self.texts.append(text)
        self._fire("text")

    async def send_client_turn(self, text, turn_complete=True):
        await self.send_text(text)

    async def send_tool_response(self, responses):
        self.tool_responses.extend(responses)
        for r in responses:
            self._fire("tool", r["name"])

    async def events(self):
        while not self.closed:
            m = await self.q.get()
            if m == "__sleep__":
                await asyncio.sleep(0.3)
                continue
            if m == "__close__":  # Google drops the socket (1011 / 1008)
                from ria.gemini_live import LiveError
                self.closed = True
                raise LiveError("live socket closed: code=1011 reason=Internal error")
            yield parse_server_message(m)

    async def close(self):
        self.closed = True
