"""Tests for thinktank.backup_pool (v0.19).

Backups prefer the run's own tier, then the tier below, then further
below, then tiers above, then untiered models; capability score breaks
ties inside each band. No network, no files."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from thinktank import backup_pool

SCORES = {
    "openai/gpt-5": 0.942,
    "x-ai/grok-4.7": 0.958,
    "google/gemini-3.1-pro-preview": 0.958,
    "minimax/minimax-m3": 0.967,
    "deepseek/deepseek-v4-pro": 0.89,
    "minimax/minimax-m3.1-flash": 1.0,
    "deepseek/deepseek-v4.1-flash-1017": 0.967,
    "z-ai/glm-5.3-flash": 0.95,
    "nvidia/nemotron-3-super-120b-a12b": 0.9,
    "anthropic/claude-sonnet-5.5": 0.99,
    "some/untiered-model": 1.0,
}


class TestBackupPool(unittest.TestCase):
    def test_premium_run_prefers_standard_over_cheap_flash(self):
        # 2026-11-28: the old raw-score pool put minimax-m3.1-flash
        # (score 1.000) first as a premium backup; it truncates on long
        # reviews. Standard-tier models must come first despite lower
        # scores.
        pool = backup_pool(
            SCORES,
            ["openai/gpt-5", "x-ai/grok-4.7",
             "google/gemini-3.1-pro-preview"],
            ["anthropic/claude-sonnet-5.5",
             "google/gemini-3-flash-preview"],
            "premium")
        self.assertEqual(pool[0], "minimax/minimax-m3")
        self.assertEqual(pool[1], "deepseek/deepseek-v4-pro")
        self.assertEqual(pool[2], "minimax/minimax-m3.1-flash")
        self.assertEqual(pool[3], "deepseek/deepseek-v4.1-flash-1017")
        self.assertEqual(pool[4], "z-ai/glm-5.3-flash")
        self.assertEqual(pool[5], "nvidia/nemotron-3-super-120b-a12b")
        # Untiered sorts last even with the top score.
        self.assertEqual(pool[6], "some/untiered-model")

    def test_panel_and_judge_excluded(self):
        pool = backup_pool(
            SCORES,
            ["openai/gpt-5", "x-ai/grok-4.7",
             "google/gemini-3.1-pro-preview"],
            ["anthropic/claude-sonnet-5.5",
             "google/gemini-3-flash-preview"],
            "premium")
        for m in ["openai/gpt-5", "x-ai/grok-4.7",
                  "google/gemini-3.1-pro-preview",
                  "anthropic/claude-sonnet-5.5"]:
            self.assertNotIn(m, pool)

    def test_same_tier_spare_comes_first(self):
        # Standard run with two of its three models on panel: the spare
        # standard model (grok-4.7) leads, cheap flash follows.
        pool = backup_pool(
            SCORES,
            ["minimax/minimax-m3", "deepseek/deepseek-v4-pro"],
            ["google/gemini-3-flash-preview"],
            "standard")
        self.assertEqual(pool[0], "x-ai/grok-4.7")
        self.assertEqual(pool[1], "minimax/minimax-m3.1-flash")

    def test_empty_scores_empty_pool(self):
        self.assertEqual(backup_pool({}, ["a/model"], [], "premium"), [])


if __name__ == "__main__":
    unittest.main()
