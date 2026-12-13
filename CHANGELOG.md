# Changelog

All notable changes to muse-thinktank are recorded here, matching the
[GitHub Releases](https://github.com/stoneskin/muse-thinktank/releases).
Design rationale lives in [docs/design.md](docs/design.md).

## [Unreleased]

- **Fail-closed monthly-QA fixes (PR #43, 2026-11-28 incident)**: health-check ladder 50→500→5000 tokens (gpt-5 starved at 50); panel timeout gets one retry at 2x in a second executor (estimate worst time now 5x+120); same-tier backup pool (`backup_pool()` + TIER_ORDER); `TOKEN_FLOORS` reasoning families 16000 (superseded by the 25000 floor below); `deepseek/deepseek-v4-pro` KNOWN_PRICES 0.89/1.5069.
- **Reasoning timeout fixes (A+B+C, same incident line, same PR)**:
  - **A — root cause**: reasoning effort pinned at each model's OpenRouter default, verified live 2026-11-28 (gpt-5 medium, grok-4.7 high, gemini-3.1-pro-preview medium, deepseek-v4-pro high — medium is invalid for deepseek, never sent; minimax-m3 has no effort support). Effort is never lowered to save money; a failed run wastes the whole call. Reasoning is capped explicitly via `reasoning.max_tokens`, sized so 5000 tokens remain for the visible answer; total completion cap for reasoning families raised to 25000 (OpenAI recommends reserving >=25k). Where a transport rejects `reasoning.max_tokens`, the call degrades step by step (full → effort-only → none) and logs each step. Live probe finding: deepseek's provider route rejects effort + max_tokens *together* (HTTP 400 "Only one of reasoning.effort and reasoning.max_tokens can be specified"), so deepseek starts at effort-only — no wasted 400 + retry per panel call. Per-panel instrumentation in the runlog and summary: send/first-byte/last-chunk timestamps, reasoning/visible tokens, finish_reason, error_type, and the effort + caps actually sent.
  - Fixed a live-probe bug in the instrumentation itself: `add_panel`/`add_backup` re-derived effort from `reasoning_sent`, but phase entries carry the flattened keys from `panel_entry_instrumentation` — every streamed panel recorded effort=None (deepseek showed None after an effort-only retry that had actually sent effort=high). Both now prefer the flattened keys, with `reasoning_sent` as fallback; the runlog test now uses the real phase-entry shape so this cannot regress silently.
  - **B — fault tolerance**: soft deadline 240s with quorum >=2 — if at least 2 panels return by then, the run proceeds to judge/synth and records the excluded panel in the verdict metadata. On timeout or `finish_reason=length`, the slot is filled once from the same-tier backup pool — never a same-model re-run on a length failure. The 2x-timeout retry now applies only to panels that were streaming productively when they hit the deadline. Per-model timeout tuning awaits A's instrumentation data (no invented P95s).
  - **C — streaming + shorter output**: panel calls stream (`stream:true`, usage included) with three separate deadlines — TTFT 120s, idle-between-chunks 60s, total backstop = panel timeout. Panel answers are compact structured (verdict + key claims with excerpt citations + confidence); verbosity low is sent only where the model supports it (gpt-5 family). Only the synth writes the long-form verdict.
  - Fixed a latent v0.19 bug: a successful 2x retry stored `run_one`'s `(idx, model, result)` tuple in `retry_results` but read it back as a result dict (`r["cost"]`) — it would have crashed with TypeError. `_normalize_retry_result` handles both shapes.

- **Grok effort medium (2026-11-28, Stone)**: grok-4.7 pinned to medium instead of its OpenRouter default high — high is too slow sometimes (330s timeouts in the 11/26 and 11/28 monthly-QA runs). A completion decision, not a cost decision; the "never lowered to save money" rule stands.
  - Consequence: with the 25000 floors, the monthly self-QA re-run worst-case estimates rise above the $2 budget (verified with the estimator: Q1 $2.1293, Q2 $2.1250, vs $1.5081/$1.5038 before). The re-run needs a fresh go-ahead after this PR merges.

## [v0.19.0] - 2026-11-08

- **Default `--max-tokens` 10000, per-family floors removed**: the 800 default was what starved reasoning models, not the absence of a floor table. `TOKEN_FLOORS` is now an exceptions-only table (empty); add an entry only when a model is measured to need more than 10000. Synth keeps its 4000 floor.
- **Cheap tier upgraded to three flash models** (2026-11-07 eval, 30 questions, $0.2390): minimax-m3.1-flash (capability 1.000), deepseek-v4.1-flash-1017 (0.967), z-ai-glm-5.3-flash (0.950); judge stays gpt-5-mini. All three are cheaper per token and higher-scored than the outgoing v3.2/maverick pair.
- **Fix: `--free-only` crashed before the estimate**: `free_ids()` referenced undefined `dt` and `CATALOG`; both are now defined, with `TestFreeIds` regression tests (fresh cache, live fetch, stale fallback).

## [v0.16.0] - 2026-10-21

- **Harness stability** (incident: 2026-10-21 red-team run shipped with 1/3 critics usable and a truncated winning draft, neither declared in the report):
  - `chat_json_repair`: judge / critic / adjudicator outputs that fail their JSON contract get exactly one repair retry with the failure reason fed back; empty or errored first replies get one plain retry. The second call runs at double the token cap (reasoning models starved by the cap were returning empty). Two failures and the role is out — same circuit-breaker rule as panel members.
  - Critic substitution: failed red-team critics are replaced from the backup pool before the phase accepts a degraded panel. When `--backup-models` is omitted, the pool is auto-derived from `--capability-scores` (top-scored models outside panel/judge).
  - Truncation gate: if the judge's winning answer was truncated, confidence is capped at medium and the fact is stated in the report.
  - Completeness header: every run prints a `completeness:` line (panel x/y · judge state · winner intact/truncated; red-team reports add critics x/y, repairs, substitutes, adjudicator state). Degradation is declared in the deliverable, not just in stderr logs.
  - `scripts/test_stability.py`: offline fault-injection regression tests pinning these five failure shapes (contract failure, substitution, fail-closed, truncation gate, empty-first-reply).

## [v0.9.0] - 2026-10-13

- **Chunked PR review** (§15): 4-step pipeline for large diffs — skeleton extraction → chunk → review → consistency check. "Skeleton resident, details on demand" (mimics human reviewers). Auto-triggers when diff > 2× `--chunk-tokens`.
- `tt/skeleton.py`: deterministic extraction of function/class/import changes (no model call).
- `tt/chunker.py`: split diff by file into ~3k-token chunks.

## [v0.8.0] - 2026-10-13

- Map-reduce diff chunking (`--chunk-tokens`, default 3000). Large diffs that used to crash judges (19k-token inputs) now complete.

## [v0.7.1] - 2026-10-13

- Judge blacklist cooldown: 24h auto-unban.
- Backup health-check max 3 rounds (avoid burning budget on long backup lists).

## [v0.7.0] - 2026-10-13

- **Judge blacklist**: 2 consecutive judge failures → blacklisted (startup warning).

## [v0.6.0] - 2026-10-13

- **Anti-fabrication validator** (`tt/validator.py`): checks model-claimed outputs vs actual runs.
- Judge repair-retry: tolerant JSON parsing (case-insensitive enums, string→int, default confidence) + 1 retry on format violation.

## [v0.5.0] - 2026-10-12

- Red-team mode (`--red-team`): critics attack draft, adjudicator grades by severity.
- Public benchmark priors (`--priors`): LMArena + OpenRouter stability as base scores.
- Backup models (`--backup-models`): auto-fill panel gaps.

## [v0.4.0] - 2026-10-12

- `--pr-diff`: fetch GitHub PR diff for code review.
- Judge anonymization + judge/panel overlap fail-closed.
- `--budget-headroom`: runtime budget abort at budget × headroom.
