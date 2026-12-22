# Plan.md - Ria FDE take-home (context file for future sessions)

## What this is
Forward Deployed Engineer take-home: build "Ria", a Hinglish Gemini Live speech-to-speech sales agent for a Thomas Cook
practice scenario, plus a system that improves her and proves it, then make her cheap, then production-safe.
Brief: BRIEF.md. Fixed contract: INTERFACE.md (ws://localhost:8765/call, PCM16 16 kHz, start/hangup/clear/action/end,
calls/<id>/audio.wav + call.json with unchanged usage reports). 48 h window, ~6 h expected.

## State (21 Dec 2026, end of first build session)
- Built and tested: agent (ria/), improvement system (improve/), 22 offline tests, run_agent.sh / run_improve.sh,
  README.md, NOTES.md, versions/LEDGER.md, recordings/ (8 final + 3 baseline calls).
- versions/FINAL = v5 (gemini-live-1). Ledger: baseline -> v1 (optimizer, accepted) -> v2 (optimizer, rejected) ->
  v3 (engineer) -> v4 (optimizer, accepted) -> v5 (engineer, final) ; v5_31 = model experiment ; v6 = candidate.
- Headline: held-out quality 45/48 -> 100/86, hard-fail calls 4/14 -> 0/11, $/min 0.0544 -> 0.0345 (-37%),
  latency p50 1.85 s -> 1.19 s.
- 22 Dec: committed as dev-sanidhya on main in 10 small commits (no remote yet). Chat exported via the app's Export
  to ~/Downloads/session-export-1797884089207.zip. Pushed to private repo github.com/dev-sanidhya/ria-voice-agent (main). Next: share access with the recruiter or send a zip.

## Architecture
- ria/: raw-WebSocket Gemini Live client; Call bridge (barge-in -> clear, line-aligned recorder, opening cue, silence
  watchdog, max duration, resumption); tools with guardrails in code (quote_id-only payment links, verbal-yes check,
  DNC final, no duplicates); catalog = only price math; compliance (live rupee-figure check incl. Hinglish number
  words + leak guard that cuts spoken reasoning); pricing from usage reports; versions (prompt template + config).
- improve/: personas.yaml (14: train 6 / select 4 / holdout 4), caller.py (Gemini Live persona over the real
  interface, real time), judge.py (deterministic + strict binary rubric, default gemini-3.5-flash-lite, calibrated vs
  3.5-flash), optimizer.py (GEPA-style reflection, thinking capped), loop.py (minibatch gate + select gate + Pareto
  pool, skips rounds if the optimizer is unavailable), ledger/evaluate/review/rejudge.

## Key measured facts
- google-genai 3.12 defaults to API v1 -> Live 404; Live works on v1beta. We use raw WS.
- One usageMetadata per turn; promptTokenCount = whole context (re-billed every turn); silence not billed; Ria's own
  past speech is re-billed as input audio.
- live-1: implicit caching (~35% of prompt tokens cached), ~250 thinking tokens/turn (MINIMAL makes no difference).
- 3.1 flash live sometimes speaks its chain of thought aloud (baseline and v5_31) -> leak guard + model choice.
- Free tier: live-1 65k TPM + daily session cap (hit today); ~7 concurrent Live sessions per project; gemini-3.5-flash
  20 requests/day and frequent 503s. Port 8765 on Sanidhya's Mac is held by another program (recv.py).

## Manual testing (added 21 Dec, 15:10 IST)
- run_console.sh + console/index.html + scripts/console_server.py: browser mic client over the real interface (16 kHz
  AudioContext, 20 ms frames, clear handling), live actions, post-call transcript/cost/recording. Ports 8790/8791/8792,
  console 8800 (localhost only; serves only console/ and calls/<id>/call.json|audio.wav).
- Running now via the Browser pane config "ria-console-3.1" (final + v6 on 3.1 because gemini-live-1 is over quota).
- Free-tier daily quotas reset at midnight Pacific = 13:30 IST. gemini-live-1 back on 22 Dec 13:30 IST.
- Fixed a compliance false positive ("chah lakh das hazaar" read as Rs 10,000 -> needless apology); 23 tests pass.

