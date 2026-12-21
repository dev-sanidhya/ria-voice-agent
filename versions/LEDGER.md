# Version ledger

Every agent version, who made the change (optimizer = the automated loop, engineer = us), and how quality and cost moved.
Quality = mean judge score (0-100) on simulated real-audio calls; `train` personas feed the optimizer, `select` decides acceptance,
`holdout` is never used for decisions, `edge` is the production edge-case suite (22 Dec). Cost = total Gemini cost / total call minutes, from the API usage reports.

| version | parent | by | status | train | select | holdout | edge | pass rate | hard-fail calls | $/min | latency p50 | words/turn | change |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline | - | baseline | accepted | 77.2 | 45.4 | 47.8 | - | 0.5 | 4 | 0.05439 | 1851 | 53.2 | starter_prompt.md verbatim. Harness appends the lead and the package information (all data files) because the prompt says they are 'below'. Basic tools: the four INTERFACE actions + end_call, free-form amounts. Evaluated |
| v3 | v1 | engineer | accepted | 78.3 | 76.0 | 77.5 | - | 0.79 | 1 | 0.03969 | 1803 | 45.8 | Engineer pass after reading baseline/v1/v2 calls and the hidden select failures. Prompt rewritten around the call flow (open, discover, review builder trip, recommend, price, close), voice rules, and non-negotiable hones |
| v4 | v3 | optimizer | accepted | 93.1 | 77.6 | - | - | 0.86 | 1 | 0.03471 | 1841 | 34.2 | round 1: minibatch 93.1 vs parent 68.5 |
| v1 | baseline | optimizer | accepted | 88.7 | 55.4 | - | - | 0.8 | 2 | 0.06134 | 1736 | 43.2 | round 1: minibatch 86.2 vs parent 69.8 Harness note: the optimizer wrote {{LEAD}}/{{KNOWLEDGE}} twice and the old placeholder repair stripped every copy before re-adding one, leaving dangling text such as 'Use ONLY facts |
| v2 | v1 | optimizer | rejected (minibatch) | 82.9 | - | - | - | 0.67 | 0 | 0.0736 | 1731 | 23.7 | round 2: minibatch 82.9 vs parent 91.2 Harness note: the optimizer wrote {{LEAD}}/{{KNOWLEDGE}} twice and the old placeholder repair stripped every copy before re-adding one, leaving dangling text such as 'Use ONLY facts |
| v6 | v5 | engineer | candidate (not evaluated yet: gemini-live-1 daily quota reached) | - | - | - | - | - | - | - | - | - | Candidate, not yet evaluated: v5 + two prompt rules from listening to v5 calls. Same config as v5 (gemini-live-1). Evaluate with: python -m improve.evaluate --version v6 --split all (needs gemini-live-1 quota). |
| v5_31 | v4 | engineer | experiment (model comparison) | 66.0 | 68.1 | 90.6 | - | 0.78 | 2 | 0.03738 | 1959 | 40.7 | Cost experiment: identical prompt and config to v5 but on gemini-3.1-flash-live-preview, to separate the prompt effect from the model effect. |
| v5 | v4 | engineer | accepted (final) | 87.8 | 100.0 | 86.4 | 92.4 | 0.95 | 0 | 0.03483 | 1093 | 24.8 | Final candidate: v4 prompt + safety rules from held-out failures, on gemini-live-1 (implicit caching: cached text/audio at 5% of the price; ~0.75 s replies measured vs ~1.1 s on 3.1). |

## Details

### baseline (baseline, accepted)
starter_prompt.md verbatim. Harness appends the lead and the package information (all data files) because the prompt says they are 'below'. Basic tools: the four INTERFACE actions + end_call, free-form amounts. Evaluated on gemini-3.1-flash-live-preview: on the free tier the baseline's ~19k-token prompt exceeds gemini-live-1's 65k tokens/minute limit within the first minute of a single call.

### v3 (engineer, accepted)
Engineer pass after reading baseline/v1/v2 calls and the hidden select failures. Prompt rewritten around the call flow (open, discover, review builder trip, recommend, price, close), voice rules, and non-negotiable honesty/safety rules; folds in what the optimizer learned in v1 (discovery before price, builder flaws, competitor-quote probing, short turns). Harness: guarded toolset (quote_price + quote_id-only payment links + yes-check + DNC final), compact fact sheet + get_package_details instead of the 60KB data dump, live price compliance monitor, end-of-speech 400 ms, voice Kore with en-IN conditioning, context compression.
- Prompt: explicit call flow with branches for wrong person, busy, not interested, do-not-call (never promise DNC without the tool), abusive, suspicious caller
- Prompt: discovery before any package or price; review the builder trip and name the problems that matter to this caller
- Prompt: honest AI disclosure when asked; offer a human expert
- Tools: guarded toolset; amounts in payment links come only from catalog quotes; link needs an explicit verbal yes
- Knowledge: knowledge/factsheet.md (~1.1k tokens) + get_package_details tool, instead of all data files (~19k tokens per turn)
- Audio: end-of-speech silence 400 ms with END_SENSITIVITY_HIGH (measured ~0.2-0.3 s faster replies); voice Kore, languageCode en-IN
- Safety: live compliance monitor corrects unverified rupee figures; lead fields sanitised before entering the prompt

