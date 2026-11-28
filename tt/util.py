"""v0.4 module: tt/util.py."""

import sys

def log(msg):
    print("[thinktank] " + msg, file=sys.stderr, flush=True)


def usage_tokens(usage):
    """(reasoning_tokens, visible_tokens) from an OpenRouter usage dict.

    Reasoning tokens live under usage.completion_tokens_details
    (older payloads put them top-level); visible = completion minus
    reasoning, floored at 0. Either is None when the usage carries no
    counts for it -- callers must not treat None as 0.
    """
    usage = usage or {}
    details = usage.get("completion_tokens_details") or {}
    reasoning = details.get("reasoning_tokens")
    if reasoning is None:
        reasoning = usage.get("reasoning_tokens")
    completion = usage.get("completion_tokens")
    if completion is None or reasoning is None:
        return reasoning, None
    try:
        return int(reasoning), max(int(completion) - int(reasoning), 0)
    except (ValueError, TypeError):
        return reasoning, None
