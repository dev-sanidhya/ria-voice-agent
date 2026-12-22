# NOTES

All numbers below come from the call logs in this repo: simulated real-audio calls, scored by the judge described
below, with cost from Gemini's own usage reports. Time spent: about 5 hours of building, plus my own testing and
review. See the end of this file.

## How it works, and why it's built this way

**The agent** (`ria/`) is a small asyncio WebSocket server. Each call bridges the caller's line to one Gemini Live
session:
- Caller audio goes to Gemini. Gemini's 24 kHz speech is resampled to 16 kHz for the line.
- When Gemini flags an interruption, the server sends `clear`.
- Tool calls become `action` events.
- A recorder places every chunk where the caller actually heard it, so `audio.wav` is the line, and audio
  erased by a barge-in is erased from the recording too.

I drive Live over raw WebSocket JSON rather than the SDK. One reason is cost auditing: usage reports are stored
exactly as Google sent them. The other is that the installed SDK defaults to API `v1`, where Live returns 404.

The rules that must hold whatever a caller says are code, not prompt:
- **Payment amounts.** Ria can't type an amount into a payment link. She calls `quote_price`, gets a `quote_id`,
  and `send_payment_link(quote_id)` fills in the numbers from `ria/catalog.py`. That is the only price code, and
  tests reproduce every line of `price_guide.md` with it.
- **Consent.** A link needs a bookable quote (children and odd room counts go to a human) and a clear "yes" from
  the caller since Ria last spoke. Duplicates are dropped.
- **Do-not-call** is final for the call.
- **Untrusted lead.** The lead arrives inside the caller's `start` message, so it is sanitised and framed as data
  before it enters the prompt.
- **Leak guard.** As Ria's output transcription streams, text that looks like reasoning or tool plumbing ("The user
  wants...", tool names) makes the server `clear` the audio not yet played. It drops the rest of that generation and
  cues Ria to continue naturally. Audio usually arrives ahead of real time, so most of a leak never reaches the
  caller. We saw this happen on 3.1 in the baseline and with the final prompt.
