"""v0.4 module: tt/budget.py."""

import json
import os
import threading
from .util import log

class BudgetExceeded(Exception):
    """v0.4: raised when runtime spending exceeds the hard limit."""
    pass


class RuntimeBudget:
    """v0.4: thread-safe runtime cost circuit breaker.

    Charge after every API call with the actual measured cost.
    Raises BudgetExceeded when spending passes budget * hard_limit_ratio.
    The 10% headroom absorbs token-count variance vs the static estimate.
    """
    def __init__(self, budget_usd, hard_limit_ratio=1.1):
        import threading
        self.limit = budget_usd * hard_limit_ratio
        self.budget = budget_usd
        self.spent = 0.0
        self._lock = threading.Lock()

    def charge(self, cost_usd):
        with self._lock:
            self.spent += cost_usd
            if self.spent > self.limit:
                raise BudgetExceeded(
                    "spent $%.4f > hard limit $%.4f (budget $%.2f)" %
                    (self.spent, self.limit, self.budget))
            return self.spent


def load_prices(spec):
    """--prices: JSON string or path to JSON file:
    {"model-id": {"input": 0.27, "output": 1.10}} ($ per 1M tokens).

    v0.18: starts from KNOWN_PRICES so a paid model the harness itself
    ships in a tier preset (e.g. the paid super-120b kept after its :free
    variant was delisted 2026-10-27) never fail-closes for a missing
    price table. An explicit --prices entry always wins.
    """
    prices = dict(KNOWN_PRICES)
    if not spec:
        return prices
    text = spec
    if os.path.exists(spec):
        text = open(spec).read()
    try:
        data = json.loads(text)
    except ValueError:
        raise SystemExit("error: --prices parse failed (not valid JSON)")
    if not isinstance(data, dict):
        raise SystemExit("error: --prices must be {model: {input, output}}")
    prices.update(data)
    return prices


# v0.18: durable default prices for paid models the harness itself ships
# in a tier preset. Source: OpenRouter catalog, 2026-10-27. Update here
# when a preset model changes; --prices always overrides.
KNOWN_PRICES = {
    "nvidia/nemotron-3-super-120b-a12b": {"input": 0.30, "output": 2.40},
    # 2026-11-07: cheap-tier panel (default-route prices from the /models API).
    "deepseek/deepseek-v4.1-flash-1017": {"input": 0.15, "output": 0.60},
    "z-ai/glm-5.3-flash": {"input": 0.15, "output": 0.50},
    "minimax/minimax-m3.1-flash": {"input": 0.15, "output": 0.60},
    # Cheap-tier judge (price from docs/model-profiles.md).
    "openai/gpt-5-mini": {"input": 0.25, "output": 2.00},
    # 2026-11-28: standard-tier panelist (fresh OpenRouter catalog price;
    # the Nov monthly QA re-run swaps it in for gpt-5). A preset model
    # missing from this table fail-closes the estimate for any run that
    # names it without --prices.
    "deepseek/deepseek-v4-pro": {"input": 0.89, "output": 1.5069},
}


# Completion-token floors: exceptions that need MORE than the default.
# 2026-11-07 (Stone): default --max-tokens is 10000; no per-model
# numbers. The old per-family table (gpt-5 8000, gpt-5-mini 4000,
# claude 2500, gemini 8000) is deleted: the 800 default was what
# starved reasoning models (2026-10-23: panel default 800 -> empty
# replies; --max-tokens 8000 revived the same panel 3/3), not the
# absence of a floor. Add an entry here only when a model is measured
# to need more than the 10000 default. Floors only raise the cap,
# never lower it: max_tokens is a ceiling, not usage (2026-10-11
# rule). First substring match wins.
# v0.20 (2026-11-28): reasoning families share the completion cap with
# chain-of-thought, so the plain 10k default starves them on long
# reviews -- gemini-3.1-pro-preview needed 9,355 completion tokens to
# finish the Nov monthly QA, grok-4.7 timed out past 330s, and the
# minimax retry died on length. The floor is now 25,000: OpenAI
# recommends reserving >=25k tokens for reasoning + outputs, and
# Stone's rule is to complete the work first, never starve the model
# to save money -- a failed run wastes the whole call's tokens.
# The visible answer is protected separately by the reasoning ceiling
# (tt/transport.py VISIBLE_RESERVE_TOKENS), so the bigger floor buys
# thinking headroom, not a bigger visible answer. A floor raises the
# ceiling, never the usage (see the 2026-10-11 rule above).
TOKEN_FLOORS = [
    ("gpt-5", 25000),
    ("grok-4", 25000),
    ("gemini-3.1-pro", 25000),
    ("deepseek-v4", 25000),
    ("minimax-m3", 25000),
]


