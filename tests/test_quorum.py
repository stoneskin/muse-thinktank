"""Tests for thinktank quorum + backup-slot + entry helpers (v0.20).

Pure functions, no network, no files: the soft-deadline quorum rule,
which failed slots get a same-tier backup, the retry-result
normalization (v0.19 stored a tuple and read it back as a dict), and
the panel-entry instrumentation shape.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import thinktank
from thinktank import (soft_deadline_decision, slots_needing_backup,
                       _normalize_retry_result, panel_entry_instrumentation)


def _entry(model, ok=True, error=None, finish_reason="stop",
           timeout_failure=False, excluded=False):
    return {"model": model, "ok": ok, "error": error,
            "finish_reason": finish_reason,
            "timeout_failure": timeout_failure, "excluded": excluded}


class TestSoftDeadlineDecision(unittest.TestCase):
    def test_quorum_met_proceeds(self):
        self.assertEqual(soft_deadline_decision(2, 3, 2), "proceed")
        self.assertEqual(soft_deadline_decision(3, 3, 2), "proceed")

    def test_quorum_missed_waits(self):
        self.assertEqual(soft_deadline_decision(1, 3, 2), "wait")
        self.assertEqual(soft_deadline_decision(0, 3, 2), "wait")

    def test_quorum_is_min_panel_not_hardcoded_two(self):
        # A run that asked for all 3 still waits for all 3.
        self.assertEqual(soft_deadline_decision(2, 3, 3), "wait")
        self.assertEqual(soft_deadline_decision(3, 3, 3), "proceed")


class TestSlotsNeedingBackup(unittest.TestCase):
    def test_length_failure_needs_backup(self):
        slots = slots_needing_backup(
            [_entry("a", ok=False, finish_reason="length")])
        self.assertEqual([s["model"] for s in slots], ["a"])

    def test_timeout_failure_needs_backup(self):
        slots = slots_needing_backup(
            [_entry("a", ok=False, error="stream total timeout (300s)",
                    finish_reason="", timeout_failure=True)])
        self.assertEqual([s["model"] for s in slots], ["a"])

    def test_ok_entry_needs_no_backup(self):
        self.assertEqual(slots_needing_backup([_entry("a")]), [])

    def test_soft_deadline_exclusion_is_not_backfilled(self):
        self.assertEqual(
            slots_needing_backup(
                [_entry("a", ok=False, error="soft-deadline",
                        excluded=True)]),
            [])

    def test_other_failures_get_no_backup(self):
        # Transport errors already had their retry inside panel_call.
        self.assertEqual(
            slots_needing_backup(
                [_entry("a", ok=False, error="network: boom")]),
            [])

    def test_mixed_panel_picks_only_failed_slots(self):
        slots = slots_needing_backup(
            [_entry("a"),
             _entry("b", ok=False, finish_reason="length"),
             _entry("c", ok=False, error="timeout", timeout_failure=True)])
        self.assertEqual([s["model"] for s in slots], ["b", "c"])


class TestNormalizeRetryResult(unittest.TestCase):
    def test_tuple_passes_through(self):
        r = {"text": "x", "cost": 0.1}
        self.assertEqual(_normalize_retry_result((0, "m", r), 0, "m"),
                         (0, "m", r))

    def test_worker_error_dict_becomes_result(self):
        d = {"text": "", "cost": 0.0, "error": "worker: boom"}
        self.assertEqual(_normalize_retry_result(d, 1, "m"),
                         (1, "m", d))


class TestPanelEntryInstrumentation(unittest.TestCase):
    def test_none_gives_full_shape_of_nones(self):
        inst = panel_entry_instrumentation(None)
        for key in ("send_ts", "first_byte_ts", "last_chunk_ts",
                    "reasoning_tokens", "visible_tokens", "error_type",
                    "effort", "reasoning_max_tokens", "verbosity",
                    "completion_cap"):
            self.assertIn(key, inst)
            self.assertIsNone(inst[key], key)
        for key in ("streamed", "productive", "timeout_failure",
                    "excluded"):
            self.assertIs(inst[key], False, key)

    def test_result_fields_carried_through(self):
        inst = panel_entry_instrumentation({
            "send_ts": 100.0, "first_byte_ts": 101.5,
            "last_chunk_ts": 140.0, "reasoning_tokens": 3000,
            "visible_tokens": 1200, "error_type": None,
            "reasoning_sent": {"effort": "medium", "max_tokens": 20000},
            "verbosity_sent": "low", "completion_cap": 25000,
            "streamed": True, "productive": True,
            "timeout_failure": False, "excluded": False})
        self.assertEqual(inst["reasoning_tokens"], 3000)
        self.assertEqual(inst["visible_tokens"], 1200)
        self.assertEqual(inst["effort"], "medium")
        self.assertEqual(inst["reasoning_max_tokens"], 20000)
        self.assertEqual(inst["verbosity"], "low")
        self.assertEqual(inst["completion_cap"], 25000)
        self.assertTrue(inst["streamed"])
        self.assertTrue(inst["productive"])


if __name__ == "__main__":
    unittest.main()
