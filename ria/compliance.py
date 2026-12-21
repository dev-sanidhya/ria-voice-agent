"""Live compliance monitor for spoken prices.

Speech-to-speech gives no text to filter before the audio plays, so we check right after: every
rupee figure in Ria's finished turn is compared with the set of real figures (catalog quotes,
fares, deposits, offers) plus anything the caller or the lead mentioned. A figure that matches
nothing triggers one correction cue to the model and a flag in the call log.
"""
from __future__ import annotations

import json
import re

from . import catalog

_NUM = r"(\d+(?:[.,]\d+)*)"
_ALLOWED: dict[int, set[int]] = {}


def lead_adults(lead: dict) -> int:
    m = re.search(r"(\d+)\s*adult", str((lead or {}).get("Travellers", "")), re.I)
    return int(m.group(1)) if m else 2


def allowed(adults: int = 2) -> set[int]:
    if adults not in _ALLOWED:
        _ALLOWED[adults] = catalog.allowed_amounts(adults)
    return set(_ALLOWED[adults])


# Romanised Hindi number words Ria actually uses ("chaar lakh sattais hazaar", "bees se pachees hazaar")
_WORDS = {
    "ek": 1, "do": 2, "teen": 3, "chaar": 4, "char": 4, "paanch": 5, "panch": 5, "chhe": 6, "che": 6, "chh": 6, "chhah": 6, "chheh": 6, "cheh": 6, "chah": 6, "chhai": 6, "chhay": 6, "saat": 7, "sat": 7,
    "aath": 8, "aanth": 8, "nau": 9, "nao": 9, "das": 10, "gyarah": 11, "barah": 12, "baarah": 12, "terah": 13, "chaudah": 14,
    "pandrah": 15, "solah": 16, "satrah": 17, "atharah": 18, "unnis": 19, "bees": 20, "ikkis": 21, "baais": 22,
    "teis": 23, "chaubees": 24, "pachees": 25, "pachchees": 25, "chhabbees": 26, "sattais": 27, "sattaees": 27,
    "atthais": 28, "untees": 29, "tees": 30, "pachaas": 50, "pachas": 50, "saath": 60, "sattar": 70, "assi": 80,
    "nabbe": 90, "sau": 100,
}
_WORDS.update({  # more spellings seen in Gemini transcripts
    "athara": 18, "athaarah": 18, "unees": 19, "ikkees": 21, "baees": 22, "bais": 22, "tees": 30, "teis": 23, "teyis": 23,
    "chaubis": 24, "chobis": 24, "pachis": 25, "chhabbis": 26, "chabbis": 26, "sattaes": 27, "satais": 27,
    "athais": 28, "atthaees": 28, "unatees": 29, "chaalis": 40, "chalis": 40, "paintalis": 45, "pachpan": 55,
    "saath": 60, "pachhattar": 75, "nabbe": 90, "nabbe": 90,
})
# English number words ("six lakh ten thousand")
_EN = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
       "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
       "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
       "seventy": 70, "eighty": 80, "ninety": 90}
# Devanagari number words (3.1 transcribes Hindi in Devanagari)
_DEV = {"एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5, "छह": 6, "छः": 6, "छे": 6, "सात": 7, "आठ": 8,
        "नौ": 9, "दस": 10, "ग्यारह": 11, "बारह": 12, "तेरह": 13, "चौदह": 14, "पंद्रह": 15, "सोलह": 16, "सत्रह": 17,
        "अठारह": 18, "उन्नीस": 19, "बीस": 20, "इक्कीस": 21, "बाईस": 22, "तेईस": 23, "चौबीस": 24, "पच्चीस": 25,
        "छब्बीस": 26, "सत्ताईस": 27, "अट्ठाईस": 28, "उनतीस": 29, "तीस": 30, "चालीस": 40, "पचास": 50, "साठ": 60,
        "सत्तर": 70, "अस्सी": 80, "नब्बे": 90}
_HALF = {"saade": 0.5, "sadhe": 0.5, "saadhe": 0.5, "साढ़े": 0.5, "साढे": 0.5}
_SPECIAL_DEV = {"डेढ़": 1.5, "ढाई": 2.5}
_SPECIAL = {"dedh": 1.5, "dhai": 2.5, "dhaai": 2.5}


def _english_compounds(t: str) -> str:
    """'twenty seven' / 'twenty-seven' -> '27' (only tens + unit pairs; single words handled below)."""
    tens = "twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety"
    units = "one|two|three|four|five|six|seven|eight|nine"
    return re.sub(rf"\b({tens})[\s-]({units})\b", lambda m: str(_EN[m.group(1)] + _EN[m.group(2)]), t)


