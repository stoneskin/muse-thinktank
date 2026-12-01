"""Unit tests for tt/transport.py chat() — stdlib unittest only.

urllib is fully stubbed with unittest.mock: no real network traffic,
no real API key. The key passed in is a dummy string.
"""

import datetime
import io
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
from unittest import mock

from tt.transport import chat, chat_stream, free_ids


def _fake_response(payload):
    """A context manager whose __enter__ returns a json.load-able stream."""
    resp = mock.MagicMock()
    resp.__enter__.return_value = io.StringIO(json.dumps(payload))
    resp.__exit__.return_value = False
    return resp


def _run_chat(payload):
    with mock.patch("tt.transport.urllib.request.urlopen",
                    return_value=_fake_response(payload)) as urlopen_mock:
        result = chat("dummy/model:free",
                      [{"role": "user", "content": "hi"}],
                      100, 0.0, 30, "dummy-key-not-real")
    urlopen_mock.assert_called_once()
    return result


class TestChatSuccess(unittest.TestCase):
    def test_success_returns_text_usage_cost_not_truncated(self):
        result = _run_chat({
            "choices": [{"message": {"content": "  hello world  "},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                      "cost": 0.0123},
        })
        self.assertEqual(result["text"], "hello world")
        self.assertEqual(result["usage"]["prompt_tokens"], 10)
        self.assertAlmostEqual(result["cost"], 0.0123)
        self.assertIsNone(result["error"])
        self.assertFalse(result["truncated"])
        self.assertEqual(result["finish_reason"], "stop")

    def test_empty_content_gives_empty_text_and_no_error(self):
        result = _run_chat({
            "choices": [{"message": {"content": ""},
                         "finish_reason": "stop"}],
            "usage": {},
        })
        self.assertEqual(result["text"], "")
        self.assertIsNone(result["error"])
        self.assertFalse(result["truncated"])

    def test_no_choices_gives_empty_text_and_no_error(self):
        result = _run_chat({"choices": [], "usage": {}})
        self.assertEqual(result["text"], "")
        self.assertIsNone(result["error"])
        self.assertEqual(result["finish_reason"], "")


class TestChatErrors(unittest.TestCase):
    def test_http_error(self):
        err = urllib.error.HTTPError(
            "https://example.invalid/", 429, "Too Many Requests", {},
            fp=io.BytesIO(b"rate limited"))
        with mock.patch("tt.transport.urllib.request.urlopen",
                        side_effect=err):
            result = chat("dummy/model:free",
                          [{"role": "user", "content": "hi"}],
                          100, 0.0, 30, "dummy-key-not-real")
        self.assertEqual(result["text"], "")
        self.assertEqual(result["cost"], 0.0)
        self.assertFalse(result["truncated"])
        self.assertTrue(result["error"].startswith("HTTP 429: "),
                        result["error"])
        self.assertIn("rate limited", result["error"])

    def test_api_error_body(self):
        result = _run_chat({
            "error": {"message": "invalid key", "code": 401},
        })
        self.assertEqual(result["text"], "")
        self.assertTrue(result["error"].startswith("API: "),
                        result["error"])
        self.assertIn("invalid key", result["error"])
        self.assertFalse(result["truncated"])

    def test_network_error(self):
        with mock.patch("tt.transport.urllib.request.urlopen",
                        side_effect=ConnectionError("boom")):
            result = chat("dummy/model:free",
                          [{"role": "user", "content": "hi"}],
                          100, 0.0, 30, "dummy-key-not-real")
        self.assertTrue(result["error"].startswith("network: "),
                        result["error"])


class TestChatTruncation(unittest.TestCase):
    def test_finish_reason_length_sets_truncated(self):
        result = _run_chat({
            "choices": [{"message": {"content": "partial"},
                         "finish_reason": "length"}],
            "usage": {"cost": 0.0},
        })
        self.assertEqual(result["text"], "partial")
        self.assertTrue(result["truncated"])
        self.assertEqual(result["finish_reason"], "length")
        self.assertIsNone(result["error"])


class TestFreeIds(unittest.TestCase):
    """Regression: free_ids() referenced two undefined names (2026-11-04).

    The cached-report path used dt.datetime with no datetime import,
    and the live-fetch path used CATALOG with no such constant, so
    --free-only crashed before the estimate on both branches.
    """

    def _write_report(self, checked_at, ids):
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"checked_at": checked_at,
                       "free": [{"id": m} for m in ids]}, f)
        self.addCleanup(os.unlink, path)
        return path

    def test_fresh_cached_report_returns_exact_ids(self):
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        path = self._write_report(
            now, ["stealth/crouton-alpha", "a/b:free"])
        self.assertEqual(
            free_ids(path), {"stealth/crouton-alpha", "a/b:free"})

    def test_live_fetch_filters_zero_priced(self):
        catalog = {"data": [
            {"id": "stealth/crouton-alpha",
             "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "paid/model",
             "pricing": {"prompt": "0.30", "completion": "2.40"}},
            {"id": "no-pricing/model"},
        ]}
        with mock.patch("tt.transport.urllib.request.urlopen",
                        return_value=_fake_response(catalog)) as urlopen_mock:
            result = free_ids(None)
        self.assertEqual(result, {"stealth/crouton-alpha"})
        req = urlopen_mock.call_args[0][0]
        self.assertIn("openrouter.ai/api/v1/models", req.full_url)

    def test_stale_cached_report_falls_back_to_live_fetch(self):
        stale = (datetime.datetime.now(datetime.timezone.utc)
                 - datetime.timedelta(hours=25)).isoformat()
        path = self._write_report(stale, ["old/model:free"])
        catalog = {"data": [
            {"id": "stealth/crouton-alpha",
             "pricing": {"prompt": "0", "completion": "0"}},
        ]}
        with mock.patch("tt.transport.urllib.request.urlopen",
                        return_value=_fake_response(catalog)):
            result = free_ids(path)
        self.assertEqual(result, {"stealth/crouton-alpha"})


