"""Thin Gemini Live (BidiGenerateContent) client over a raw WebSocket.

Why raw instead of the google-genai SDK:
- the interface requires every usage report "copied unchanged"; with raw JSON we log
  exactly what Google sent, with no SDK reshaping or field renaming;
- the installed SDK defaults to API v1, where Live does not exist (we hit 404s);
- fewer moving parts on the hot audio path.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

import websockets

log = logging.getLogger("ria.live")

LIVE_URL = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)


class LiveError(RuntimeError):
    pass


@dataclass
class LiveEvent:
    """One parsed server message. `raw` is the untouched JSON dict from Google."""

    raw: dict
    audio: bytes = b""
    input_text: str = ""
    output_text: str = ""
    interrupted: bool = False
    turn_complete: bool = False
    generation_complete: bool = False
    tool_calls: list = field(default_factory=list)
    tool_cancellations: list = field(default_factory=list)
    usage: dict | None = None
    go_away: dict | None = None
    resumption_handle: str | None = None
    setup_complete: bool = False


def parse_server_message(raw: dict) -> LiveEvent:
    ev = LiveEvent(raw=raw)
    if "setupComplete" in raw:
        ev.setup_complete = True
    sc = raw.get("serverContent")
    if sc:
        for part in (sc.get("modelTurn") or {}).get("parts", []) or []:
            inline = part.get("inlineData")
            if inline and inline.get("data"):
                ev.audio += base64.b64decode(inline["data"])
        if sc.get("inputTranscription"):
            ev.input_text = sc["inputTranscription"].get("text", "") or ""
        if sc.get("outputTranscription"):
            ev.output_text = sc["outputTranscription"].get("text", "") or ""
        ev.interrupted = bool(sc.get("interrupted"))
        ev.turn_complete = bool(sc.get("turnComplete"))
        ev.generation_complete = bool(sc.get("generationComplete"))
    tc = raw.get("toolCall")
    if tc:
        ev.tool_calls = tc.get("functionCalls", []) or []
    tcc = raw.get("toolCallCancellation")
    if tcc:
        ev.tool_cancellations = tcc.get("ids", []) or []
    if "usageMetadata" in raw:
        ev.usage = raw["usageMetadata"]
    if "goAway" in raw:
        ev.go_away = raw["goAway"]
    sru = raw.get("sessionResumptionUpdate")
    if sru and sru.get("resumable") and sru.get("newHandle"):
        ev.resumption_handle = sru["newHandle"]
    return ev


class LiveSession:
    """One Live session. Usage: `await s.open(setup)`, then send_* and `async for ev in s.events()`."""

    def __init__(self, api_key: str, url: str = LIVE_URL):
        self.api_key = api_key
        self.url = url
        self.ws: Any = None
        self.opened_at = 0.0
        self._send_lock = asyncio.Lock()
        self.closed = False

    async def open(self, setup: dict, timeout: float = 15.0) -> None:
        self.ws = await websockets.connect(
            self.url,
            additional_headers={"x-goog-api-key": self.api_key},
            max_size=None,
            open_timeout=timeout,
            ping_interval=20,
            ping_timeout=20,
        )
        await self.ws.send(json.dumps({"setup": setup}))
        raw = await asyncio.wait_for(self.ws.recv(), timeout)
        msg = json.loads(raw)
        if "setupComplete" not in msg:
            raise LiveError(f"unexpected first message: {str(msg)[:300]}")
        self.opened_at = time.monotonic()

    async def _send(self, obj: dict) -> None:
        if self.closed or self.ws is None:
            return
        async with self._send_lock:
            try:
                await self.ws.send(json.dumps(obj))
            except websockets.ConnectionClosed:
                self.closed = True

    async def send_audio(self, pcm16_16k: bytes) -> None:
        await self._send(
            {
                "realtimeInput": {
                    "audio": {
                        "data": base64.b64encode(pcm16_16k).decode("ascii"),
                        "mimeType": "audio/pcm;rate=16000",
                    }
                }
            }
        )

    async def send_audio_stream_end(self) -> None:
        await self._send({"realtimeInput": {"audioStreamEnd": True}})

    async def send_text(self, text: str) -> None:
        """Realtime text input: treated like the user saying something."""
        await self._send({"realtimeInput": {"text": text}})

    async def send_client_turn(self, text: str, turn_complete: bool = True) -> None:
        await self._send(
            {
                "clientContent": {
                    "turns": [{"role": "user", "parts": [{"text": text}]}],
                    "turnComplete": turn_complete,
                }
            }
        )

    async def send_tool_response(self, responses: list[dict]) -> None:
        await self._send({"toolResponse": {"functionResponses": responses}})

    async def events(self) -> AsyncIterator[LiveEvent]:
        assert self.ws is not None
        try:
            async for raw in self.ws:
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8")
                yield parse_server_message(json.loads(raw))
        except websockets.ConnectionClosedError as e:
            self.closed = True
            raise LiveError(f"live socket closed: code={e.code} reason={e.reason}") from e
        finally:
            self.closed = True

    async def close(self) -> None:
        self.closed = True
        if self.ws is not None:
            try:
                await self.ws.close()
            except Exception:  # noqa: BLE001
                pass
