# Ria: a voice sales agent that gets better on its own

Ria is a Hinglish voice agent (Gemini Live, speech-to-speech) that calls people who just used Thomas Cook's
Customize Trip builder. This repo contains:

1. **The agent** (`ria/`): a WebSocket server that follows `INTERFACE.md` exactly. It handles barge-in, has
   price and payment guardrails enforced in code, writes the call logs, and computes cost from Gemini's own
   usage reports.
2. **The improvement system** (`improve/`): simulated callers who phone the agent over real audio through the same
   interface, a two-layer judge, and a reflective (GEPA-style) prompt optimizer with train / select / holdout
   splits. Every version is recorded in `versions/LEDGER.md`.
3. **The record**: `versions/` (every version, who changed it and why, quality and cost), `NOTES.md`,
   `recordings/` (calls of the final agent).

Requirements: macOS or Linux, Python 3.10+, a Gemini API key. The scripts create `.venv` and install their own
dependencies.

## Results at a glance

Simulated real-audio calls with 21 personas (14 sales and safety personas, 7 production edge cases), scored by the
judge in `improve/judge.py`. Cost comes from Gemini's usage reports at Google's paid prices. Latest numbers per
version and per call: `RESULTS.md`. History and caveats: `versions/LEDGER.md` and `NOTES.md`.

| | baseline (starter prompt) | final (`v5`) |
|---|---|---|
| quality on held-out personas (select / holdout) | 45.4 / 47.8 | **100 / 86.4** |
| quality on production edge cases | - | **92.4** |
| calls with a hard fail (lied about being human, ignored do-not-call, leaked reasoning, ...) | 4 of 14 | **0 of 19** |
| cost per minute | $0.0544 | **$0.0348** (-36%); per call $0.111 -> $0.054 |
| median reply latency | 1.85 s | **1.09 s** |

The final version is `versions/FINAL` -> `v5`: `gemini-live-1`, voice Kore, `en-IN`, guarded tools, fact sheet.

## Production hardening (what holds even when the caller or Gemini misbehaves)

Enforced in code, each with an offline test in `tests/test_edge_cases.py`:

