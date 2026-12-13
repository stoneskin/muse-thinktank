"""v0.4 module: tt/transport.py."""

import datetime as dt
import json
import os
import queue
import sys
import threading
import time
import urllib.request
import urllib.error
from .util import log, usage_tokens

API = "https://openrouter.ai/api/v1/chat/completions"
CATALOG = "https://openrouter.ai/api/v1/models"

PR_DIFF_CAP = 12000  # max chars of PR diff injected into prompt


# v0.20: per-model reasoning defaults, verified live from OpenRouter
# GET /api/v1/models 2026-11-28. These are each model's DEFAULT effort,
# pinned explicitly so a router default change cannot silently starve
# the visible answer. NEVER lowered to save money (Stone 2026-11-28:
# complete the work first; a failed run wastes the whole call's tokens).
# One deliberate exception: grok-4 is pinned to medium, NOT its
# OpenRouter default high -- high is too slow sometimes (grok-4.7 hit
# 330s timeouts in the 11/26 and 11/28 monthly-QA runs). Stone
# 2026-11-28: this is a completion decision, not a cost decision.
# deepseek-v4 only supports xhigh/high/none -- "medium" is INVALID for
# it and must never be sent. minimax-m3 has no effort support at all.
# First substring match wins (same rule as TOKEN_FLOORS).
REASONING_EFFORT = [
    ("gpt-5", "medium"),
    ("grok-4", "medium"),
    ("gemini-3.1-pro", "medium"),
    ("deepseek-v4", "high"),
]

# Models whose provider route rejects reasoning.effort and
# reasoning.max_tokens TOGETHER (live 400, 2026-11-28 probe:
# deepseek-v4.1-flash-1017 "Only one of reasoning.effort and
# reasoning.max_tokens can be specified"). They start at effort-only;
# the degradation ladder in panel_call still covers any other model
# that turns out to reject the combination.
REASONING_COMBO_REJECTED = ["deepseek"]

# Visible-answer reserve: reasoning.max_tokens is capped so at least
# this many tokens remain for the visible answer (2026-11-28 research:
# OpenRouter allocates effort as a SHARE of max_tokens, so an uncapped
# reasoning budget scales with the cap and re-starves the answer).
VISIBLE_RESERVE_TOKENS = 5000

# verbosity=low only where the model lists it in supported_parameters
# (verified 2026-11-28: gpt-5 yes; grok-4.7 / gemini-3.1-pro /
# deepseek-v4-pro / minimax-m3 no). Never send an unsupported param.
VERBOSITY_LOW_MODELS = ["gpt-5"]

# v0.20: streaming deadlines for panel calls (Inspect AI splits
# connect / TTFT / idle / total; a single wall clock cannot tell
# "thinking" from "stuck" -- 2026-11-28 research). TTFT is generous:
# a reasoning model legitimately takes tens of seconds before its
# first visible token. Idle is tight: fail fast on a true stall.
# Total is the caller's timeout (the panel timeout, 300s on deep dives).
STREAM_TTFT_SECS = 120
STREAM_IDLE_SECS = 60


def reasoning_params(model, cap):
    """(effort, reasoning_max_tokens, verbosity) for one panel call.

    Returns (None, None, None) when the model has no effort entry.
    reasoning_max_tokens = cap - VISIBLE_RESERVE_TOKENS, so the visible
    answer always keeps its reserve; None when the cap is too small to
    leave a reserve (then effort alone bounds the thinking), and None
    for models in REASONING_COMBO_REJECTED, whose provider route
    rejects effort + max_tokens together (live 400, 2026-11-28).
    """
    for substr, effort in REASONING_EFFORT:
        if substr in (model or ""):
            rmax = int(cap) - VISIBLE_RESERVE_TOKENS
            if any(s in (model or "")
                   for s in REASONING_COMBO_REJECTED):
                # Provider rejects the combination: effort-only from
                # the start, no wasted 400 + retry per panel call.
                rmax = None
            verb = ("low" if any(s in (model or "")
                                 for s in VERBOSITY_LOW_MODELS)
                    else None)
            return effort, (rmax if rmax is not None and rmax > 0
                            else None), verb
    return None, None, None


