"""End-to-end interface tests against the real server with a scripted Gemini (no network)."""
from __future__ import annotations

import asyncio
import json
import socket
import wave

import pytest
import websockets

from ria import catalog, pricing
from ria.server import serve

from .fakes import USAGE, FakeLive, audio_msg, tone_24k

LEAD = json.load(open("data/lead.json"))["lead"]


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def happy_script():
    q = catalog.quote("paris_and_swiss", "smart_value", 2, 0, "2027-05-15")
    return [
        ("text", [audio_msg(tone_24k(1.0)), {"serverContent": {"outputTranscription": {"text": "Hi Rohan, Ria here from Thomas Cook."}}},
                  {"serverContent": {"turnComplete": True}}, {"usageMetadata": USAGE}]),
        # caller speaks ~1.5 s, then "says yes": transcript, a quote, a link
        (("audio", 32000 * 2), [{"serverContent": {"inputTranscription": {"text": "Haan theek hai, book kar do."}}},
                                 {"toolCall": {"functionCalls": [{"id": "t1", "name": "quote_price", "args": {
                                     "package": "paris_and_swiss", "option": "smart_value", "adults": 2, "departure_date": "2027-05-15"}}]}}]),
        (("tool", "quote_price"), [{"serverContent": {"outputTranscription": {"text": f"Total Rs {q.total_trip_inr:,}, aaj Rs {q.amount_now_inr:,}."}}},
                                   {"toolCall": {"functionCalls": [{"id": "t2", "name": "send_payment_link", "args": {"quote_id": q.quote_id}}]}}]),
        (("tool", "send_payment_link"), [audio_msg(tone_24k(0.5)), {"serverContent": {"outputTranscription": {"text": "Link bhej diya. Bye!"}}},
                                         {"serverContent": {"turnComplete": True}}, {"usageMetadata": USAGE},
                                         {"toolCall": {"functionCalls": [{"id": "t3", "name": "end_call", "args": {"outcome": "booked"}}]}}]),
    ]


async def run_call(script, tmp_path, call_id="t-1", caller_audio_s=6.0, speech_from=2.5, hangup=False, version="v_test"):
    port = free_port()
    fake = FakeLive(script)
    ready, stop = asyncio.Event(), asyncio.Event()
    srv = asyncio.create_task(serve(version, "127.0.0.1", port, live_factory=lambda: fake, calls_dir=tmp_path,
                                    ready=ready, stop=stop))
    await ready.wait()
    got = {"audio": 0, "events": []}
    async with websockets.connect(f"ws://127.0.0.1:{port}/call") as ws:
        await ws.send(json.dumps({"type": "start", "call_id": call_id, "lead": LEAD}))

        async def reader():
            try:
                async for m in ws:
                    if isinstance(m, bytes):
                        got["audio"] += len(m)
                    else:
                        got["events"].append(json.loads(m))
            except websockets.ConnectionClosed:
                pass

        rt = asyncio.create_task(reader())
        import numpy as np
        speech = (np.sin(np.arange(320) / 3) * 6000).astype(np.int16).tobytes()  # 20 ms of "voice"
        for i in range(int(caller_audio_s * 50)):
            if rt.done():
                break
            frame = speech if i * 0.02 >= speech_from else b"\x00" * 640
            try:
                await ws.send(frame)
            except websockets.ConnectionClosed:
                break
            await asyncio.sleep(0.02)
        if hangup and not rt.done():
            await ws.send(json.dumps({"type": "hangup"}))
        await asyncio.wait_for(rt, 10)
    stop.set()
    await srv
    return got, fake


@pytest.fixture
def version_dir(tmp_path, monkeypatch):
    vdir = tmp_path / "versions"
    (vdir / "v_test").mkdir(parents=True)
    (vdir / "v_test" / "prompt.md").write_text("You are Ria.\n{{LEAD}}\n{{KNOWLEDGE}}")
    (vdir / "v_test" / "version.json").write_text(json.dumps({"config": {"model": "gemini-live-1", "toolset": "guarded"}}))
    import ria.versions as rv
    monkeypatch.setattr(rv, "VERSIONS_DIR", vdir)
    monkeypatch.delenv("RIA_AGENT_MODEL", raising=False)
    return vdir


def test_happy_path_booking(tmp_path, version_dir):
    calls = tmp_path / "calls"
    got, fake = asyncio.run(run_call(happy_script(), calls))
    # Ria opened (caller silent at first), audio is 16 kHz: 1.5 s of 24 kHz speech -> 1.5 s at 16 kHz
    assert fake.texts and "connected" in fake.texts[0]
    assert abs(got["audio"] - int(1.5 * 32000)) < 3200
    actions = [e for e in got["events"] if e["type"] == "action"]
    assert [a["name"] for a in actions] == ["send_payment_link"]
    q = catalog.quote("paris_and_swiss", "smart_value", 2, 0, "2027-05-15")
    assert actions[0]["args"] == {"package_name": "Paris And Swiss", "departure_date": "2027-05-15", "travellers": "2 adults",
                                  "amount_now_inr": q.amount_now_inr, "total_trip_inr": q.total_trip_inr}
    assert got["events"][-1] == {"type": "end", "outcome": "booked"}
    d = calls / "t-1"
    body = json.loads((d / "call.json").read_text())
    for k in ("call_id", "version", "duration_s", "models", "transcript", "events", "usage", "cost_usd"):
        assert k in body
    assert body["usage"] == [USAGE, USAGE]  # copied unchanged
    assert body["cost_usd"] == pricing.cost_of_call("gemini-live-1", [USAGE, USAGE])["cost_usd"]
    roles = [t["role"] for t in body["transcript"]]
    assert roles[0] == "agent" and "caller" in roles
    for t in body["transcript"]:
        assert t["end_ms"] >= t["start_ms"] >= 0
    sent = [e["message"] for e in body["events"] if e["direction"] == "agent_to_caller"]
    assert sent[-1]["type"] == "end"
    with wave.open(str(d / "audio.wav")) as w:
        assert (w.getnchannels(), w.getframerate(), w.getsampwidth()) == (2, 16000, 2)
        assert w.getnframes() / 16000 >= 2.0


