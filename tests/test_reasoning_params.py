"""Tests for tt/transport.py reasoning params (v0.20).

Effort is pinned at each model's DEFAULT (verified live from OpenRouter
GET /api/v1/models 2026-11-28), never lowered to save money; the
reasoning ceiling leaves VISIBLE_RESERVE_TOKENS for the visible answer.
One exception: grok-4 is pinned to medium, below its default high,
because high is too slow sometimes (Stone 2026-11-28, completion
decision, not cost). Stdlib unittest only, no network.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tt.transport import (REASONING_EFFORT, VISIBLE_RESERVE_TOKENS,
                          reasoning_params)


class TestReasoningEffortTable(unittest.TestCase):
    def test_defaults_pinned_per_model(self):
        self.assertEqual(reasoning_params("openai/gpt-5", 25000)[0],
                         "medium")
        self.assertEqual(reasoning_params("x-ai/grok-4.7", 25000)[0],
                         "medium")

    def test_grok_pinned_to_medium_not_default_high(self):
        # Deliberate exception (Stone 2026-11-28): grok-4's OpenRouter
        # default is high, but high is too slow sometimes -- grok-4.7
        # hit 330s timeouts in the 11/26 and 11/28 monthly-QA runs.
        # Medium is a completion decision, not a cost decision.
        self.assertEqual(reasoning_params("x-ai/grok-4.7", 25000)[0],
                         "medium")
        self.assertEqual(
            reasoning_params("google/gemini-3.1-pro-preview", 25000)[0],
            "medium")
        self.assertEqual(
            reasoning_params("deepseek/deepseek-v4-pro", 25000)[0],
            "high")

    def test_deepseek_never_gets_medium(self):
        # deepseek-v4 only supports xhigh/high/none -- "medium" is
        # INVALID for it and must never be sent.
        effort, _, _ = reasoning_params("deepseek/deepseek-v4-pro", 25000)
        self.assertEqual(effort, "high")
        self.assertNotEqual(effort, "medium")
        effort, _, _ = reasoning_params("deepseek/deepseek-v4.1-flash-1017",
                                        25000)
        self.assertEqual(effort, "high")

    def test_deepseek_starts_effort_only(self):
        # Live 400 (2026-11-28 probe): deepseek's provider route
        # rejects effort + max_tokens together, so no ceiling is sent
        # on the first call -- the panel starts at effort-only instead
        # of burning one 400 + retry per call.
        _, rmax, _ = reasoning_params("deepseek/deepseek-v4-pro", 25000)
        self.assertIsNone(rmax)
        _, rmax, _ = reasoning_params(
            "deepseek/deepseek-v4.1-flash-1017", 25000)
        self.assertIsNone(rmax)

    def test_minimax_has_no_effort_support(self):
        self.assertEqual(reasoning_params("minimax/minimax-m3", 25000),
                         (None, None, None))
        self.assertEqual(
            reasoning_params("minimax/minimax-m3.1-flash", 25000),
            (None, None, None))

    def test_unknown_model_gets_no_reasoning_params(self):
        self.assertEqual(reasoning_params("some/other-model", 25000),
                         (None, None, None))
        self.assertEqual(reasoning_params("", 25000), (None, None, None))


class TestReasoningCeiling(unittest.TestCase):
    def test_ceiling_leaves_visible_reserve(self):
        _, rmax, _ = reasoning_params("openai/gpt-5", 25000)
        self.assertEqual(rmax, 25000 - VISIBLE_RESERVE_TOKENS)
        self.assertEqual(VISIBLE_RESERVE_TOKENS, 5000)
        _, rmax, _ = reasoning_params("x-ai/grok-4.7", 10000)
        self.assertEqual(rmax, 5000)

    def test_cap_too_small_for_reserve_gives_no_ceiling(self):
        _, rmax, _ = reasoning_params("openai/gpt-5", 4000)
        self.assertIsNone(rmax)


class TestVerbosityLow(unittest.TestCase):
    def test_verbosity_low_only_where_supported(self):
        self.assertEqual(reasoning_params("openai/gpt-5", 25000)[2], "low")
        self.assertEqual(
            reasoning_params("openai/gpt-5-mini", 25000)[2], "low")
        self.assertIsNone(reasoning_params("x-ai/grok-4.7", 25000)[2])
        self.assertIsNone(
            reasoning_params("google/gemini-3.1-pro-preview", 25000)[2])
        self.assertIsNone(
            reasoning_params("deepseek/deepseek-v4-pro", 25000)[2])
        self.assertIsNone(reasoning_params("minimax/minimax-m3", 25000)[2])


if __name__ == "__main__":
    unittest.main()