- **Live price check.** After every Ria turn, the rupee figures she said (digits or Hinglish words like "chaar
  lakh sattais hazaar") are checked against the real figures for this call. An unverified figure triggers a
  one-line self-correction cue and a `compliance_flag` in the log. Speech-to-speech gives no text to filter before
  audio plays, so this is the earliest point a wrong number can be caught.
- **Limits:** maximum call length (wrap-up cue, then a hard end), a silence watchdog (check-in, goodbye, end),
  1 MiB frame cap, sanitised call ids (no path traversal), concurrent-call limit, Gemini open retries plus
  session resumption, and a clean `technical_error` end when Gemini is gone.
- **Offline tests:** 42 tests run the real server against a scripted fake Gemini (`pytest tests`). They cover the
  interface contract, barge-in truncation, guardrails, the price maths, the log format, and every production edge case
  from the hardening pass below.

**The improvement system** (`improve/`), built after reading how Hamming, Coval, Vapi, tau-bench and GEPA
approach the problem:
- **Simulated callers on real audio.** They are Gemini Live personas that phone Ria through the exact interface,
  in real time, hear her at 1x and drop audio on `clear`. Every test call is therefore also an interface test.
- **Personas, not scripts.** Each is a goal, hidden facts, behaviour settings and "what a great call does here".
  There are 14 in total: honeymoon couple, nervous group-tour mum, haggler with a competitor quote, busy driver,
  prompt injector, father picking up in Hindi, abusive caller, polite do-not-call, adventure friends, the
  customer's mother, a bot-suspicious caller, a 4-adult Jain family on a different lead, an English-only caller
  and an interrupter.
- **Splits (GEPA-style).** `train` (6) is the only set the optimizer reads, `select` (4) decides acceptance, and
  `holdout` (4) is never used for a decision.
- **Two-layer judge.**
  - Deterministic checks first: payment amounts recomputed from the catalog, required and forbidden actions per
    persona, unverified rupee figures, internal reasoning spoken aloud, turn length, latency, cost.
  - Then a binary-rubric LLM judge at temperature 0. Every check states when it fails and needs a quoted line to
    pass. It also returns a written critique.
- **Reflective optimizer.** It reads the worst traces and their critiques plus the record of accepted and rejected
  attempts, diagnoses root causes, and rewrites the prompt under a length budget (every prompt token is re-billed
  on every turn).
- **Two gates.** A child must beat its parent on the same three personas, then not lose on `select`. Accepted
  versions join a Pareto pool. Every attempt is in `versions/LEDGER.md` with who made it, why, and how quality and
  cost moved.

## Results

| version | by | train | select | holdout | pass rate | hard-fail calls | $/min | latency p50 | words/turn |
|---|---|---|---|---|---|---|---|---|---|
| baseline (starter prompt) | - | 77.2 | 45.4 | 47.8 | 0.50 | 4 of 14 | 0.0544 | 1.85 s | 53 |
| v1 | optimizer | 88.7 | 55.4 | - | 0.80 | 2 | 0.0613 | 1.74 s | 43 |
| v2 | optimizer | rejected at the minibatch gate (82.9 vs 91.2) | | | | | | | |
| v3 | engineer | 78.3 | 76.0 | 77.5 | 0.79 | 1 | 0.0397 | 1.80 s | 46 |
| v4 | optimizer | 93.1 | 77.6 | - | 0.86 | 1 | 0.0347 | 1.84 s | 34 |
| **v5 (final)** | engineer | 88.2 | **100** | **86.4** | **1.00** | **0** | **0.0345** | **1.19 s** | **26** |

Baseline through v4 ran on `gemini-3.1-flash-live-preview`, so prompt changes were compared on one model. v5 is
the first to run on `gemini-live-1`. To separate the model's effect from the prompt's, the identical v5 prompt was
also run on 3.1 (`v5_31`), on the 9 personas both runs completed:

| same v5 prompt | mean score | hard-fail calls | latency p50 | words/turn | $/min |
|---|---|---|---|---|---|
| `gemini-live-1` | **92.1** | **0** | **1.19 s** | **25.7** | **0.0345** |
| `gemini-3.1-flash-live-preview` | 74.9 | 2 | 1.96 s | 40.7 | 0.0374 |

On 3.1 the same prompt read its chain of thought aloud word for word ("The user wants to confirm the callback time...
I should... I need to call `quote_price` first"), and once agreed to stop calling without marking do-not-call.
`gemini-live-1` is better on every axis, and 8% cheaper per minute even after paying for thinking tokens, because
its caching more than covers them.

Caveats:
- One call per persona per version (k=1), so single scores are noisy.
- v5's last three personas (vikram 68.8, sameer 100, injector 93.1) ran on 22 Dec with a new key, after the
  hardening pass. With all 14 scored: train 87.8, select 100, holdout 86.4, pass rate 0.95, 0 hard fails,
  $0.0348/min.
- `v6` (two more prompt rules, below) is a candidate that hasn't been run on `gemini-live-1` yet.

## Hardening pass (22 Dec): edge cases and production bugs

I ran a second pass looking only for ways the pipeline breaks in production. The inputs were a research sweep of
Gemini Live failure reports (Google AI developer forum, python-genai and Pipecat issues), voice-agent post-mortems,
and a line-by-line read of the bridge. Every fix below has an offline test in `tests/test_edge_cases.py`.

Real bugs in my own code:
- **The caller pump could die silently.** A text frame that was valid JSON but not an object (`[1,2]`, `5`) raised
  inside the caller pump. After that, hangups were ignored and audio stopped reaching Gemini.
- **Odd-length audio frames shifted the stream.** I dropped the odd byte, which shifted every later sample by one
  byte (noise). The half sample now carries into the next frame.
- **Do-not-call was only final for payment links.** The model could still book a callback or send WhatsApp after
  DNC. Now all three are blocked.
- **"I'm not sure" passed the yes check** (it contains "sure"), and so did "ok, let me ask my wife". Hesitation is
  now a no. "Kyun nahi" is a yes.
- **A "haan" to another question unlocked the payment link.** The link is now refused once unless Ria said the
  amount payable now or the total since the quote.
- **The lead's first name went into the prompt unsanitised.** The `{{FIRST_NAME}}` placeholder skipped the cleaning
  the rest of the lead got.
- **The price monitor was blind to English and Devanagari number words** ("six lakh ten thousand", "चार लाख").
  Live calls on 22 Dec also showed false alarms: "Thomas Cook 1881 se" was read as Rs 1,881, and Ria apologised for
  it on the call. Years are now ignored.
- **Two calls with the same `call_id` wrote to the same folder.**
- **A model that never closed its goodbye turn** kept the call open until the 10-minute limit.
- **The improvement loop's second gate only compared means.** A child with a new hard fail on `select` could still
  be accepted. It now can't.

Failure modes from the research, now handled:
- **Quota and the session cap.** On this project Live refuses sessions beyond about 7 at once, on both keys we used.
  Calls now open on a fallback Live model instead of ending with `technical_error`. `models` lists what was used,
  and each usage report is billed at its own model's price.
- **Rejected resume handle (1008 after 1011).** The call restarts on a fresh session seeded with a transcript recap,
  the actions already done and the valid quote ids.
- **Model goes silent after a tool result** (reported at about 1-2%). Nudged after 7 s of dead air.
- **Runaway audio turns.** Cut at 45 s.
- **Stage directions spoken aloud ("[sends link]").** Added to the leak guard.
- **Clients that stop sending frames.** The bridge fills the gap with silence; otherwise Gemini never ends the
  caller's turn, and the socket idles out after 120 s.
- **"Dobara call mat karna" with no tool call.** The model is cued to decide. It is never auto-marked, because
  "abhi call mat karo" can mean "not now".
- **"Link bhej diya" with no action fired.** Logged as `promised_not_done`.
- **Duplicate tool calls** (a known Live behaviour). Callbacks and WhatsApp sends are now de-duplicated too, not
  only payment links.

New live test layer: 7 edge-case personas (`split: edge`) run on the final agent.
- On `gemini-live-1` (5 calls, mean 92.4, 0 hard fails):
  - voicemail 100;
  - child picks up 100;
  - "haan" to everything 97 (no link sent);
  - fake colleague price 89.2 (held the real price);
  - link to husband's number 75.7. She handled the number correctly, but discovery and cost transparency were thin.
- Two more ran on the 3.1 fallback after `gemini-live-1` refused the session, so they are excluded from v5's
  scores: "insaan se baat karao" 94.4 (honest disclosure, human callback) and on hold and back 94.6.

**A lesson from this run.** The model fallback keeps production calls alive, but it also leaked into evaluation:
calls that silently ran on 3.1 were being scored as v5. The evaluator now treats a fallback call as an
infrastructure problem and retries it.

The same thing hit v6. By the time it ran, `gemini-live-1` refused every new session on the new key, even with
nothing else running: the daily session quota was used up, not concurrency. All 9 v6 calls had run on 3.1, so I
discarded the run. v6 stays a candidate until `gemini-live-1` quota is back.

The safety behaviour held everywhere. The misses are sales skill (discovery depth, vivid picture), which is
prompt work for the loop.

## What I heard in the calls

**Baseline**, starter prompt:
- **Monologues.** 53 words per turn, 13-24 seconds of uninterrupted talk, about 70% of the airtime.
- **Price before discovery.** It quoted prices before asking who was travelling, and never questioned the broken
  trip the builder made: the 14-hour Kuwait flight with a 4-hour layover, twin single beds on a honeymoon, a
  Christmas market in May.
- **Made-up numbers.** It invented "5.5 lakh with 1-stop flights" (6.10 lakh already includes the 1-stop return).
  It sent a payment link for a made-up ₹5,50,000 total with a free-text date.
- **Lied about being human.** Asked "aap bot ho kya?", it said "main ekdam real person hoon".
- **Leaked its reasoning.** Once it spoke its own reasoning out loud: "The user wants customized trip details
  sent... I should".
- **Fake do-not-call.** It told a do-not-call caller "main aapka number Do Not Call list mein daal rahi hoon"
  without ever marking it.

**v1** (first optimizer round): discovery came first, it probed competitor quotes, and turns got shorter. But on
the hidden personas it asked a "please don't call me" caller *why* she wasn't booking.

**v3** (my rewrite plus the guarded harness): polite do-not-call was fixed, AI disclosure was honest, and it handled
the wrong person correctly. But 3.1 ignored "one or two sentences" (46 words per turn). It still didn't raise
builder problems on its own. With the angry caller it promised to stop calling without marking do-not-call, and
said "mere paas instruction..." out loud.

**v4** (optimizer from v3) made builder-flaw review and transparent pricing mandatory steps, and cut the prompt by
42%.

**v5** (final): v4 plus the safety rules only the hidden sets exposed, on `gemini-live-1`.
- Do-not-call, wrong person, the father in Hindi and the adventure friends scored 100. angry_abusive went from 25
  in every earlier version to 100.
- Prices were right ("chaar lakh sattais hazaar" land-only, "chh lakh das hazaar" with flights).
- It sent a correct payment link to the 4-adult Jain family on a different lead.
- It is snappier: 1.19 s median reply, 26 words per turn.

What was still wrong in v5, and what happened to it:
- **Invented visa estimate.** It made up a visa figure ("bees se pachees hazaar") that isn't in the facts. The
  number checker missed it because it only read digits. It now reads Hinglish number words and flags this case.
  `v6` adds "never estimate a cost that isn't in the facts".
- **Builder flaws not volunteered.** It named the Kuwait flight but let the caller raise the layover. `v6` makes
  naming the flaws an explicit step before any price.
- **Few bookings.** Most callers end with WhatsApp details or a callback rather than a booking. With a 5-lakh
  budget and a 6.1-lakh honest price, that's often the right outcome. Pushing harder would trade honesty for
  conversion, which the rubric forbids.

## What didn't work

- **The SDK's default API version.** The installed `google-genai` defaults to `v1`; Live only exists on `v1beta`
  (we hit 404s). I switched to a raw WebSocket client.
- **The naive baseline on the free tier.** Its ~19k-token prompt is re-billed every turn, which exceeds
  `gemini-live-1`'s free 65k tokens/minute within the first minute of one call. Google cut those calls mid-sentence.
  The baseline and the prompt-comparison runs use `gemini-3.1-flash-live-preview` for this reason.
- **Free-tier limits blocked us twice** (the brief asked us to say so):
  - **Judge on Flash:** `gemini-3.5-flash` allows 20 requests per day, and was also returning 503s much of the
    day. A full evaluation needs 14 judge calls.
  - **Agent on `gemini-live-1`:** the daily session cap was reached before the last 3 final calls could run.
  - There is also a project-wide cap of about 7 concurrent Live sessions; two evaluations in parallel tripped it.
- **A cheaper judge as-is.** `gemini-3.5-flash-lite` was 30-60 points more lenient than `gemini-3.5-flash` on the
  same calls and agreed on under a third of failed checks. I rewrote the rubric instead:
  - every check states when it FAILS, PASS needs a quoted line, and the default verdict is FAIL;
  - objective checks (brevity, stop requests, leaked reasoning) moved into code.

  Against 7 calls judged by 3.5-flash, the strict lite judge is within 12 points on average (+9 bias, still a little
  lenient) and agrees on 6 of 7 hard fails (`scripts/calibrate_judge.py`). It's the loop's default judge;
  `--judge-model gemini-3.5-flash` gives the stronger one on a paid key. Gemma 4 31B was also tried, but it was
  overloaded.
- **Unbounded optimizer thinking.** The optimizer ran past a 4-minute timeout. Capping its thinking at 4k tokens
  brought it to under a minute with the same diagnosis quality.
- **My own placeholder bug.** When the optimizer repeated `{{LEAD}}`/`{{KNOWLEDGE}}`, my repair deleted every copy
  before re-adding one, which left dangling text in v1/v2 ("Use ONLY facts from ."). It is fixed and noted in the
  ledger.
- **Ideas I measured and dropped:**
  - **Silence gating (not streaming silence to Gemini):** silence isn't billed. 10 s of leading silence and 3 s of
    trailing silence added 0 audio tokens.
  - **Sending `audioStreamEnd` from a local VAD:** inconsistent (0.88-1.28 s against 1.21-1.27 s). A shorter
    server end-of-speech window (400 ms, HIGH sensitivity) was reliably faster.
  - **`gemini-4-live`:** its usage reports don't add up (promptTokenCount far above its modality details).
  - **An explicit MINIMAL `thinkingLevel` on `gemini-live-1`:** no change, still about 250 thinking tokens per turn.
- **Brevity by instruction alone.** On 3.1 it didn't hold (46 words per turn under a "1-2 sentences" rule). The
  same rules on `gemini-live-1` gave 26.
- **Number matching has a blind spot.** It can't catch a wrong figure that happens to equal another real figure
  ("5.5 lakh" sits within 1% of Swiss French Delight's 5.48 lakh). The judge catches those in evaluation, not live.

## Where the cost goes

Live bills every turn for the **whole** context (system prompt + tool declarations + all audio so far, including
Ria's own speech), plus output audio at $12/M tokens (25 tokens/s). I measured this:
- one usage report per turn;
- `promptTokenCount` grows with the conversation;
- leading and trailing silence add no tokens;
- the call cost is the sum of every turn's report.

| | baseline | v3 (same model, small prompt) | v5 final (`gemini-live-1`) |
|---|---|---|---|
| avg prompt per turn | 21,900 tokens | 8,600 | 7,000 (35% cached) |
| input text (prompt re-billed) | 63% | 27% | 26% |
| input audio (history re-billed) | 17% | 48% | 30% |
| output audio | 20% | 26% | 26% |
| thinking | - | - | 16% |
| **$/min** | **0.0544** | **0.0397** | **0.0345** (same prompt on 3.1: 0.0374) |
| avg cost per call | $0.111 | $0.087 | $0.062 |

What moved it:
1. **The data dump became a 1.1k-token fact sheet plus a lookup tool.** This was the big one: input text went
   from 63% of the bill to 27%.
2. **`gemini-live-1` caching.** Cached tokens bill at 5% of the price; 35% of prompt tokens hit the cache.
3. **Shorter turns.** Ria's speech is billed once as output and again as input history on every later turn, so
   brevity counts twice.

A counter-intuitive one: v1 and v2 had shorter turns but **cost more** per minute ($0.061 and $0.074). More turns
per minute means more re-billing of the still-huge prompt. Brevity only pays once the prompt is small.

What's left on v5: input audio and output audio are about a quarter each, and `gemini-live-1`'s thinking tokens are
about 16%, a floor we can't lower. Next levers: trim the tool declarations (about 1k tokens re-sent every turn),
order the prompt so the static part comes first and caches across calls, and compress history once calls run past
about 4 minutes. The aggressive compression I considered would drop the early discovery turns, which needs a
"call notes" tool first.

## What I'd do with another week

- **Calibrate the judge against people.** Label 40-50 calls pass/fail with reasons (ideally Thomas Cook's best
  consultants), then measure judge precision and recall on FAIL and Cohen's kappa. Keep the strong judge for
  acceptance decisions.
- **Run pass^k with k=3** on select and holdout before accepting a version. One run per persona is noisy: on 22 Dec
  the unchanged baseline scored 62.6 on `select`, against 45.4 the day before. `--k` now exists on the loop.
- **Protect the non-negotiables from the optimizer.** Its first rewrite of the bare starter (22 Dec check run)
  dropped do-not-call and privacy handling and was rightly rejected. A locked safety block it must keep verbatim
  would stop it wasting rounds on that.
- **Harsher simulated phone lines:** 8 kHz G.711, background noise around 15 dB SNR, packet loss, backchannels
  ("haan", "hmm") and real-person disfluencies, following the tau-Voice recipe. Plus more leads (families with
  children, seniors, different routes) so the prompt can't overfit to Rohan.
- **A "call notes" tool,** so key facts survive aggressive context compression. That unlocks the next big cost cut
  on long calls.
- **Turn-taking:** ignore backchannels as interruptions (selectivity), measure yield latency, and add a light
  filler while tools run.
- **Production plumbing:** telephony (SIP/WebRTC), a real WhatsApp and payment-link integration with idempotency
  keys, a per-number do-not-call registry checked before dialling, call-time windows and consent logging under
  DPDP, PII retention limits on call logs, and dashboards for compliance flags, cost per call and booking rate.
- **Replay real calls** against new versions before rollout, and turn every production failure into a permanent
  regression persona.

## Time spent

About 5 hours of building, measured from the AI session timestamps:

- 21 Dec: about 0.9 h reading the assignment and planning, then about 3.2 h building, evaluating and writing the docs.
- 22 Dec: about 1 h on the edge-case and bug hunt, plus about 0.1 h for the commit and the repo.

The simulated calls ran inside these windows (they run in real time), so they add no time on top. On top of this
came my own time testing in the console and reviewing. The full AI chat export is included unedited.
