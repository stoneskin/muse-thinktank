# Question Templates

> Why this exists: in real use, the biggest quality lever is not clever prompt
> wording — it is giving the panel a complete brief. A mediocre prompt with a
> full brief beats a "magic prompt" with a thin one. Steal the principle, not
> the spell.

## The four-part brief

Every question sent to the panel should carry these four parts:

1. **Decision** — what is being decided (go / no-go / revise)?
2. **Current state** — the facts on the ground right now.
3. **Constraints** — hard limits: stop levels, budgets, standing rules,
   deadlines that cannot be bent.
4. **Timeline** — when the decision must be made, and which upcoming events
   bound it.

Fill all four and even a plain prompt gets a good answer. Skip them and even
the best models start inventing.

## Universal assembly instructions

The operator appends these to every run (not yet automated in
`thinktank.py`) — the operator never has to remember them:

1. The panel restates the question in its own words and confirms understanding
   **before** answering.
2. Every conclusion is labeled **[verified data]** or **[inference]**.
3. If the two judges disagree, present the disagreement honestly —
   never fabricate consensus.

**Privacy rule:** redact before submitting. Use placeholders for anything
sensitive; never paste PII or verbatim private messages — panel context is
sent to external models.

## The templates

Each template = the four-part checklist + auto-fill sources + output
structure + an assembled example. Placeholders in `[BRACKETS]` are filled by
the operator from real data before the run.

### A. Pre-commit red team (deep tier)

Use before any hard-to-reverse action: opening exposure, signing, shipping.

- **Output structure:**
  1. Restate the plan to confirm understanding.
  2. The three most likely ways this loses money / goes wrong.
  3. Logical holes in the plan itself.
  4. If you were on the other side, how would you attack it?
  5. Verdict: go / revise / don't — with the single weakest link named.
- **Assembled example:** "Considering adding [SIZE] of [TICKER] at
  [ENTRY-ZONE] (current exposure [X]; stop [STOP]; catalyst: [EVENT] on
  [DATE]). Red team: find the three most likely ways this addition loses
  money."

### B. Time-sensitive signal deep-dive (deep tier)

Use when a trigger fires and a decision is due.

- **Auto-fill:** today's data snapshot, the plan file that defined the
  trigger, fresh news.
- **Output structure (six sections):** background → freshness →
  fundamentals (short/long) → technicals (short/long) → handling →
  risks.
- **Assembled example:** "Signal: [TICKER] closed at [PRICE] vs trigger
  [TRIGGER] (exposure [X]; plan says: [PLAN-LINE]). Decide: execute /
  wait / revise the plan."

### C. Periodic review (quick tier)

Use on a fixed cadence to calibrate the system, not the single decision.

- **Auto-fill:** the period's signal log, hit rate, execution deviations.
- **Output structure:**
  1. Top 3 holes in the current rules.
  2. Which standing rules were bent or violated (with instances).
  3. Concrete rule changes, specified down to exact trigger numbers.
  4. What to watch next period.
- **Assembled example:** "Review week of [DATE]: [N] signals, hit rate
  [X%], deviations: [LIST]. Find the rule holes."

### D. Design review (quick or deep, by stakes)

Use at key decision points in a project.

- **Auto-fill:** relevant design docs, repo state.
- **Output structure:**
  1. Restate the design intent.
  2. Attack: the three likeliest failure points.
  3. Is there a simpler approach that achieves the same?
  4. Verdict: pass / revise.
- **Assembled example:** "Decision: [ARCHITECTURE-CHOICE] for [PROJECT]
  (background: [D<n>]; constraints: [LIST]). Review."

### E. Offer / career decision (deep tier)

Use for job offers and negotiations.

- **Auto-fill:** offer terms, redacted (strip names and company-internal
  details); current compensation; market data.
- **Output structure:**
  1. Break down the offer: true value of base / bonus / equity.
  2. Market benchmark.
  3. Negotiation anchors and talking points.
  4. Risks (title regression, commute, scope).
  5. Verdict.
- **Assembled example:** "Offer: [ROLE] at [COMPANY-TYPE] — base [X],
  bonus [Y], equity [Z] (all redacted); current [CUR]; reply deadline
  [DATE]. Verdict: take / reject / negotiate, with anchors."

### F. Operator self-audit (deep tier)

Use periodically to find the operator's own systematic biases
(e.g. telling the user what they want to hear).

- **Auto-fill:** sampled reports and recommendations from the period,
  think-tank usage log.
- **Output structure:**
  1. Top 3 systematic biases, each with instances.
  2. What should have been flagged but wasn't; what was noise.
  3. Improvement list for next period.
- **Assembled example:** "Audit my [PERIOD] reports (sample [N]): find
  systematic biases, each with instances."


### G. Two-phase prescribe review (SOP-2, v0.10+)

Use for document/PR reviews where the panel must both find faults AND
prescribe fixes with data. Replaces single-pass "what's wrong" reviews.
Run as TWO separate thinktank calls (Phase 1, then Phase 2 with Phase 1
output as context). Do NOT merge into one prompt.

- **Auto-fill:** `tt/review_context.py` output (SOP-1); the document or PR diff.
- **Phase 1 — Diagnose (no fixes allowed):**
  ```
  List all substantive issues in [DOC/PR]. Number each issue.
  Each issue:
  - [#N] Issue: [one sentence]
  - Why it matters: [causal chain, max 3 sentences]
  - Severity: [blocking / major / minor]
  - Data status: [cite relevant context-data fields, or mark data missing]
  Do NOT suggest fixes. Diagnose only.
  ```
- **Phase 2 — Prescribe (separate call, Phase 1 output injected):**
  ```
  For each blocking and major issue from Phase 1, give a concrete fix.
  Each prescription:
  - For issue: [#N from Phase 1]
  - Fix: [executable steps]
  - Data basis: [MUST cite context-data first; external data needs reason + source]
  - Alternative: [one, if any]
  ```
- **Judge gate (both blocking AND major):** every blocking/major issue must
  have a prescription, else reject; prescriptions without "Data basis" are
  marked perfunctory. (Implemented in judge prompt, not just docs.)
- **Assembled example:**
  Call 1: "Diagnose [DOC] — list numbered issues with severity (context-data: [FILE]). No fixes."
  Call 2: "Prescribe fixes for blocking/major issues from Call 1 output. Cite context-data."

## Three cold truths

1. The think tank is an amplifier, not an oracle. When a score looks wrong,
   suspect the harness (token limits, prompt format, parsing) before the
   model.
2. The bottleneck is usually question quality + context completeness, not
   model count. `--context-data` injection beats adding models.
3. Spend budget on high-stakes and pre-commit reviews, not curiosity.