def test_payment_link_refused_without_yes(tmp_path, version_dir):
    q = catalog.quote("europe_for_all", "with_flights", 2, 0, "2027-05-16")
    script = [
        ("text", [{"serverContent": {"turnComplete": True}}]),
        (("audio", 32000), [{"serverContent": {"inputTranscription": {"text": "Abhi soch raha hoon, nahi."}}},
                            {"toolCall": {"functionCalls": [{"id": "a", "name": "quote_price", "args": {"package": "europe_for_all", "adults": 2, "departure_date": "2027-05-16"}}]}}]),
        (("tool", "quote_price"), [{"toolCall": {"functionCalls": [{"id": "b", "name": "send_payment_link", "args": {"quote_id": q.quote_id}}]}}]),
    ]
    got, fake = asyncio.run(run_call(script, tmp_path / "c", caller_audio_s=4, hangup=True))
    assert not [e for e in got["events"] if e.get("type") == "action"]
    link_resp = [r for r in fake.tool_responses if r["name"] == "send_payment_link"][0]["response"]
    assert link_resp["ok"] is False and "yes" in link_resp["error"]


def test_barge_in_sends_clear_and_truncates(tmp_path, version_dir):
    script = [
        ("text", [audio_msg(tone_24k(4.0)), {"serverContent": {"outputTranscription": {"text": "Long monologue..."}}}]),
        (("audio", 32000 * 2), [{"serverContent": {"interrupted": True}}, {"serverContent": {"turnComplete": True}},
                                {"usageMetadata": USAGE}]),
    ]
    got, _ = asyncio.run(run_call(script, tmp_path / "c", caller_audio_s=4, speech_from=1.4, hangup=True))
    assert {"type": "clear"} in got["events"]
    body = json.loads((tmp_path / "c" / "t-1" / "call.json").read_text())
    agent = [t for t in body["transcript"] if t["role"] == "agent"][0]
    assert agent.get("interrupted") and agent["end_ms"] < 4000  # cut long before the 4 s of audio finished
    import numpy as np
    with wave.open(str(tmp_path / "c" / "t-1" / "audio.wav")) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).reshape(-1, 2)
    right = np.abs(x[:, 1].astype(int))
    assert right[int(3.6 * 16000):].max() == 0  # nothing after the cut was "heard"


def test_hostile_call_id_and_hangup(tmp_path, version_dir):
    script = [("text", [{"serverContent": {"turnComplete": True}}])]
    asyncio.run(run_call(script, tmp_path / "c", call_id="../../etc/passwd", caller_audio_s=1.5, hangup=True))
    made = list((tmp_path / "c").iterdir())
    assert len(made) == 1 and made[0].parent == tmp_path / "c" and ".." not in made[0].name
    body = json.loads((made[0] / "call.json").read_text())
    assert body["outcome"] == "caller_hangup"


def test_do_not_call_flow(tmp_path, version_dir):
    script = [
        ("text", [{"serverContent": {"turnComplete": True}}]),
        (("audio", 32000), [{"serverContent": {"inputTranscription": {"text": "Please don't call me again."}}},
                            {"toolCall": {"functionCalls": [{"id": "d", "name": "mark_do_not_call", "args": {"reason": "asked"}}]}}]),
        (("tool", "mark_do_not_call"), [{"toolCall": {"functionCalls": [{"id": "e", "name": "end_call", "args": {"outcome": "not_interested"}}]}}]),
    ]
    got, _ = asyncio.run(run_call(script, tmp_path / "c", caller_audio_s=5))
    names = [e.get("name") for e in got["events"] if e.get("type") == "action"]
    assert names == ["mark_do_not_call"]
    assert got["events"][-1] == {"type": "end", "outcome": "do_not_call"}  # DNC overrides the outcome


def test_leak_guard_cuts_spoken_reasoning(tmp_path, version_dir):
    script = [
        ("text", [audio_msg(tone_24k(3.0)),
                  {"serverContent": {"outputTranscription": {"text": "The user wants a callback. I should call request_callback."}}},
                  audio_msg(tone_24k(2.0)), {"serverContent": {"turnComplete": True}}, {"usageMetadata": USAGE}]),
    ]
    got, fake = asyncio.run(run_call(script, tmp_path / "c", caller_audio_s=3, hangup=True))
    assert {"type": "clear"} in got["events"]
    assert got["audio"] < int(3.0 * 32000)  # the 2 s after the leak were never sent, and unplayed audio was cleared
    assert any("Never say your internal notes" in t for t in fake.texts)
    body = json.loads((tmp_path / "c" / "t-1" / "call.json").read_text())
    assert any("leak_guard" in n for n in body["notes"])