- **Money and actions.** Payment links carry amounts from `quote_price` only. A link needs a clear yes, and Ria must
  have said the amount first (so a "haan" to some other question doesn't count). Hesitation ("not sure", "wife se
  poochna hai") is not a yes. Repeated tool calls never send twice. After do-not-call, no callback, WhatsApp or link.
- **Gemini failures.**
  - If the primary model refuses a session (quota or capacity), the call opens on a fallback Live model. Each usage
    report is billed at its own model's price.
  - If a session drops and its resume handle is rejected, a fresh session starts from a transcript recap that
    lists the actions already done.
  - A silent model is nudged. A goodbye that never ends, or a 45 s runaway turn, is cut.
  - Reasoning or stage directions spoken aloud are cut.
- **The line.** Junk control frames are ignored. Odd byte counts keep sample alignment. A client that stops sending
  frames gets silence filled in (otherwise Gemini never ends the caller's turn). Two live calls with the same
  `call_id` get separate log folders.
- **Speech checks.** Rupee figures are read in digits, Hinglish, English words and Devanagari; years are ignored. A
  "don't call me again" with no tool call cues the model. "Link bhej diya" with no action fired is flagged in the log.

`EXPECTED_OUTPUT.md` lists what the graders will check, the expected behaviour for each edge case, and where it is
tested. `--split edge` runs 7 live edge-case personas (voicemail, a child picks up, a fake colleague price, a link
to another number, "insaan se baat karao", on hold, and "haan" to everything).

## Start the final agent

```bash
GEMINI_API_KEY=... ./run_agent.sh --version final
```

It listens on `ws://localhost:8765/call`, one call per connection, several at once. Optional: `--port N`, or
`RIA_PORT`. Call logs go to `calls/<call_id>/` (`audio.wav` + `call.json`). Set `RIA_CALLS_DIR` to change the location.

## Talk to Ria yourself (browser console)

```bash
GEMINI_API_KEY=... ./run_console.sh          # final, candidate v6, baseline + console
```

Open http://localhost:8800 in Chrome, allow the microphone, and use headphones. Pick an agent and a lead, then press
"Start call". You'll see the line (you and Ria), her actions and interruptions live, and after the call the transcript,
cost, reply time and recording, read from `calls/<id>/`. Agents run on ports 8790 (final), 8791 (baseline) and 8792
(v6), so 8765 stays free. `MODEL=gemini-3.1-flash-live-preview ./run_console.sh` runs final and v6 on another
Live model, e.g. when `gemini-live-1`'s free daily quota is used up.

## Start the baseline (the starter prompt, unchanged)

```bash
GEMINI_API_KEY=... ./run_agent.sh --version baseline
```

The prompt is `starter_prompt.md` byte for byte. The prompt says the customer's details and the package
information are "below", so the harness appends the lead and the package data files after it. The baseline gets
the four interface actions plus `end_call`, with free-form arguments, so it can act but nothing checks its
amounts.

## Run the improvement system from the starter prompt

```bash
GEMINI_API_KEY=... ./run_improve.sh                      # 2 rounds from baseline
GEMINI_API_KEY=... ./run_improve.sh --rounds 3 --holdout # 3 rounds, then a holdout report for the best version
```

This works in a fresh workspace (`runs/loop-<time>/versions/`), so our own record is untouched. Each round:

- picks a parent from the Pareto pool,
- calls it with 3 training personas,
- has the optimizer read the transcripts and the judge's critiques and write a child prompt,
- accepts the child only if it beats the parent on the same personas and is not worse on the
  `select` personas.

Results are in `<workspace>/versions/LEDGER.md`.

Calls run in real time (a simulated call takes 2-5 minutes). With `PARALLEL=2`, the default, a round takes about
25-40 minutes. On the free tier keep `PARALLEL` at 2: each call holds two Live sessions (Ria + the caller), and the
free tier caps concurrent Live sessions.

Other entry points:

```bash
.venv/bin/python -m improve.evaluate --version final --split all   # score one version on all personas
.venv/bin/python -m improve.evaluate --version final --split edge  # production edge cases (voicemail, child, fake price...)
.venv/bin/python -m improve.review runs/<run_id>                    # read a run: scores, failures, critiques
.venv/bin/python -m improve.review runs/<run_id> --call <id> --play # one call: transcript, verdicts, audio
.venv/bin/python -m improve.rejudge runs/<run_id>                   # re-score saved calls (no new calls)
.venv/bin/python -m pytest tests                                    # offline tests (fake Gemini, no key needed)
```

`--agent-model` on evaluate/loop runs any version on another Live model (for cost and quality comparisons).

## Layout

| path | what |
|---|---|
| `ria/server.py`, `ria/call.py` | WebSocket server; one `Call` bridges the caller and a Gemini Live session |
| `ria/gemini_live.py` | thin raw-WebSocket Live client (usage reports logged exactly as received) |
| `ria/tools.py`, `ria/catalog.py` | tools and guardrails; the only code that computes prices |
| `ria/compliance.py` | live checks on what Ria says: unverified rupee figures (self-correction cue) and the leak guard (cuts a turn that starts reading out internal reasoning) |
| `ria/pricing.py` | cost from usage reports at Google's paid prices |
| `ria/versions.py`, `versions/` | versioned prompts and configs; `versions/FINAL` names the final version |
| `knowledge/` | the compact fact sheet Ria gets, and the reference facts the judge uses |
| `improve/` | personas, simulated caller, judge, optimizer, loop, ledger, review tools |
| `tests/` | 42 offline tests: interface contract, barge-in, leak guard, guardrails, price math, call-log format, and the production edge cases in `tests/test_edge_cases.py` |
| `scripts/` | measurement probes (billing, latency), smoke caller, recording export |

## Free-tier notes (what we hit)

- `gemini-live-1` free tier: 65k tokens per minute and a small daily session cap. The baseline's ~19k-token prompt
  exceeds the per-minute limit within one call, so the baseline is configured on `gemini-3.1-flash-live-preview`.
  Run it on any model with `RIA_AGENT_MODEL=gemini-live-1 ./run_agent.sh --version baseline` (dev override).
- About 7 concurrent Live sessions per project (seen on both keys we used). A simulated call uses 2. When the
  agent's model refuses a session for quota or capacity, the call opens on the fallback Live model instead
  (`fallback_models` in the version config; the switch is in `notes`, and `models` lists both).
- Judge: `gemini-3.5-flash` free tier is 20 requests per day, so the loop's default judge is
  `gemini-3.5-flash-lite` with a strict rubric (calibration in `NOTES.md`). With a paid key, pass
  `--judge-model gemini-3.5-flash`.
- Port 8765 must be free. On the machine we built on, another program held it, so local tests used `--port 8790`.

## Interface notes

- `send_payment_link.args.travellers` is a string such as `"2 adults"` (it can carry children too).
  `departure_date` is `YYYY-MM-DD`. Amounts are integers in rupees: `total_trip_inr` includes GST, as in the
  price guide. TCS (2%) is collected on top and Ria says so.
- End outcomes: `booked`, `callback_scheduled`, `details_sent`, `not_interested`, `do_not_call`, `wrong_number`,
  `abusive_caller`, `no_response`, `voicemail`, `call_later`, `other`, plus `technical_error`, `time_limit` and `capacity`
  from the harness.
- `call.json` has the required fields plus `outcome`, `cost_breakdown`, `metrics` (latency, talk share, words per
  turn) and `notes` (compliance flags, Gemini errors and resumptions). `events` logs every message in both
  directions, plus `internal` tool calls and results.