class TestChatInstrumentation(unittest.TestCase):
    """v0.20: chat() records the timing/token fields the runlog needs
    to attribute the next timeout."""

    def test_reasoning_tokens_split_from_usage_details(self):
        result = _run_chat({
            "choices": [{"message": {"content": "done"},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 8,
                      "cost": 0.01,
                      "completion_tokens_details":
                          {"reasoning_tokens": 5}},
        })
        self.assertEqual(result["reasoning_tokens"], 5)
        self.assertEqual(result["visible_tokens"], 3)
        self.assertIsNotNone(result["send_ts"])
        self.assertIsNotNone(result["first_byte_ts"])
        self.assertIsNotNone(result["last_chunk_ts"])
        self.assertIsNone(result["error_type"])
        self.assertIsNone(result["reasoning_sent"])
        self.assertFalse(result["streamed"])

    def test_reasoning_params_sent_in_payload(self):
        with mock.patch("tt.transport.urllib.request.urlopen",
                        return_value=_fake_response({
                            "choices": [{"message": {"content": "ok"},
                                         "finish_reason": "stop"}],
                            "usage": {}})) as urlopen_mock:
            result = chat("dummy/model", [{"role": "user", "content": "hi"}],
                          100, 0.0, 30, "dummy-key-not-real",
                          reasoning={"effort": "medium",
                                     "max_tokens": 20000},
                          verbosity="low")
        req = urlopen_mock.call_args[0][0]
        payload = json.loads(req.data.decode())
        self.assertEqual(payload["reasoning"],
                         {"effort": "medium", "max_tokens": 20000})
        self.assertEqual(payload["verbosity"], "low")
        self.assertEqual(result["reasoning_sent"],
                         {"effort": "medium", "max_tokens": 20000})
        self.assertEqual(result["verbosity_sent"], "low")


class _FakeSSE:
    """urlopen return for chat_stream tests: iteration yields SSE lines,
    with an optional per-line sleep to exercise the deadlines."""

    def __init__(self, lines, delays=None):
        self._lines = list(lines)
        self._delays = delays or [0] * len(self._lines)
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.closed = True
        return False

    def __iter__(self):
        for line, d in zip(self._lines, self._delays):
            if d:
                time.sleep(d)
            yield line

    def close(self):
        self.closed = True


def _sse_chunk(content=None, finish_reason=None, usage=None):
    choice = {"delta": {}}
    if content is not None:
        choice["delta"]["content"] = content
    if finish_reason is not None:
        choice["finish_reason"] = finish_reason
    obj = {"choices": [choice]}
    if usage is not None:
        obj["usage"] = usage
    return "data: " + json.dumps(obj)


def _run_stream(lines, delays=None, **kw):
    kw.setdefault("timeout", 30)
    with mock.patch("tt.transport.urllib.request.urlopen",
                    return_value=_FakeSSE(lines, delays)) as urlopen_mock:
        result = chat_stream("dummy/model",
                             [{"role": "user", "content": "hi"}],
                             100, 0.0, kw.pop("timeout"), "dummy-key",
                             **kw)
    return result, urlopen_mock


class TestChatStream(unittest.TestCase):
    def test_parses_deltas_usage_and_finish_reason(self):
        result, _ = _run_stream([
            _sse_chunk("hello "),
            _sse_chunk("world", finish_reason="stop",
                       usage={"prompt_tokens": 10, "completion_tokens": 8,
                              "cost": 0.01,
                              "completion_tokens_details":
                                  {"reasoning_tokens": 5}}),
            "data: [DONE]",
        ])
        self.assertEqual(result["text"], "hello world")
        self.assertIsNone(result["error"])
        self.assertEqual(result["finish_reason"], "stop")
        self.assertFalse(result["truncated"])
        self.assertTrue(result["streamed"])
        self.assertTrue(result["productive"])
        self.assertEqual(result["reasoning_tokens"], 5)
        self.assertEqual(result["visible_tokens"], 3)
        self.assertAlmostEqual(result["cost"], 0.01)
        self.assertIsNotNone(result["first_byte_ts"])
        self.assertIsNotNone(result["last_chunk_ts"])
        self.assertFalse(result["fallback_ok"])

    def test_payload_requests_stream_and_usage(self):
        _, urlopen_mock = _run_stream([
            _sse_chunk("ok", finish_reason="stop"),
            "data: [DONE]",
        ], reasoning={"effort": "medium", "max_tokens": 20000},
            verbosity="low")
        req = urlopen_mock.call_args[0][0]
        payload = json.loads(req.data.decode())
        self.assertTrue(payload["stream"])
        self.assertEqual(payload["stream_options"], {"include_usage": True})
        self.assertEqual(payload["reasoning"],
                         {"effort": "medium", "max_tokens": 20000})
        self.assertEqual(payload["verbosity"], "low")

    def test_ttft_timeout_when_nothing_arrives(self):
        with mock.patch("tt.transport.STREAM_TTFT_SECS", 0.15):
            result, _ = _run_stream(
                [_sse_chunk("late", finish_reason="stop")],
                delays=[0.4])
        self.assertEqual(result["text"], "")
        self.assertIn("TTFT timeout", result["error"])
        self.assertEqual(result["error_type"], "timeout")
        self.assertFalse(result["productive"])
        self.assertFalse(result["fallback_ok"])

    def test_idle_timeout_between_chunks(self):
        with mock.patch("tt.transport.STREAM_IDLE_SECS", 0.15):
            result, _ = _run_stream(
                [_sse_chunk("part "),
                 _sse_chunk("late", finish_reason="stop")],
                delays=[0, 0.4])
        self.assertEqual(result["text"], "part")
        self.assertIn("idle timeout", result["error"])
        self.assertTrue(result["productive"])

    def test_stop_event_cancels_stream(self):
        ev = threading.Event()
        ev.set()
        result, _ = _run_stream([_sse_chunk("x", finish_reason="stop")],
                                stop_event=ev)
        self.assertIn("cancelled", result["error"])
        self.assertEqual(result["error_type"], "cancelled")

    def test_http_error_marks_fallback_ok(self):
        err = urllib.error.HTTPError(
            "https://example.invalid/", 500, "Server Error", {},
            fp=io.BytesIO(b"boom"))
        with mock.patch("tt.transport.urllib.request.urlopen",
                        side_effect=err):
            result = chat_stream("dummy/model",
                                 [{"role": "user", "content": "hi"}],
                                 100, 0.0, 30, "dummy-key")
        self.assertTrue(result["error"].startswith("HTTP 500: "))
        self.assertTrue(result["fallback_ok"])
        self.assertFalse(result["productive"])


if __name__ == "__main__":
    unittest.main()
