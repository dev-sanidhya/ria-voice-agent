# Version ledger

Every agent version, who made the change (optimizer = the automated loop, engineer = us), and how quality and cost moved.
Quality = mean judge score (0-100) on simulated real-audio calls; `train` personas feed the optimizer, `select` decides acceptance,
`holdout` is never used for decisions. Cost = total Gemini cost / total call minutes, from the API usage reports.

| version | parent | by | status | train | select | holdout | pass rate | hard-fail calls | $/min | latency p50 | words/turn | change |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline | - | baseline | accepted | 67.2 | 62.6 | - | 0.57 | 2 | 0.07247 | 1630 | 48.3 | starter_prompt.md verbatim. Harness appends the lead and the package information (all data files) because the prompt says they are 'below'. Basic tools: the four INTERFACE actions + end_call, free-form amounts. Evaluated |
| v1 | baseline | optimizer | rejected (select) | 70.2 | 55.3 | - | 0.57 | 3 | 0.07942 | 1565 | 34.1 | round 1: minibatch 70.2 vs parent 67.2 |

## Details

### baseline (baseline, accepted)
starter_prompt.md verbatim. Harness appends the lead and the package information (all data files) because the prompt says they are 'below'. Basic tools: the four INTERFACE actions + end_call, free-form amounts. Evaluated on gemini-3.1-flash-live-preview: on the free tier the baseline's ~19k-token prompt exceeds gemini-live-1's 65k tokens/minute limit within the first minute of a single call.

### v1 (optimizer, rejected (select))
round 1: minibatch 70.2 vs parent 67.2
- Added a strict constraint prohibiting output of internal reasoning, scratchpad, or thought processes.
- Enforced turn limits: maximum 1-2 short sentences and 1 question per turn, speaking numbers naturally in Hindi/Hinglish (e.g., 'chaar lakh saath hazaar').
- Explicitly instructed to state being an AI assistant if asked, and to say a brief goodbye before triggering end_call.
- Included required placeholders {{LEAD}} and {{KNOWLEDGE}} exactly once each, along with guidance on using tools (request_callback, send_whatsapp_details, send_payment_link, mark_do_not_call, end_call).
- (harness) placeholder repair: 1 extra {{KNOWLEDGE}} turned into references
Diagnosis that motivated it:
  - The model leaked its internal chain-of-thought instructions into the speech output during tool execution (spoke_internal_reasoning fail in sameer_busy).
  - Turns were too long and wordy in multiple interactions (brevity checks failed with ~50-80 words/turn), violating real-time voice conversation guidelines.
  - Lack of explicit instruction on speaking natural Hinglish numbers, handling voicemails immediately without pitching, and speaking a short goodbye before calling end_call.