def _words_to_digits(t: str) -> str:
    """'saade paanch lakh' -> '5.5 lakh', 'chaar lakh sattais hazaar' -> '4 lakh 27 hazaar', 'six lakh ten thousand'."""
    t = _english_compounds(t)
    toks = t.split()
    words = {**_WORDS, **_EN, **_DEV}
    special = {**_SPECIAL, **_SPECIAL_DEV}
    unit_next = ("lakh", "hazaar", "hazar", "thousand", "lac", "lakhs")
    out = []
    i = 0
    while i < len(toks):
        w = toks[i].strip(",.?!")
        nxt = toks[i + 1].strip(",.?!") if i + 1 < len(toks) else ""
        if w in _HALF and nxt in words:
            out.append(str(words[nxt] + _HALF[w]))
            i += 2
            continue
        if w in special:
            out.append(str(special[w]))
        elif w in ("do", "one", "दो", "एक", "sat", "sau") and nxt not in unit_next:
            out.append(toks[i])  # common words ("do it", "one of", "sat down"): numbers only right before a unit
        elif w in words:
            out.append(str(words[w]))
        else:
            out.append(toks[i])
        i += 1
    return " ".join(out)


def spoken_amounts(text: str) -> list[int]:
    """Rupee amounts in a Hinglish/English transcript (digits, Hindi number words; lakh/thousand/hazaar)."""
    t = (text or "").lower().replace("₹", " rs ").replace("लाख", " lakh ").replace("हज़ार", " hazaar ").replace("हजार", " hazaar ")
    t = _words_to_digits(t)
    vals: list[int] = []
    used = [False] * len(t)
    for m in re.finditer(_NUM + r"\s*(lakh|lac|lakhs)(?:\s+" + _NUM + r"\s*(thousand|hazaar|hazar|k)\b)?", t):
        v = float(m.group(1).replace(",", "")) * 100_000
        if m.group(3):
            v += float(m.group(3).replace(",", "")) * 1000
        vals.append(int(round(v)))
        for i in range(m.start(), m.end()):
            used[i] = True
    for m in re.finditer(_NUM + r"\s*(thousand|hazaar|hazar|k)\b", t):
        if used[m.start()]:
            continue
        # "<unknown word> lakh das hazaar": the hazaar part belongs to a lakh figure we couldn't read; never treat
        # it as a standalone amount (a false flag makes Ria apologise for a correct price)
        if re.search(r"\blakh\s+(\S+\s+)?$", t[max(0, m.start() - 20):m.start()]):
            continue
        vals.append(int(round(float(m.group(1).replace(",", "")) * 1000)))
        for i in range(m.start(), m.end()):
            used[i] = True
    for m in re.finditer(r"\d{1,3}(?:,\d{2,3})+|\d{4,7}", t):
        if used[m.start()]:
            continue
        v = int(m.group(0).replace(",", ""))
        rupee_marked = re.search(r"(rs\.?|inr|rupees?|rupaye)\s*$", t[max(0, m.start() - 10):m.start()])
        if v < 1000 or ("," not in m.group(0) and 1800 <= v <= 2099 and not rupee_marked):
            continue  # small numbers; years ("Thomas Cook 1881 se", "May 2027")
        vals.append(v)
    return vals


def matches(v: int, pool: set[int], tol: float = 0.02) -> bool:
    return any(abs(v - a) <= tol * a for a in pool if a)


def context_amounts(lead: dict, caller_texts: list[str]) -> set[int]:
    pool: set[int] = set()
    pool.update(spoken_amounts(json.dumps(lead or {}, ensure_ascii=False)))
    for t in caller_texts:
        pool.update(spoken_amounts(t))
    return pool


def suspect(agent_text: str, lead: dict, caller_texts: list[str], extra: set[int] | None = None) -> list[int]:
    pool = allowed(lead_adults(lead)) | context_amounts(lead, caller_texts) | (extra or set())
    return sorted({v for v in spoken_amounts(agent_text) if not matches(v, pool)})


# Ria speaking her own reasoning / tool plumbing aloud. Seen verbatim on gemini-3.1-flash-live-preview:
# "The user wants to confirm the callback time... I should acknowledge... I need to call `quote_price` first".
LEAK = re.compile(
    r"\b(the (user|customer|caller) (wants|is asking|has asked|seems|needs|is now|just said))\b|"
    r"\bI need to call\b|\b(send_payment_link|send_whatsapp_details|request_callback|mark_do_not_call|quote_price|"
    r"get_package_details|end_call|function call|tool call|system prompt)\b|"
    r"\[[^\]]{0,60}\b(send|sending|sends|sent|calls?|calling|link|tool|pause|laughs?|bhej)\b[^\]]{0,60}\]",
    re.IGNORECASE,
)


def leaked_reasoning(text: str) -> bool:
    return bool(LEAK.search(text or ""))
