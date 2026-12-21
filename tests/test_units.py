from __future__ import annotations

import asyncio

import pytest

from improve.judge import spoken_amounts
from ria import catalog, pricing
from ria.audio import CallRecorder, Resampler
from ria.tools import ToolRunner, sounds_like_yes

# price_guide.md, "Total for 2" and "charges now" (rounded there with ~)
GUIDE = [
    ("paris_and_swiss", "land_only", "2027-05-15", 427_000, 41_000),
    ("paris_and_swiss", "smart_value", "2027-05-15", 610_000, 224_000),
    ("paris_and_swiss", "nonstop_both_ways", "2027-05-15", 684_000, None),
    ("europe_for_all", "with_flights", "2027-05-16", 459_000, 206_000),
    ("europe_for_all", "joining_direct", "2027-05-16", 329_000, None),
    ("swiss_french_delight", "with_flights", "2027-05-18", 548_000, 206_000),
    ("european_dhamaka", "with_flights", "2027-05-23", 419_000, 206_000),
    ("swiss_french_magic_riviera", "with_flights", "2027-05-23", 690_000, None),
]


@pytest.mark.parametrize("pkg,opt,date,total,now", GUIDE)
def test_quotes_match_price_guide(pkg, opt, date, total, now):
    q = catalog.quote(pkg, opt, 2, 0, date)
    assert abs(q.total_trip_inr - total) <= 0.005 * total
    if now:
        assert abs(q.amount_now_inr - now) <= 0.01 * now


def test_quote_rejects_bad_dates_and_flags_children():
    with pytest.raises(catalog.QuoteError):
        catalog.quote("europe_for_all", "with_flights", 2, 0, "2027-05-15")  # no departure that day
    q = catalog.quote("europe_for_all", "with_flights", 2, 1, "2027-05-16")
    assert not q.bookable
    assert not catalog.quote("paris_and_swiss", "land_only", 3, 0, "2027-05-15").bookable


def test_pricing_cached_vs_uncached():
    u = {"promptTokenCount": 1000, "cachedContentTokenCount": 600, "responseTokenCount": 100,
         "promptTokensDetails": [{"modality": "TEXT", "tokenCount": 1000}],
         "cacheTokensDetails": [{"modality": "TEXT", "tokenCount": 600}],
         "responseTokensDetails": [{"modality": "AUDIO", "tokenCount": 100}], "thoughtsTokenCount": 10}
    c = pricing.cost_of_report("gemini-live-1", u)
    assert c["input_text"] == pytest.approx(400 * 0.75 / 1e6)
    assert c["cached_text"] == pytest.approx(600 * 0.0375 / 1e6)
    assert c["output_audio"] == pytest.approx(100 * 12 / 1e6)
    assert c["output_thoughts"] == pytest.approx(10 * 4.5 / 1e6)
    c2 = pricing.cost_of_report("gemini-3.1-flash-live-preview", u)  # no cache price: full rate
    assert c2["input_text"] == pytest.approx(1000 * 0.75 / 1e6)


def test_pricing_unexplained_prompt_tokens_billed():
    u = {"promptTokenCount": 5000, "promptTokensDetails": [{"modality": "TEXT", "tokenCount": 3000}], "responseTokenCount": 0}
    assert pricing.cost_of_report("gemini-4-live", u)["input_text"] == pytest.approx(5000 * 0.75 / 1e6)


def test_yes_detection():
    for s in ["haan bhej do", "Yes please go ahead", "हाँ ठीक है, भेज दीजिए", "ok done", "chalo book kar do"]:
        assert sounds_like_yes(s), s
    for s in ["nahi abhi nahi", "wait, let me think", "मत भेजो", "", "kitna hai?"]:
        assert not sounds_like_yes(s), s


def test_no_false_flag_on_unknown_lakh_word():
    from ria.compliance import suspect
    lead = {"Travellers": "2 adults, 1 room"}
    assert suspect("total chah lakh das hazaar ke aas paas", lead, []) == []
    assert suspect("total zzz lakh das hazaar", lead, []) == []  # unknown word before lakh: skip, don't flag 10,000
    assert suspect("visa lagbhag bees se pachees hazaar", lead, []) == [25000]


def test_spoken_amounts():
    assert 460_000 in spoken_amounts("total around 4.6 lakh padega")
    assert 224_000 in spoken_amounts("abhi 2 lakh 24 thousand dena hoga")
    assert 206_000 in spoken_amounts("₹2,06,000 booking amount")
    assert 41_000 in spoken_amounts("sirf 41 hazaar")
    assert spoken_amounts("15 May 2027 ko") == []


def test_tool_runner_guards():
    sent = []

    async def emit(n, a):
        sent.append((n, a))

    said = {"t": ""}
    ria = {"t": ""}
    tr = ToolRunner("guarded", emit, lambda: said["t"], lambda: ria["t"])
    r = asyncio.run(tr.run("send_payment_link", {"quote_id": "QFAKE1"}))
    assert not r["ok"]
    q = asyncio.run(tr.run("quote_price", {"package": "europe_for_all", "adults": 2, "departure_date": "2027-05-16"}))
    said["t"] = "haan bhej do"
    ria["t"] = "Kya main aapko itinerary WhatsApp karoon?"  # the "haan" answered another question
    r = asyncio.run(tr.run("send_payment_link", {"quote_id": q["quote_id"]}))
    assert not r["ok"] and "amount payable now" in r["error"]
    ria["t"] = "Aaj do lakh chhe hazaar dena hoga. Link bhej doon?"
    assert asyncio.run(tr.run("send_payment_link", {"quote_id": q["quote_id"]}))["ok"]
    assert asyncio.run(tr.run("send_payment_link", {"quote_id": q["quote_id"]}))["note"].startswith("Already")
    assert len([s for s in sent if s[0] == "send_payment_link"]) == 1
    asyncio.run(tr.run("mark_do_not_call", {"reason": "x"}))
    q2 = asyncio.run(tr.run("quote_price", {"package": "european_dhamaka", "adults": 2, "departure_date": "2027-05-23"}))
    assert not asyncio.run(tr.run("send_payment_link", {"quote_id": q2["quote_id"]}))["ok"]  # DNC blocks selling


def test_recorder_alignment():
    rec = CallRecorder(t0=100.0)
    rec.caller_audio(b"\x01\x00" * 1600, now=100.1)  # 100 ms of caller audio arriving at t=100 ms
    off = rec.agent_audio(b"\x02\x00" * 16000, now=100.5)  # 1 s of Ria from 0.5 s
    assert off == int(0.5 * 16000) * 2
    rec.clear(now=101.0)  # interrupted at 1.0 s
    assert rec.play_cursor == 16000 * 2
    assert len(rec.right) == 16000 * 2


def test_resampler_rate():
    rs = Resampler()
    out = rs(b"\x00\x00" * 24000) + rs(b"", last=True)
    assert abs(len(out) // 2 - 16000) < 200