## Hardening pass (22 Dec 2026, new paid key)
- Research sweep (Gemini Live forum/GitHub issues, Pipecat/LiveKit, voice-agent post-mortems) + line-by-line audit.
- Fixed: caller pump died on non-object JSON; odd-byte frames shifted samples; DNC only blocked payment links (now
  callbacks/WhatsApp too); "not sure"/"ask my wife" counted as yes; "haan" to another question unlocked the link (now
  Ria must have said the amount, one nudge per quote); FIRST_NAME unsanitised; price monitor blind to English and
  Devanagari number words, false flag on years ("1881"); duplicate call_id overwrote logs; un-closed goodbye hung the
  call; loop gate 2 ignored new hard fails.
- Added: Live model fallback on quota/capacity (live-1 -> 3.1 -> 2.5 native audio; per-report billing by model;
  `models` lists all), fresh-session restart from transcript recap when resume fails, stall nudge (7 s), runaway turn
  cut (45 s), silence keepalive for quiet clients, DNC-phrase cue, promised-but-not-done log note, stage-direction leak
  detection, `voicemail` outcome, loop `--k` and `--gate-splits select,edge`, sim-caller model fallback, ledger `edge`
  column. 42 offline tests (tests/test_edge_cases.py).
- New `edge` persona split (7): voicemail_box, yes_to_everything, other_number, fake_colleague_price, human_please,
  hold_and_return, minor_pickup. v5 on edge: mean 93.0, 0 hard fails. v5 now fully scored (21 personas): train 87.8,
  select 100, holdout 86.4, edge 93.0, pass 0.95, 0 hard fails, $0.0349/min.
- Capacity: this key also refuses Live sessions beyond a handful at once ("exceeded your current quota"); fallback
  verified live (live-1 refused -> call ran on 3.1).
- EXPECTED_OUTPUT.md: what graders check, expected call.json, quality bar, edge-case matrix, families for new cases.
- Console running via Browser pane config "ria-console", http://localhost:8800. Until the live-1 quota resets
  (22 Dec 13:30 IST) final and v6 calls fall back to 3.1 automatically; the review panel shows the real model.
- Evaluation purity: evaluate.py now treats a fallback-model call as infra (retry), and v5's two 3.1 edge calls are
  excluded (edge 92.4 over 5 live-1 calls). v6 eval was discarded (all calls ran on 3.1); still a candidate.
- Loop verified on the new key: 1 round from baseline (runs/loop-20261222-010637): optimizer gemini-3.5-flash wrote
  v1, minibatch 70.2 vs 67.2 (pass), select 55.3 vs 62.6 with 2 new hard fails (rejected). Same baseline scored 62.6
  on select today vs 45.4 on 21 Dec: k=1 noise is large.

## Self-improving layer: what is left (22 Dec)
1. Noise: k=1 per persona. `--k 2` now exists (doubles cost and time). Gates should use it for real decisions.
2. Optimizer rewrites from the bare starter drop safety rules (v1 today: DNC ignored, privacy leak). Idea: a
   protected "non-negotiables" block the optimizer must keep verbatim.
3. Cached results are not invalidated when harness/judge code changes (matters only in the repo's versions/, not
   in run_improve.sh's fresh workspace).
4. Edge split not in the gates by default (cost); `--gate-splits select,edge` turns it on.
5. Baseline is on 3.1 (free-tier TPM reason) where reasoning leaks dominate early rounds.
6. Quota: gemini-live-1 daily session cap on this key; evaluations need it, fallback calls are now rejected as infra.

## Next steps
1. Sanidhya tests: ./run_agent.sh --version final (free port 8765 first), listen to recordings/, run
   ./run_improve.sh for a round, read NOTES.md, give feedback.
2. After gemini-live-1 quota resets (22 Dec 13:30 IST): evaluate v6 (--split all), promote to FINAL if it beats
   v5; rerun v5 human_please + hold_and_return on live-1. Check the key's tier/limits in AI Studio.
3. Confirm git account -> commit in small steps -> create repo (private?) -> push. Export chat (note: this session's
   start contains personal profile/NDA context from the memory pull).
