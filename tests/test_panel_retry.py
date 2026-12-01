"""Tests for thinktank.panel_call (v0.20).

Streaming panel call with an explicit reasoning budget. chat_stream
and chat are mocked, no network. Key rules under test:
- a length failure is NEVER retried on the same model (the caller
  fills the slot from the backup pool instead);
- a request-level stream failure gets one non-streaming retry;
- a 400 naming reasoning degrades the reasoning params step by step.
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import thinktank


def _stream(text="", error=None, finish_reason="stop", cost=0.0,
            fallback_ok=False, productive=None, reasoning_sent=None,
            error_type=None):
    return {"text": text, "usage": {}, "cost": cost, "error": error,
            "elapsed": 1.0, "truncated": finish_reason == "length",
            "finish_reason": finish_reason,
            "reasoning_tokens": None, "visible_tokens": None,
            "error_type": error_type, "reasoning_sent": reasoning_sent,
            "verbosity_sent": None, "streamed": True,
            "productive": (bool(text) if productive is None
                           else productive),
            "fallback_ok": fallback_ok}


def _chat(text="", error=None, finish_reason="stop", cost=0.0):
    return {"text": text, "usage": {}, "cost": cost, "error": error,
            "elapsed": 1.0, "truncated": finish_reason == "length",
            "finish_reason": finish_reason,
            "reasoning_tokens": None, "visible_tokens": None,
            "error_type": None, "reasoning_sent": None,
            "verbosity_sent": None, "streamed": False,
            "productive": bool(text), "fallback_ok": False}


class TestPanelCall(unittest.TestCase):
    def test_first_ok_single_call_passthrough(self):
        with mock.patch("thinktank.chat_stream",
                        return_value=_stream("answer")) as m:
            with mock.patch("thinktank.chat") as c:
                r = thinktank.panel_call("some/model", [], 800, 0.0,
                                         60, "key")
        self.assertEqual(r["text"], "answer")
        self.assertEqual(m.call_count, 1)
        self.assertEqual(c.call_count, 0)
        # v0.19: no per-model floor for an untiered model; the requested
        # cap passes through untouched. Reasoning families get a floor
        # (see test_budget.test_token_floors).
        self.assertEqual(m.call_args[0][2], 800)
        self.assertIsNone(m.call_args[1].get("reasoning"))

    def test_reasoning_model_gets_floor_and_reasoning_budget(self):
        with mock.patch("thinktank.chat_stream",
                        return_value=_stream("answer")) as m:
            thinktank.panel_call("openai/gpt-5-mini", [], 800, 0.0,
                                 60, "key")
        self.assertEqual(m.call_args[0][2], 25000)
        # v0.20: effort is the default (medium), reasoning is capped so
        # 5000 tokens remain for the visible answer, verbosity low
        # where supported (gpt-5 family).
        self.assertEqual(m.call_args[1]["reasoning"],
                         {"effort": "medium", "max_tokens": 20000})
        self.assertEqual(m.call_args[1]["verbosity"], "low")

    def test_deepseek_first_call_is_effort_only(self):
        # Live 400 (2026-11-28 probe): deepseek rejects effort +
        # max_tokens together, so the first call already sends
        # effort-only -- no wasted 400 + retry per panel call.
        with mock.patch("thinktank.chat_stream",
                        return_value=_stream("answer")) as m:
            thinktank.panel_call("deepseek/deepseek-v4.1-flash-1017", [],
                                 800, 0.0, 60, "key")
        self.assertEqual(m.call_count, 1)
        self.assertEqual(m.call_args[1]["reasoning"], {"effort": "high"})
        self.assertIsNone(m.call_args[1]["verbosity"])

    def test_untiered_model_gets_no_reasoning_params(self):
        with mock.patch("thinktank.chat_stream",
                        return_value=_stream("answer")) as m:
            thinktank.panel_call("some/model", [], 800, 0.0, 60, "key")
        self.assertIsNone(m.call_args[1].get("reasoning"))
        self.assertIsNone(m.call_args[1].get("verbosity"))

    def test_empty_stream_falls_back_to_chat_once(self):
        with mock.patch("thinktank.chat_stream",
                        return_value=_stream("", error="network: boom",
                                             fallback_ok=True)) as m:
            with mock.patch("thinktank.chat",
                            return_value=_chat("recovered")) as c:
                r = thinktank.panel_call("some/model", [], 500, 0.0,
                                         60, "key")
        self.assertEqual(r["text"], "recovered")
        self.assertEqual(m.call_count, 1)
        self.assertEqual(c.call_count, 1)
        self.assertEqual(c.call_args[0][2], 500)

    def test_truncated_length_never_retried_on_same_model(self):
        # v0.20: a length failure goes to the backup pool, not a
        # same-model re-run -- the reasoning allowance scales with the
        # cap, so a double-token retry re-starves the answer.
        with mock.patch("thinktank.chat_stream",
                        return_value=_stream("partial",
                                             finish_reason="length")) as m:
            with mock.patch("thinktank.chat") as c:
                r = thinktank.panel_call("some/model", [], 500, 0.0,
                                         60, "key")
        self.assertEqual(r["text"], "partial")
        self.assertTrue(r["truncated"])
        self.assertEqual(m.call_count, 1)
        self.assertEqual(c.call_count, 0)

    def test_length_empty_returns_without_retry(self):
        with mock.patch("thinktank.chat_stream",
                        return_value=_stream("", finish_reason="length",
                                             productive=False)) as m:
            with mock.patch("thinktank.chat") as c:
                r = thinktank.panel_call("some/model", [], 500, 0.0,
                                         60, "key")
        self.assertEqual(r["text"], "")
        self.assertEqual(r["finish_reason"], "length")
        self.assertEqual(m.call_count, 1)
        self.assertEqual(c.call_count, 0)

    def test_stream_timeout_no_fallback(self):
        # Timeouts mean the model is alive: a second wait buys nothing.
        with mock.patch("thinktank.chat_stream",
                        return_value=_stream(
                            "", error="stream total timeout (60s)",
                            productive=True,
                            error_type="timeout")) as m:
            with mock.patch("thinktank.chat") as c:
                r = thinktank.panel_call("some/model", [], 500, 0.0,
                                         60, "key")
        self.assertEqual(r["error"], "stream total timeout (60s)")
        self.assertTrue(r["timeout_failure"])
        self.assertEqual(m.call_count, 1)
        self.assertEqual(c.call_count, 0)

    def test_reasoning_400_degrades_params_step_by_step(self):
        err = "HTTP 400: reasoning.max_tokens is not supported here"
        with mock.patch(
                "thinktank.chat_stream",
                side_effect=[_stream("", error=err, fallback_ok=True),
                             _stream("", error=err, fallback_ok=True),
                             _stream("ok")]) as m:
            with mock.patch("thinktank.chat") as c:
                r = thinktank.panel_call("openai/gpt-5", [], 800, 0.0,
                                         60, "key")
        self.assertEqual(r["text"], "ok")
        self.assertEqual(m.call_count, 3)
        self.assertEqual(c.call_count, 0)
        calls = m.call_args_list
        # 1st: full reasoning (effort + max_tokens).
        self.assertEqual(calls[0][1]["reasoning"],
                         {"effort": "medium", "max_tokens": 20000})
        # 2nd: effort only (max_tokens dropped).
        self.assertEqual(calls[1][1]["reasoning"], {"effort": "medium"})
        # 3rd: no reasoning params at all.
        self.assertIsNone(calls[2][1]["reasoning"])

    def test_both_fail_empty_returns_chat_result(self):
        with mock.patch("thinktank.chat_stream",
                        return_value=_stream("", error="HTTP 500: boom",
                                             fallback_ok=True)):
            with mock.patch("thinktank.chat",
                            return_value=_chat("")) as c:
                r = thinktank.panel_call("some/model", [], 500, 0.0,
                                         60, "key")
        self.assertEqual(r["text"], "")
        self.assertEqual(c.call_count, 1)


if __name__ == "__main__":
    unittest.main()