def _error_type(error):
    """Short machine-readable class for an error string (runlog)."""
    e = error or ""
    if e.startswith("HTTP 429"):
        return "rate-limit"
    if e.startswith("HTTP 4"):
        return "http-4xx"
    if e.startswith("HTTP 5"):
        return "http-5xx"
    if e.startswith("API:"):
        return "api"
    if e.startswith("network:"):
        return "network"
    if "timeout" in e.lower():
        return "timeout"
    if e.startswith("cancelled"):
        return "cancelled"
    return None


def _cost_of(usage):
    try:
        return float((usage or {}).get("cost") or 0)
    except (ValueError, TypeError):
        return 0.0


def _sent_reasoning(reasoning, verbosity):
    """The reasoning params actually sent, for the runlog. None when
    nothing was sent."""
    sent = {}
    if reasoning:
        sent.update({k: v for k, v in reasoning.items()
                     if v is not None})
    if verbosity:
        sent["verbosity"] = verbosity
    return sent or None



def fetch_pr_diff(pr_url):
    """v0.4: fetch a public GitHub PR diff and return it as text.

    Accepts https://github.com/{owner}/{repo}/pull/{number} (with or
    without trailing path). Uses the .diff endpoint — no auth needed
    for public repos. Returns None on any failure (fail-open: the
    review just runs without the diff).
    """
    import re
    m = re.match(
        r"https?://github\.com/([^/]+)/([^/]+)/pull/(\d+)", pr_url.strip())
    if not m:
        log("fetch_pr_diff: not a GitHub PR URL: %s" % pr_url[:80])
        return None
    owner, repo, number = m.groups()
    diff_url = "https://github.com/%s/%s/pull/%s.diff" % (owner, repo, number)
    try:
        req = urllib.request.Request(
            diff_url, headers={"User-Agent": "muse-thinktank/0.4",
                               "Accept": "text/plain"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            text = resp.read().decode("utf-8", errors="replace")
    except Exception as exc:
        log("fetch_pr_diff failed (%s): %s" % (diff_url, exc))
        return None
    if len(text) > PR_DIFF_CAP:
        text = text[:PR_DIFF_CAP] + "\n...[truncated]"
    log("PR diff fetched: %d chars from %s/%s#%s"
        % (len(text), owner, repo, number))
    return text


def api_key():
    # Try custom.openrouter credential surrogate first, fall back to env var
    try:
        import sys
        sys.path.insert(0, "/opt/hatch/workflow-skills/custom-connector-setup/bin")
        from dynamic_credentials import dynamic_credential_entry
        entry = dynamic_credential_entry("custom.openrouter", "access_token")
        surrogate = str(entry["surrogate"]).strip()
        if surrogate:
            return surrogate
    except Exception:
        pass
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        print("error: OPENROUTER_API_KEY is not set and custom.openrouter credential not found", file=sys.stderr)
        raise SystemExit(2)
    return key


def chat(model, messages, max_tokens, temperature, timeout, key,
         reasoning=None, verbosity=None):
    """One chat completion. Returns dict(text, usage, cost, error, elapsed,
    truncated, finish_reason) plus instrumentation: send_ts,
    first_byte_ts / last_chunk_ts (same instant here -- no streaming),
    reasoning_tokens / visible_tokens, error_type, reasoning_sent,
    verbosity_sent, streamed=False, productive (any text), fallback_ok.
    reasoning is {"effort": ..., "max_tokens": ...} -- sent as the
    OpenRouter reasoning object; verbosity is a top-level param, sent
    only when the caller verified the model supports it."""
    payload = {"model": model, "messages": messages,
               "max_tokens": max_tokens, "temperature": temperature}
    sent = _sent_reasoning(reasoning, verbosity)
    if sent:
        if "verbosity" in sent:
            payload["verbosity"] = sent.pop("verbosity")
        if sent:
            payload["reasoning"] = sent
    req = urllib.request.Request(
        API, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json",
                 "User-Agent": "muse-thinktank/0.1",
                 "Authorization": "Bearer " + key})
    t0 = time.time()

    def fail(reason):
        return {"text": "", "usage": {}, "cost": 0.0, "error": reason,
                "elapsed": time.time() - t0, "truncated": False,
                "finish_reason": "", "send_ts": t0,
                "first_byte_ts": None, "last_chunk_ts": None,
                "reasoning_tokens": None, "visible_tokens": None,
                "error_type": _error_type(reason),
                "reasoning_sent": sent,
                "verbosity_sent": verbosity,
                "streamed": False, "productive": False,
                "fallback_ok": False}

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", "replace")[:300]
        except Exception:
            body = ""
        return fail("HTTP %d: %s" % (exc.code, body))
    except Exception as exc:
        return fail("network: %s" % exc)
    err = data.get("error")
    if err:
        return fail("API: %s" % json.dumps(err)[:300])
    choices = data.get("choices") or []
    text = ""
    finish_reason = ""
    if choices:
        text = (choices[0].get("message", {}).get("content") or "").strip()
        finish_reason = choices[0].get("finish_reason") or ""
    usage = data.get("usage") or {}
    rt, vis = usage_tokens(usage)
    now = time.time()
    return {"text": text, "usage": usage, "cost": _cost_of(usage),
            "error": None,
            "elapsed": now - t0,
            "truncated": finish_reason == "length",
            "finish_reason": finish_reason,
            "send_ts": t0, "first_byte_ts": now, "last_chunk_ts": now,
            "reasoning_tokens": rt, "visible_tokens": vis,
            "error_type": None, "reasoning_sent": sent,
            "verbosity_sent": verbosity,
            "streamed": False, "productive": bool(text),
            "fallback_ok": False}


def chat_stream(model, messages, max_tokens, temperature, timeout, key,
                reasoning=None, verbosity=None, progress=None,
                stop_event=None):
    """Streaming chat completion. Same result shape as chat(), plus
    streamed=True, productive (any content chunk arrived), chunks,
    and fallback_ok (True only when the request itself failed before
    streaming started -- HTTP / network / API error -- so the caller
    may try one non-streaming chat(); timeouts and cancellations never
    fall back, the model is alive and a second wait buys nothing).

    Deadlines (v0.20, Inspect AI split, 2026-11-28 research): TTFT
    STREAM_TTFT_SECS, idle between chunks STREAM_IDLE_SECS, total =
    `timeout`. A reader thread feeds SSE lines into a queue so the
    consumer loop can enforce the deadlines exactly; the thread is a
    daemon and the response is closed on return, which unblocks it.
    progress (a dict, when given) is updated in place with chunks /
    first_byte_ts / last_chunk_ts / productive so the caller can tell
    a productively-streaming panel from a stuck one at the deadline.
    stop_event (threading.Event, when given) aborts the stream early
    -- the soft-deadline path sets it for excluded panels.
    """
    payload = {"model": model, "messages": messages,
               "max_tokens": max_tokens, "temperature": temperature,
               "stream": True,
               "stream_options": {"include_usage": True}}
    sent = _sent_reasoning(reasoning, verbosity)
    if sent:
        if "verbosity" in sent:
            payload["verbosity"] = sent.pop("verbosity")
        if sent:
            payload["reasoning"] = sent
    req = urllib.request.Request(
        API, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json",
                 "User-Agent": "muse-thinktank/0.1",
                 "Authorization": "Bearer " + key})
    t0 = time.time()
    chunks = 0
    first_byte_ts = None
    last_chunk_ts = None

    def fail(reason, fallback_ok=False, text="", usage=None,
             finish_reason=""):
        rt, vis = usage_tokens(usage or {})
        return {"text": text.strip() if text else text, "usage": usage or {},
                "cost": _cost_of(usage or {}), "error": reason,
                "elapsed": time.time() - t0,
                "truncated": finish_reason == "length",
                "finish_reason": finish_reason,
                "send_ts": t0, "first_byte_ts": first_byte_ts,
                "last_chunk_ts": last_chunk_ts,
                "reasoning_tokens": rt, "visible_tokens": vis,
                "error_type": _error_type(reason),
                "reasoning_sent": sent,
                "verbosity_sent": verbosity,
                "streamed": True, "productive": chunks > 0,
                "fallback_ok": fallback_ok}

    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", "replace")[:300]
        except Exception:
            body = ""
        return fail("HTTP %d: %s" % (exc.code, body), fallback_ok=True)
    except Exception as exc:
        return fail("network: %s" % exc, fallback_ok=True)

    q = queue.Queue()

    def _reader():
        try:
            for line in resp:
                q.put(line)
        except Exception as exc:
            q.put(exc)
        finally:
            q.put(None)

    th = threading.Thread(target=_reader, daemon=True)
    th.start()
    text_parts = []
    usage = {}
    finish_reason = ""
    try:
        while True:
            if stop_event is not None and stop_event.is_set():
                return fail("cancelled: panel excluded at soft deadline",
                            text="".join(text_parts), usage=usage,
                            finish_reason=finish_reason)
            remaining = timeout - (time.time() - t0)
            if remaining <= 0:
                return fail("stream total timeout (%.0fs)" % timeout,
                            text="".join(text_parts), usage=usage,
                            finish_reason=finish_reason)
            wait = min(STREAM_TTFT_SECS if chunks == 0
                       else STREAM_IDLE_SECS, remaining)
            try:
                item = q.get(timeout=wait)
            except queue.Empty:
                if chunks == 0:
                    return fail("TTFT timeout (no first byte in %ds)"
                                % STREAM_TTFT_SECS)
                return fail("idle timeout (no chunk in %ds)"
                            % STREAM_IDLE_SECS,
                            text="".join(text_parts), usage=usage,
                            finish_reason=finish_reason)
            if item is None:
                break
            if isinstance(item, Exception):
                return fail("network: %s" % item,
                            fallback_ok=(chunks == 0),
                            text="".join(text_parts), usage=usage,
                            finish_reason=finish_reason)
            line = (item.decode("utf-8", errors="replace")
                    if isinstance(item, bytes) else item).strip()
            if not line or line.startswith(":") \
                    or not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                obj = json.loads(data)
            except ValueError:
                continue
            if obj.get("error"):
                return fail("API: %s" % json.dumps(obj["error"])[:300],
                            fallback_ok=(chunks == 0))
            ch = (obj.get("choices") or [{}])[0]
            delta = ch.get("delta") or {}
            piece = delta.get("content") or ""
            if piece:
                if chunks == 0:
                    first_byte_ts = time.time()
                text_parts.append(piece)
                chunks += 1
                last_chunk_ts = time.time()
                if progress is not None:
                    progress.update({"chunks": chunks,
                                     "first_byte_ts": first_byte_ts,
                                     "last_chunk_ts": last_chunk_ts,
                                     "productive": True})
            fr = ch.get("finish_reason")
            if fr:
                finish_reason = fr
            if obj.get("usage"):
                usage = obj["usage"]
    finally:
        try:
            resp.close()
        except Exception:
            pass
    text = "".join(text_parts).strip()
    if not text and finish_reason != "length":
        return fail("empty response", fallback_ok=True, usage=usage,
                    finish_reason=finish_reason)
    rt, vis = usage_tokens(usage)
    return {"text": text, "usage": usage, "cost": _cost_of(usage),
            "error": None, "elapsed": time.time() - t0,
            "truncated": finish_reason == "length",
            "finish_reason": finish_reason,
            "send_ts": t0, "first_byte_ts": first_byte_ts,
            "last_chunk_ts": last_chunk_ts,
            "reasoning_tokens": rt, "visible_tokens": vis,
            "error_type": None, "reasoning_sent": sent,
            "verbosity_sent": verbosity,
            "streamed": True, "productive": chunks > 0,
            "fallback_ok": False}