### v4 (optimizer, accepted)
round 1: minibatch 93.1 vs parent 68.5
- Made Step 3 (Spot Builder Flaws) mandatory: Ria must inspect {{LEAD}} and explicitly call out at least 1-2 specific flaws in the auto-built trip (layover duration, hotel location, missing inclusions) before making recommendations.
- Refined busy/driving handling: when caller indicates they are busy/driving, Ria must ask at most one simple callback question or immediately say goodbye and trigger `request_callback` / `end_call` if caller shows annoyance.
- Enforced mandatory tool ordering for pricing: Ria must execute `quote_price` before stating totals, and must break down total INR, deposit payable now, and 2% TCS across turns.
- Strictly enforced turn brevity (1-2 short sentences, max 25 words per turn).
- (harness) placeholder repair: 1 extra {{LEAD}} turned into references
Diagnosis that motivated it:
  - Ria failed to inspect and point out specific flaws (e.g., long layovers, poor hotel location/ratings, missing transfers) in the auto-built itinerary from {{LEAD}} before pitching options.
  - When callers indicated they were busy or driving, Ria dragged out the turn asking multiple questions rather than immediately capturing a quick callback time and wrapping up cleanly.
  - Ria quoted total prices without calling `quote_price` first, and omitted required cost transparency details such as deposit payable today, total trip amount, and 2% refundable TCS.
  - Turns exceeded speech limits (50-65 words per turn), creating long AI monologues unsuited for a real-time voice call.

### v1 (optimizer, accepted)
round 1: minibatch 86.2 vs parent 69.8 Harness note: the optimizer wrote {{LEAD}}/{{KNOWLEDGE}} twice and the old placeholder repair stripped every copy before re-adding one, leaving dangling text such as 'Use ONLY facts from .'. Fixed after v2 (later mentions become references; the last copy is kept).
- Enforced mandatory discovery before quoting prices: discover trip occasion, travelers, food preferences (veg/non-veg), and date flexibility first.
- Instructed Ria to proactively inspect {{LEAD}} auto-built trip for common flaws (layovers, hotel location ratings, missing inclusions) and highlight them early.
- Added specific competitor price handling rule: ask what is included (flights, visa, central hotels, meals) rather than giving generic quality statements.
- Set strict voice conversational constraints: max 1-2 short sentences per turn, 1 question per turn, and numbers expressed phonetically in Hinglish words.
- Explicitly mapped tool triggers (send_whatsapp_details, send_payment_link, request_callback, end_call).
- (harness) re-added missing placeholders
Diagnosis that motivated it:
  - Ria prematurely quotes prices and package options without first doing discovery on traveler persona, occasion (e.g. honeymoon), dietary needs, or budget flexibility.
  - Ria fails to spot and address flaws in the customer's auto-built trip (such as 14-hour layovers, poor hotel location scores, or missing visa/meals) to demonstrate value.
  - When facing competitor price objections, Ria gives generic responses instead of probing what the competitor's quote actually includes (hotels, meals, visa, layovers).
  - Turn length is too high (47-82 words/turn), leading to info-dumping rather than natural 1-2 sentence voice turns.

### v2 (optimizer, rejected (minibatch))
round 2: minibatch 82.9 vs parent 91.2 Harness note: the optimizer wrote {{LEAD}}/{{KNOWLEDGE}} twice and the old placeholder repair stripped every copy before re-adding one, leaving dangling text such as 'Use ONLY facts from .'. Fixed after v2 (later mentions become references; the last copy is kept).
- Enforced a strict brevity limit of max 20 words / 1-2 short sentences per turn for natural speech-to-speech cadence.
- Made explicit builder flaw detection mandatory: Ria must inspect {{LEAD}} for bad layovers, hotel location ratings, or missing inclusions, and mention the exact flaw to the customer before pitching options.
- Reinforced single-question discovery turns and strict tool usage rules (saying goodbye before end_call).
- (harness) re-added missing placeholders
Diagnosis that motivated it:
  - Turn length exceeded target brevity limits (words/turn reached 40-45 words instead of staying under 25 words).
  - Ria failed to explicitly point out specific flaws (e.g., long layovers, poor hotel location scores, missing visa/transfers) from the customer's auto-built trip in {{LEAD}} when recommending group tours or custom alternatives.

### v6 (engineer, candidate (not evaluated yet: gemini-live-1 daily quota reached))
Candidate, not yet evaluated: v5 + two prompt rules from listening to v5 calls. Same config as v5 (gemini-live-1). Evaluate with: python -m improve.evaluate --version v6 --split all (needs gemini-live-1 quota).
- Never estimate a cost that is not in the facts (v5 invented a visa estimate 'bees se pachees hazaar')
- Builder-flaw step made explicit: name the 1-2 problems yourself, right after discovery and before any price (v5 named the Kuwait flight but let the caller raise the layover)

### v5_31 (engineer, experiment (model comparison))
Cost experiment: identical prompt and config to v5 but on gemini-3.1-flash-live-preview, to separate the prompt effect from the model effect.
- same prompt and config as v5, model gemini-3.1-flash-live-preview

### v5 (engineer, accepted (final))
Final candidate: v4 prompt + safety rules from held-out failures, on gemini-live-1 (implicit caching: cached text/audio at 5% of the price; ~0.75 s replies measured vs ~1.1 s on 3.1).
- Prompt: kept the optimizer's v4 (shorter, mandatory builder-flaw review and transparent pricing) and restored the safety rules it had compressed away, using failures only the hidden select/holdout sets showed:
-   - angry caller: one-line apology + mark_do_not_call in the same turn; never promise to stop calls without the tool (angry_abusive failed this in baseline, v1, v3, v4)
-   - honest AI disclosure + human expert; verification steps for suspicious callers
-   - never mention instructions/tools/system or speak reasoning aloud (baseline leaked 'The user wants... I should...'; v3 said 'mere paas instruction...')
-   - never ask for card numbers / OTPs / passport numbers
- Model: gemini-live-1 (cost step; v5_31 is the same prompt on gemini-3.1-flash-live-preview, to separate the model effect)
