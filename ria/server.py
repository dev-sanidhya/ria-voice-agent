"""WebSocket server: ws://localhost:8765/call, one call per connection, many at once."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import signal

import websockets

from .call import Call
from .config import HOST, MAX_CONCURRENT_CALLS, MAX_FRAME_BYTES, PORT, api_key
from .versions import load_version

log = logging.getLogger("ria.server")


async def serve(version_name: str, host: str = HOST, port: int = PORT, live_factory=None, calls_dir=None,
                ready: asyncio.Event | None = None, stop: asyncio.Event | None = None,
                model_override: str | None = None) -> None:
    version = load_version(version_name)
    if model_override:
        version.spec["model"] = model_override
    key = api_key() if live_factory is None else "test"
    slots = asyncio.Semaphore(MAX_CONCURRENT_CALLS)
    active: set[asyncio.Task] = set()

    async def handler(ws):
        path = ws.request.path.split("?")[0] if ws.request else "/call"
        if path.rstrip("/") != "/call":
            await ws.close(code=1008, reason="use /call")
            return
        if slots.locked():
            await ws.send(json.dumps({"type": "end", "outcome": "capacity"}))
            await ws.close(code=1013, reason="at capacity")
            return
        async with slots:
            call = Call(ws, version, key, live_factory=live_factory, calls_dir=calls_dir)
            task = asyncio.current_task()
            active.add(task)
            try:
                await call.run()
            finally:
                active.discard(task)
                log.info("call %s ended: %s", call.call_id, call.outcome)

    stop = stop or asyncio.Event()
    async with websockets.serve(handler, host, port, max_size=MAX_FRAME_BYTES, ping_interval=20, ping_timeout=30):
        log.info("Ria %s (%s, model %s) listening on ws://%s:%s/call", version_name, version.name, version.spec["model"], host, port)
        if ready:
            ready.set()
        await stop.wait()
        # graceful shutdown: let calls in progress finish (up to 15 s), logs get written
        if active:
            await asyncio.wait(active, timeout=15)


def main() -> None:
    ap = argparse.ArgumentParser(description="Run Ria")
    ap.add_argument("--version", default="final")
    ap.add_argument("--host", default=HOST)
    ap.add_argument("--port", type=int, default=PORT)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    loop = asyncio.new_event_loop()
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass
    loop.run_until_complete(serve(args.version, args.host, args.port, stop=stop))


if __name__ == "__main__":
    main()