def free_ids(state_path):
    """Exact verified-free ids from a models.py scan report (fresh or cached)."""
    report = None
    if state_path and os.path.exists(state_path):
        try:
            report = json.load(open(state_path))
            age = (dt.datetime.now(dt.timezone.utc)
                   - dt.datetime.fromisoformat(report["checked_at"]))
            if age > dt.timedelta(hours=24) or "free" not in report:
                report = None
        except (ValueError, KeyError, OSError):
            report = None
    if report is None:
        req = urllib.request.Request(CATALOG,
                                     headers={"User-Agent": "muse-thinktank/0.1"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            entries = json.load(resp).get("data", [])

        def z(v):
            try:
                return float(v) == 0
            except (ValueError, TypeError):
                return False

        free = []
        for m in entries:
            pr = m.get("pricing") or {}
            if z(pr.get("prompt")) and z(pr.get("completion")):
                free.append(m["id"])
        return set(free)
    return set(m["id"] for m in report["free"])


def resolve_free(model_id, known):
    """Fail-closed: exact verified-free id, or :free auto-correct with warning,
    else refuse. A missing :free suffix silently routes to the PAID variant."""
    model_id = (model_id or "").strip()
    if model_id in known:
        return model_id
    suffixed = model_id if model_id.endswith(":free") else model_id + ":free"
    if suffixed in known:
        log("WARNING: '%s' is not verified-free; using '%s'. "
            "Calling '%s' directly would use the PAID variant."
            % (model_id, suffixed, model_id))
        return suffixed
    raise SystemExit("error: '%s' is not a verified-free model id. "
                     "Refusing: calling it could incur charges." % model_id)


def _is_permanent_error(error):
    """HTTP 401/403/404 are permanent: retrying cannot help (bad key,
    forbidden, or the model id no longer exists on the router)."""
    return (error or "").startswith(("HTTP 401", "HTTP 403", "HTTP 404"))


# v0.19: token/timeout ladder for the probe. A reasoning model burns the
# probe budget on chain-of-thought and comes back empty with
# finish_reason=length (2026-10-28 + 2026-11-28: gpt-5 failed the
# 50-token health check 3x identically, and the same morning's sweep).
# A length failure escalates to 10x tokens instead of counting as a dead
# model; only a length failure at the top rung, a permanent error, or
# exhausting the attempts drops the model.
HEALTH_CHECK_LADDERS = [(50, 20), (500, 30), (5000, 60)]


def health_check(models, key, timeout=20, attempts=3):
    """Lightweight ping per model before the panel.
    Returns (alive, spent, details) where details is one dict per model:
    {model, ok, error, finish_reason, elapsed, cost, attempts, tokens}.
    A model that errors or returns empty is dropped for this run.
    Note: max_tokens must be generous (>=50) -- some free models return
    empty with finish_reason=length when the token budget is tiny.
    v0.17: details used to be discarded (only "empty response" was
    logged), which made provider-side failures (e.g. an HTTP 404 from a
    router) indistinguishable from plain empty replies in post-mortems.
    v0.18: transient failures (empty reply, network error, 429/5xx)
    retry up to `attempts` times with 1s/2s backoff -- a single empty
    ping from a flaky free model no longer kills the whole run
    (2026-10-27: both panel models failed one ping, then answered
    fine minutes later). Permanent errors (401/403/404) still drop
    immediately with no retry.
    v0.19: a length failure climbs the token ladder (50 -> 500 -> 5000,
    timeouts 20s -> 30s -> 60s) instead of retrying the same starved
    budget; `attempts` bounds the total tries, so the ladder is at most
    three rungs. The passed `timeout` sets the first rung's timeout.
    """
    alive, spent, details = [], 0.0, []
    ladder = [(tokens, max(t, timeout))
              for tokens, t in HEALTH_CHECK_LADDERS]
    for m in models:
        last = None
        tried = 0
        rung = 0
        tokens, timeout_m = ladder[0]
        for attempt in range(1, attempts + 1):
            tried = attempt
            r = chat(m, [{"role": "user",
                          "content": "Reply with the single word: ok"}],
                     tokens, 0.0, timeout_m, key)
            spent += r["cost"]
            last = r
            if not r["error"] and bool(r["text"].strip()):
                alive.append(m)
                break
            if _is_permanent_error(r["error"]):
                break
            if (r.get("finish_reason") == "length"
                    and rung + 1 < len(ladder)):
                rung += 1
                tokens, timeout_m = ladder[rung]
                log("health-check: %s length at %d tokens, retrying at %d"
                    % (m, ladder[rung - 1][0], tokens))
                continue
            if attempt < attempts:
                log("health-check: %s retry %d/%d (%s)"
                    % (m, attempt, attempts - 1,
                       r["error"] or "empty response"))
                time.sleep(attempt)
        r = last
        ok = r is not None and not r["error"] and bool(r["text"].strip())
        if not ok:
            log("health-check: %s unavailable (%s), dropped this round"
                % (m, r["error"] or "empty response"))
        details.append({"model": m, "ok": ok,
                        "error": r["error"],
                        "finish_reason": r["finish_reason"],
                        "elapsed": r["elapsed"], "cost": r["cost"],
                        "attempts": tried, "tokens": tokens})
    return alive, spent, details