def effective_max_tokens(model, requested):
    """Completion cap actually used for one call: the requested cap
    raised to the model family's floor when one applies."""
    for substr, floor in TOKEN_FLOORS:
        if substr in (model or ""):
            return max(int(requested), floor)
    return int(requested)


# v0.18: synth must reproduce every panel answer plus the judge verdict,
# so its cap gets its own floor above the panel cap. (2026-10-27: a 2500
# synth cap truncated the verdict mid-section-5.)
SYNTH_MIN_TOKENS = 4000


def synth_cap(model, requested):
    """Completion cap for the synth call."""
    return max(SYNTH_MIN_TOKENS, effective_max_tokens(model, requested))


def worst_case_cost(models, judge_models, synth_model, question, max_tokens,
                   prices, free_set, prompt_chars=None):
    """Worst-path cost in USD, or (None, missing_model) when a paid model
    has no price entry. Free-verified models cost $0 by construction.

    v0.18: per-model effective caps (floors) so the estimate uses the
    same ceilings the run does; panel worst case counts one retry at
    double tokens (panel retry, v0.18), matching the judge x2 already
    counted for repair-retry. prompt_chars is the full prompt length
    (question + injected context); without it the estimate silently
    ignores context tokens (2026-10-23: ~2.7x underestimate).
    KNOWN_PRICES is the base table here too, so a caller passing a bare
    {} can never reintroduce the missing-price fail-closed; an explicit
    entry always wins.
    """
    merged = dict(KNOWN_PRICES)
    merged.update(prices)
    prices = merged
    unknown = []
    per1m = {}
    for m in set(models + judge_models + [synth_model]):
        base = m[:-5] if m.endswith(":free") else m
        if m.endswith(":free") or base in free_set or m in free_set:
            # :free suffix = explicitly free endpoint; free_set covers free ids without suffix
            per1m[m] = (0.0, 0.0)
        elif m in prices:
            p = prices[m]
            try:
                per1m[m] = (float(p["input"]), float(p["output"]))
            except (KeyError, ValueError, TypeError):
                unknown.append(m)
        else:
            unknown.append(m)
    if unknown:
        return None, unknown[0]
    # worst case: every call maxes out completions; prompts ~ chars/4
    if prompt_chars is None:
        prompt_chars = len(question)
    q_tok = prompt_chars / 4.0
    total = 0.0
    for m in models:
        pi, po = per1m[m]
        cap = effective_max_tokens(m, max_tokens)
        # v0.20: first attempt + one 2x-timeout retry + one same-tier
        # backup attempt per slot (the v0.18 double-token retry is
        # gone -- a length failure goes to backup, not a same-model
        # re-run). Same 3x total as before, different composition.
        total += q_tok / 1e6 * pi + 3 * cap / 1e6 * po
    # judge prompt carries all answers at worst-case length
    # (each answer up to its effective cap, retry doubling included)
    # v0.6: x2 for repair-retry (one retry max per judge)
    judge_prompt = (sum(2 * effective_max_tokens(m, max_tokens)
                        for m in models) + prompt_chars) / 4.0
    for jm in judge_models:
        pj_i, pj_o = per1m[jm]
        judge_max = max(900, effective_max_tokens(jm, max_tokens))
        total += 2 * (judge_prompt / 1e6 * pj_i + judge_max / 1e6 * pj_o)
    ps_i, ps_o = per1m[synth_model]
    total += judge_prompt / 1e6 * ps_i + synth_cap(synth_model, max_tokens) / 1e6 * ps_o
    return total, None


def completion_cap(models, judge_models, synth_model, max_tokens,
                   n_critics=0):
    """Worst-case completion-token cap for the estimate printout, using
    the same ceilings as worst_case_cost: panel first attempt + 2x
    retry + backup (v0.20 composition; still 3x the effective cap),
    judges with repair-retry x2, synth floor, plus red-team
    critics/adjudicator when present."""
    total = 0
    for m in models:
        total += 3 * effective_max_tokens(m, max_tokens)
    for jm in judge_models:
        total += 2 * max(900, effective_max_tokens(jm, max_tokens))
    total += synth_cap(synth_model, max_tokens)
    if n_critics:
        total += n_critics * max_tokens + synth_cap(synth_model, max_tokens)
    return total
