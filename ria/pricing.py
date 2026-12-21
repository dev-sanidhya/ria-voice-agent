"""Cost from Gemini's own usage reports at Google's published paid prices.

Prices: USD per 1M tokens, Standard (paid) tier, from https://aistudio.google.com/docs/pricing
(checked 21 Dec 2026). Thinking tokens are billed at the text-output rate.

How Live bills (measured with scripts/probe_billing.py, see NOTES.md):
- one usageMetadata arrives per model turn and covers that turn only;
- promptTokenCount is the WHOLE context at that turn (system prompt + history), so the
  call cost is the SUM over turns, and a long system prompt is paid again every turn;
- leading/trailing silence adds no audio tokens (only detected speech is billed);
- gemini-live-1 reports cachedContentTokenCount + cacheTokensDetails and bills that part at
  the cached rate; other Live models have no cache price, so cached tokens bill at full rate.
"""
from __future__ import annotations

PRICES = {
    "gemini-live-1": {
        "in": {"TEXT": 0.75, "AUDIO": 3.00, "IMAGE": 1.00, "VIDEO": 1.00},
        "cached": {"TEXT": 0.0375, "AUDIO": 0.15, "IMAGE": 0.05, "VIDEO": 0.05},
        "out": {"TEXT": 4.50, "AUDIO": 12.00},
    },
    "gemini-3.1-flash-live-preview": {
        "in": {"TEXT": 0.75, "AUDIO": 3.00, "IMAGE": 1.00, "VIDEO": 1.00},
        "cached": None,
        "out": {"TEXT": 4.50, "AUDIO": 12.00},
    },
    "gemini-4-live": {
        "in": {"TEXT": 0.75, "AUDIO": 3.00, "IMAGE": 1.00, "VIDEO": 1.00},
        "cached": None,
        "out": {"TEXT": 4.50, "AUDIO": 12.00},
    },
    "gemini-2.5-flash-native-audio-preview-12-2025": {
        "in": {"TEXT": 0.50, "AUDIO": 3.00, "IMAGE": 3.00, "VIDEO": 3.00},
        "cached": None,
        "out": {"TEXT": 2.00, "AUDIO": 12.00},
    },
}


def _details(lst) -> dict:
    out: dict = {}
    for d in lst or []:
        out[d.get("modality", "TEXT")] = out.get(d.get("modality", "TEXT"), 0) + int(d.get("tokenCount", 0) or 0)
    return out


def cost_of_report(model: str, u: dict) -> dict:
    """Cost of ONE raw usageMetadata dict (camelCase, exactly as Google sent it)."""
    p = PRICES.get(model)
    if p is None:
        raise KeyError(f"no price for model {model}")
    prompt_total = int(u.get("promptTokenCount", 0) or 0)
    prompt = _details(u.get("promptTokensDetails"))
    cached = _details(u.get("cacheTokensDetails"))
    cached_total = int(u.get("cachedContentTokenCount", 0) or 0)
    if cached_total and not cached:
        cached = {"TEXT": cached_total}
    # prompt tokens not covered by the modality breakdown: bill at text rate (conservative)
    unexplained = max(0, prompt_total - sum(prompt.values()))
    if unexplained:
        prompt["TEXT"] = prompt.get("TEXT", 0) + unexplained
    tool_prompt = int(u.get("toolUsePromptTokenCount", 0) or 0)
    resp = _details(u.get("responseTokensDetails"))
    resp_total = int(u.get("responseTokenCount", 0) or 0)
    if resp_total > sum(resp.values()):
        resp["TEXT"] = resp.get("TEXT", 0) + resp_total - sum(resp.values())
    thoughts = int(u.get("thoughtsTokenCount", 0) or 0)

    lines: dict[str, float] = {}
    for mod, n in prompt.items():
        c = min(cached.get(mod, 0), n) if p["cached"] else 0
        lines[f"input_{mod.lower()}"] = lines.get(f"input_{mod.lower()}", 0.0) + (n - c) * p["in"].get(mod, p["in"]["TEXT"]) / 1e6
        if c:
            lines[f"cached_{mod.lower()}"] = lines.get(f"cached_{mod.lower()}", 0.0) + c * p["cached"].get(mod, p["cached"]["TEXT"]) / 1e6
    if tool_prompt:
        lines["input_tool_use"] = tool_prompt * p["in"]["TEXT"] / 1e6
    for mod, n in resp.items():
        lines[f"output_{mod.lower()}"] = lines.get(f"output_{mod.lower()}", 0.0) + n * p["out"].get(mod, p["out"]["TEXT"]) / 1e6
    if thoughts:
        lines["output_thoughts"] = thoughts * p["out"]["TEXT"] / 1e6
    return lines


def cost_of_call(model: str | list[str], reports: list[dict]) -> dict:
    """`model` is one model for every report, or a list with the model of each report (a call that fell back to
    another Live model mid-way bills each report at its own model's prices)."""
    models = model if isinstance(model, list) else [model] * len(reports)
    total: dict[str, float] = {}
    tokens = {"prompt": 0, "cached": 0, "response": 0, "thoughts": 0}
    for m, u in zip(models, reports):
        for k, v in cost_of_report(m, u).items():
            total[k] = total.get(k, 0.0) + v
        tokens["prompt"] += int(u.get("promptTokenCount", 0) or 0)
        tokens["cached"] += int(u.get("cachedContentTokenCount", 0) or 0)
        tokens["response"] += int(u.get("responseTokenCount", 0) or 0)
        tokens["thoughts"] += int(u.get("thoughtsTokenCount", 0) or 0)
    usd = sum(total.values())
    return {
        "cost_usd": round(usd, 6),
        "breakdown_usd": {k: round(v, 6) for k, v in sorted(total.items(), key=lambda kv: -kv[1])},
        "tokens": tokens,
        "reports": len(reports),
        "price_source": "https://aistudio.google.com/docs/pricing (Standard paid tier, checked 2026-12-21)",
    }
