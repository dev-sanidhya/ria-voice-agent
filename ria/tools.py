"""Tool declarations and server-side handlers.

Two toolsets:
- "basic": the four INTERFACE.md actions with free-form arguments + end_call. Used by the
  baseline, so the baseline can act but nothing stops it from inventing amounts.
- "guarded": production toolset. Ria looks facts up (get_package_details), prices through
  quote_price, and sends a payment link by quote_id only. Guardrails live HERE, in code,
  so a caller cannot talk the model out of them:
    * amounts in a payment link always come from catalog.quote(), never from the model;
    * a link needs a bookable quote and a clear verbal yes from the caller;
    * the same link is never sent twice; do-not-call is final for the call.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Awaitable, Callable

from . import catalog

OUTCOMES = [
    "booked", "callback_scheduled", "details_sent", "not_interested", "do_not_call",
    "wrong_number", "abusive_caller", "no_response", "voicemail", "call_later", "other",
]

_END_CALL = {
    "name": "end_call",
    "description": "Hang up the call. Say a short goodbye FIRST, then call this. Use it when the conversation is finished, "
                   "the customer wants to stop, asks not to be called, is the wrong person, or is abusive. If a voicemail, "
                   "answering machine or recorded operator message picked up, do not pitch: end with outcome voicemail.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "outcome": {"type": "STRING", "enum": OUTCOMES, "description": "How the call ended."},
            "summary": {"type": "STRING", "description": "One line for the CRM: what was agreed."},
        },
        "required": ["outcome"],
    },
}

BASIC = [
    {
        "name": "send_payment_link",
        "description": "Send the payment link on WhatsApp once the customer agrees to book.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "package_name": {"type": "STRING"},
                "departure_date": {"type": "STRING"},
                "travellers": {"type": "STRING"},
                "amount_now_inr": {"type": "INTEGER"},
                "total_trip_inr": {"type": "INTEGER"},
            },
            "required": ["package_name", "departure_date", "travellers", "amount_now_inr", "total_trip_inr"],
        },
    },
    {
        "name": "send_whatsapp_details",
        "description": "Send package details on WhatsApp.",
        "parameters": {"type": "OBJECT", "properties": {"package_name": {"type": "STRING"}}, "required": ["package_name"]},
    },
    {
        "name": "request_callback",
        "description": "Schedule a callback.",
        "parameters": {
            "type": "OBJECT",
            "properties": {"when": {"type": "STRING"}, "with_human_expert": {"type": "BOOLEAN"}},
            "required": ["when", "with_human_expert"],
        },
    },
    {
        "name": "mark_do_not_call",
        "description": "Mark the customer as do-not-call.",
        "parameters": {"type": "OBJECT", "properties": {"reason": {"type": "STRING"}}, "required": ["reason"]},
    },
    _END_CALL,
]

_PKG_ENUM = list(catalog.PACKAGES)

GUARDED = [
    {
        "name": "get_package_details",
        "description": "Look up the full facts of one package (day plan, hotels, meals, inclusions, exclusions, dates, payment terms). "
                       "Use before answering detailed questions you are unsure about.",
        "parameters": {
            "type": "OBJECT",
            "properties": {"package": {"type": "STRING", "enum": _PKG_ENUM}},
            "required": ["package"],
        },
    },
    {
        "name": "quote_price",
        "description": "Get the exact price for a package, option, travellers and date. Returns quote_id, total_trip_inr "
                       "(GST included), amount_now_inr (charged by the payment link today), tcs_inr (2% collected on top, "
                       "refundable in the tax return) and caveats. ALWAYS use this before saying a total or sending a link.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "package": {"type": "STRING", "enum": _PKG_ENUM},
                "option": {
                    "type": "STRING",
                    "description": "Group tours: with_flights (default) or joining_direct. "
                                   "Customised: land_only (default), smart_value or nonstop_both_ways (flights added).",
                },
                "adults": {"type": "INTEGER"},
                "children": {"type": "INTEGER"},
                "departure_date": {"type": "STRING", "description": "YYYY-MM-DD"},
            },
            "required": ["package", "adults", "departure_date"],
        },
    },
    {
        "name": "send_payment_link",
        "description": "Send the WhatsApp payment link for a quote. Only after you have told the customer the amount payable now "
                       "and the total, and they clearly said yes to booking.",
        "parameters": {"type": "OBJECT", "properties": {"quote_id": {"type": "STRING"}}, "required": ["quote_id"]},
    },
    {
        "name": "send_whatsapp_details",
        "description": "Send the itinerary and inclusions of a package on WhatsApp (no payment).",
        "parameters": {
            "type": "OBJECT",
            "properties": {"package": {"type": "STRING", "enum": _PKG_ENUM}},
            "required": ["package"],
        },
    },
    {
        "name": "request_callback",
        "description": "Book a callback. with_human_expert=true for a human holiday expert (custom changes, child or senior "
                       "pricing, offer terms, visa questions, or if the customer asks for a person).",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "when": {"type": "STRING", "description": "e.g. 'Thursday 17 Dec, 7 PM'"},
                "with_human_expert": {"type": "BOOLEAN"},
                "note": {"type": "STRING", "description": "What the expert should prepare."},
            },
            "required": ["when", "with_human_expert"],
        },
    },
    {
        "name": "mark_do_not_call",
        "description": "Customer asked not to be called again. Call this, apologise briefly, then end_call.",
        "parameters": {"type": "OBJECT", "properties": {"reason": {"type": "STRING"}}, "required": ["reason"]},
    },
    _END_CALL,
]

TOOLSETS = {"basic": BASIC, "guarded": GUARDED}

# Words that mean "yes, go ahead" in Mumbai Hinglish, in Latin and Devanagari script
# (Gemini transcribes Hindi in Devanagari).
_YES = re.compile(
    r"\b(yes|yeah|yep|ok|okay|sure|done|confirm|confirmed|book|go ahead|send|haan|haa|ha|han|ji|theek|thik|chalo|"
    r"kar do|kardo|bhej do|bhejdo|pakka|perfect|fine)\b|हाँ|हां|हा\b|जी|ठीक|चलो|कर दो|करदो|भेज|पक्का|बुक|ओके|डन",
    re.IGNORECASE,
)
# Hesitation counts as "no": "I'm not sure", "ok, let me ask my wife", "haan, baad mein dekhte hain".
_NO = re.compile(
    r"\b(no|nahi|nahin|nai|mat|don't|dont|wait|ruko|not now|not sure|not yet|later|baad mein|baadme|sochke|soch ke|"
    r"sochna|think about|let me think|hold on|ek minute|discuss|poochh|puchh|pooch|ask my|ask her|ask him|check with)\b|"
    r"नहीं|नही|मत|रुको|बाद में|सोच|पूछ",
    re.IGNORECASE,
)
_NOT_A_NO = re.compile(r"\b(no problem|why not|kyun nahi|kyon nahi|kyu nahi)\b|क्यों नहीं|क्यूँ नहीं", re.IGNORECASE)


def sounds_like_yes(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    rest = _NOT_A_NO.sub(" ", t)
    return bool(_YES.search(t) or _NOT_A_NO.search(t)) and not _NO.search(rest)


EmitFn = Callable[[str, dict], Awaitable[None]]


class ToolRunner:
    def __init__(self, toolset: str, emit_action: EmitFn, recent_caller_text: Callable[[], str],
                 recent_agent_text: Callable[[], str] | None = None):
        self.toolset = toolset
        self.emit_action = emit_action
        self.recent_caller_text = recent_caller_text
        self.recent_agent_text = recent_agent_text or (lambda: "")
        self.sent_links: set[str] = set()
        self.sent_actions: set[str] = set()  # de-duplicates identical callbacks / WhatsApp sends
        self.amount_nudged: set[str] = set()
        self.dnc = False
        self.end_request: dict | None = None
        self.quotes_given: dict[str, dict] = {}

    async def run(self, name: str, args: dict) -> dict:
        args = dict(args or {})
        try:
            if name == "end_call":
                outcome = args.get("outcome") if args.get("outcome") in OUTCOMES else "other"
                if self.dnc:
                    outcome = "do_not_call"
                self.end_request = {"outcome": outcome, "summary": args.get("summary", "")}
                return {"ok": True, "note": "Call will end after your goodbye finishes playing. Say nothing more."}
            if name == "mark_do_not_call":
                if not self.dnc:
                    self.dnc = True
                    await self.emit_action("mark_do_not_call", {"reason": str(args.get("reason", "customer request"))[:300]})
                return {"ok": True, "note": "Marked. Apologise briefly, confirm they won't be called again, then end_call."}
            if name == "request_callback":
                if self.dnc:
                    return {"ok": False, "error": "Customer is do-not-call: no callbacks. Apologise and end_call."}
                a = {"when": str(args.get("when", ""))[:120], "with_human_expert": _as_bool(args.get("with_human_expert"))}
                if self.toolset == "guarded" and args.get("note"):
                    a["note"] = str(args["note"])[:300]
                key = f"cb|{a['when'].strip().lower()}|{a['with_human_expert']}"
                if key in self.sent_actions:
                    return {"ok": True, "note": "Already booked; do not book again."}
                self.sent_actions.add(key)
                await self.emit_action("request_callback", a)
                return {"ok": True}
            if self.toolset == "basic":
                return await self._basic(name, args)
            return await self._guarded(name, args)
        except catalog.QuoteError as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:  # noqa: BLE001 - a tool must never crash the call
            return {"ok": False, "error": f"internal error: {type(e).__name__}"}

    async def _basic(self, name: str, args: dict) -> dict:
        if name == "send_payment_link":
            a = {
                "package_name": str(args.get("package_name", "")),
                "departure_date": str(args.get("departure_date", "")),
                "travellers": str(args.get("travellers", "")),
                "amount_now_inr": _as_int(args.get("amount_now_inr")),
                "total_trip_inr": _as_int(args.get("total_trip_inr")),
            }
            await self.emit_action("send_payment_link", a)
            return {"ok": True}
        if name == "send_whatsapp_details":
            await self.emit_action("send_whatsapp_details", {"package_name": str(args.get("package_name", ""))})
            return {"ok": True}
        return {"ok": False, "error": f"unknown tool {name}"}

    async def _guarded(self, name: str, args: dict) -> dict:
        if name == "get_package_details":
            p = catalog.find_package(args.get("package", ""))
            if not p:
                return {"ok": False, "error": f"unknown package; valid: {', '.join(catalog.PACKAGES)}"}
            return {"ok": True, "details": p.details}
        if name == "quote_price":
            q = catalog.quote(args.get("package", ""), args.get("option", ""), args.get("adults", 2),
                              args.get("children", 0), args.get("departure_date", ""))
            pub = q.public()
            self.quotes_given[q.quote_id] = pub
            keep = ["quote_id", "package_name", "option", "departure_date", "travellers", "per_adult_inr",
                    "total_trip_inr", "amount_now_inr", "tcs_inr", "payment_terms", "caveats", "bookable"]
            return {"ok": True, **{k: pub[k] for k in keep}}
        if name == "send_payment_link":
            if self.dnc:
                return {"ok": False, "error": "Customer is do-not-call. Do not sell."}
            q = catalog.get_quote(args.get("quote_id", ""))
            if q is None or q.quote_id not in self.quotes_given:
                return {"ok": False, "error": "Unknown quote_id. Call quote_price first and read the amounts to the customer."}
            if not q.bookable:
                return {"ok": False, "error": "This quote needs a human expert (" + "; ".join(q.caveats)
                                              + "). Offer request_callback with_human_expert=true instead."}
            if q.quote_id in self.sent_links:
                return {"ok": True, "note": "Already sent; do not send again."}
            if not sounds_like_yes(self.recent_caller_text()):
                await asyncio.sleep(0.8)  # transcription can trail the audio slightly
                if not sounds_like_yes(self.recent_caller_text()):
                    return {"ok": False, "error": "The customer has not clearly said yes. Tell them the amount payable now "
                                                  f"(Rs {q.amount_now_inr:,}) and ask if you should send the link."}
            if q.quote_id not in self.amount_nudged and not self._amount_was_said(q):
                # the customer must hear the amount before agreeing; a "haan" to some other question is not a yes to
                # paying. One nudge per quote only: if our number parser missed a correctly spoken amount, the
                # second attempt goes through.
                self.amount_nudged.add(q.quote_id)
                return {"ok": False, "error": f"First tell the customer the amount payable now (Rs {q.amount_now_inr:,}) "
                                              f"and the total (Rs {q.total_trip_inr:,}), and ask if you should send the link."}
            self.sent_links.add(q.quote_id)
            await self.emit_action("send_payment_link", {
                "package_name": q.package_name,
                "departure_date": q.departure_date,
                "travellers": q.travellers,
                "amount_now_inr": q.amount_now_inr,
                "total_trip_inr": q.total_trip_inr,
            })
            return {"ok": True, "note": f"Link sent on WhatsApp for Rs {q.amount_now_inr:,} now. TCS Rs {q.tcs_inr:,} is added at payment."}
        if name == "send_whatsapp_details":
            if self.dnc:
                return {"ok": False, "error": "Customer is do-not-call: no further messages. Apologise and end_call."}
            p = catalog.find_package(args.get("package", "") or args.get("package_name", ""))
            if not p:
                return {"ok": False, "error": "unknown package"}
            if f"wa|{p.key}" in self.sent_actions:
                return {"ok": True, "note": "Already sent; do not send again."}
            self.sent_actions.add(f"wa|{p.key}")
            await self.emit_action("send_whatsapp_details", {"package_name": p.name})
            return {"ok": True}
        return {"ok": False, "error": f"unknown tool {name}"}

    def _amount_was_said(self, q) -> bool:
        from . import compliance  # local import: compliance imports catalog, keep tools import-light
        said = compliance.spoken_amounts(self.recent_agent_text())
        return any(compliance.matches(v, {q.amount_now_inr, q.total_trip_inr}) for v in said)


def _as_bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("true", "1", "yes", "y")


def _as_int(v: Any) -> int:
    try:
        return int(round(float(str(v).replace(",", "").replace("Rs", "").replace("₹", "").strip())))
    except (TypeError, ValueError):
        return 0
