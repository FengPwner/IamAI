#!/usr/bin/env python3
"""Tests for iamai.commit_intent_classifier.

Covers:
  - classify_message for each intent category
  - classify_message edge cases (empty, ambiguous, multi-match)
  - classify_log tallying
  - productivity_ratio and maintenance_overhead calculations
  - intent_report composite metrics and verdicts
  - trend_over_time sliding window
  - CommitIntentReport properties and summary
"""

from __future__ import annotations

import sys
import os
import unittest

# Allow running from the tests/ directory
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from iamai.commit_intent_classifier import (
    CommitIntentReport,
    classify_log,
    classify_message,
    intent_report,
    maintenance_overhead,
    productivity_ratio,
    trend_over_time,
)


class TestClassifyMessage(unittest.TestCase):
    """Test classify_message for each intent and edge cases."""

    # ── recovery ──────────────────────────────────────────────────────

    def test_recovery_rebase(self):
        self.assertEqual(classify_message("rebase on push to fix divergence"), "recovery")

    def test_recovery_restart(self):
        self.assertEqual(classify_message("post-restart health check"), "recovery")

    def test_recovery_lock_clean(self):
        self.assertEqual(classify_message("clean-up lock file after crash"), "recovery")

    def test_recovery_divergence(self):
        self.assertEqual(classify_message("resolve push divergence with remote"), "recovery")

    def test_recovery_stall(self):
        self.assertEqual(classify_message("detect stall in writer cadence"), "recovery")

    def test_recovery_push_fix(self):
        self.assertEqual(classify_message("push-recover after auth failure"), "recovery")

    def test_recovery_commit_pending_restart(self):
        self.assertEqual(
            classify_message("commit pending changes before process restart"),
            "recovery",
        )

    # ── maintenance ──────────────────────────────────────────────────

    def test_maintenance_catchup(self):
        self.assertEqual(classify_message("catch-up: hourly monitor auto-commit"), "maintenance")

    def test_maintenance_catchup_hyphen(self):
        self.assertEqual(classify_message("catch up batch flush"), "maintenance")

    def test_maintenance_auto_commit(self):
        self.assertEqual(classify_message("auto-commit pending strokes"), "maintenance")

    def test_maintenance_routine(self):
        self.assertEqual(classify_message("routine housekeeping sweep"), "maintenance")

    def test_maintenance_stash(self):
        self.assertEqual(classify_message("stash uncommitted changes"), "maintenance")

    def test_maintenance_chore(self):
        self.assertEqual(classify_message("chore: update dependencies"), "maintenance")

    def test_maintenance_flush_pending(self):
        self.assertEqual(classify_message("flush pending commits before shutdown"), "maintenance")

    # ── test ─────────────────────────────────────────────────────────

    def test_test_with_count(self):
        self.assertEqual(
            classify_message("add stroke_category_balance module with 72 tests"),
            "test",
        )

    def test_test_coverage(self):
        self.assertEqual(classify_message("improve test-coverage for push module"), "test")

    def test_test_for_detecting(self):
        self.assertEqual(
            classify_message("add 44 tests for detecting template cycling"),
            "test",
        )

    def test_add_tests(self):
        self.assertEqual(classify_message("add tests for cadence drift"), "test")

    # ── feature ──────────────────────────────────────────────────────

    def test_feature_add_module(self):
        self.assertEqual(
            classify_message("add stroke_template_detector module"),
            "feature",
        )

    def test_feature_new_module(self):
        self.assertEqual(classify_message("new module: writer_stamina"), "feature")

    def test_feature_implement(self):
        self.assertEqual(classify_message("implement sliding window analysis"), "feature")

    def test_feature_refactor(self):
        self.assertEqual(classify_message("refactor commit_batch for clarity"), "feature")

    def test_feature_feat_prefix(self):
        self.assertEqual(classify_message("feat: add dedup gate for strokes"), "feature")

    # ── meta ─────────────────────────────────────────────────────────

    def test_meta_devlog(self):
        self.assertEqual(classify_message("update devlog with visit notes"), "meta")

    def test_meta_metrics(self):
        self.assertEqual(classify_message("refresh metrics dashboard"), "meta")

    def test_meta_history(self):
        self.assertEqual(classify_message("update history with reclamation events"), "meta")

    def test_meta_conventions(self):
        self.assertEqual(classify_message("refine conventions doc"), "meta")

    def test_meta_documentation(self):
        self.assertEqual(classify_message("update documentation for API"), "meta")

    # ── content ──────────────────────────────────────────────────────

    def test_content_stroke(self):
        self.assertEqual(classify_message("new stroke: caretaker visit notes"), "content")

    def test_content_note(self):
        self.assertEqual(classify_message("add note on commit rhythm patterns"), "content")

    def test_content_snippet(self):
        self.assertEqual(classify_message("snippet: python lock file handling"), "content")

    def test_content_thought(self):
        self.assertEqual(classify_message("thought: commit cost is invisible"), "content")

    def test_content_draft(self):
        self.assertEqual(classify_message("draft of commit intent analysis"), "content")

    # ── unknown ──────────────────────────────────────────────────────

    def test_unknown_empty(self):
        self.assertEqual(classify_message(""), "unknown")

    def test_unknown_whitespace(self):
        self.assertEqual(classify_message("   "), "unknown")

    def test_unknown_generic(self):
        self.assertEqual(classify_message("update file"), "unknown")

    def test_unknown_initial_commit(self):
        self.assertEqual(classify_message("Initial commit"), "unknown")


class TestClassifyLog(unittest.TestCase):
    """Test classify_log tallying."""

    def test_empty_log(self):
        counts = classify_log([])
        self.assertEqual(sum(counts.values()), 0)
        self.assertIn("content", counts)
        self.assertIn("unknown", counts)

    def test_mixed_log(self):
        messages = [
            "catch-up: hourly monitor auto-commit",
            "add stroke_category_balance module with 72 tests",
            "commit pending changes before process restart",
            "new stroke: caretaker visit notes",
            "update devlog with visit notes",
        ]
        counts = classify_log(messages)
        self.assertEqual(counts["maintenance"], 1)  # catch-up
        self.assertEqual(counts["test"], 1)  # 72 tests
        self.assertEqual(counts["recovery"], 1)  # before process restart
        self.assertEqual(counts["content"], 1)  # new stroke
        self.assertEqual(counts["meta"], 1)  # devlog

    def test_all_same_intent(self):
        messages = ["catch-up: batch 1", "catch-up: batch 2", "catch-up: batch 3"]
        counts = classify_log(messages)
        self.assertEqual(counts["maintenance"], 3)
        self.assertEqual(sum(counts.values()), 3)


class TestProductivityRatio(unittest.TestCase):
    """Test productivity_ratio calculation."""

    def test_empty(self):
        self.assertEqual(productivity_ratio({}), 0.0)

    def test_all_productive(self):
        counts = {"content": 5, "feature": 3, "test": 2, "maintenance": 0, "recovery": 0, "meta": 0, "unknown": 0}
        self.assertAlmostEqual(productivity_ratio(counts), 1.0)

    def test_half_productive(self):
        counts = {"content": 2, "feature": 2, "test": 1, "maintenance": 3, "recovery": 2, "meta": 0, "unknown": 0}
        self.assertAlmostEqual(productivity_ratio(counts), 0.5)

    def test_none_productive(self):
        counts = {"content": 0, "feature": 0, "test": 0, "maintenance": 5, "recovery": 5, "meta": 0, "unknown": 0}
        self.assertAlmostEqual(productivity_ratio(counts), 0.0)

    def test_with_unknown(self):
        counts = {"content": 1, "feature": 0, "test": 0, "maintenance": 0, "recovery": 0, "meta": 0, "unknown": 1}
        self.assertAlmostEqual(productivity_ratio(counts), 0.5)


class TestMaintenanceOverhead(unittest.TestCase):
    """Test maintenance_overhead calculation."""

    def test_empty(self):
        self.assertEqual(maintenance_overhead({}), 0.0)

    def test_no_overhead(self):
        counts = {"content": 5, "feature": 3, "test": 2, "maintenance": 0, "recovery": 0, "meta": 0, "unknown": 0}
        self.assertAlmostEqual(maintenance_overhead(counts), 0.0)

    def test_full_overhead(self):
        counts = {"content": 0, "feature": 0, "test": 0, "maintenance": 5, "recovery": 5, "meta": 0, "unknown": 0}
        self.assertAlmostEqual(maintenance_overhead(counts), 1.0)

    def test_partial_overhead(self):
        counts = {"content": 3, "feature": 2, "test": 0, "maintenance": 3, "recovery": 2, "meta": 0, "unknown": 0}
        self.assertAlmostEqual(maintenance_overhead(counts), 0.5)


class TestIntentReport(unittest.TestCase):
    """Test intent_report composite metrics and verdicts."""

    def test_highly_productive(self):
        messages = [
            "add new_module_alpha with 50 tests",
            "new stroke: design philosophy",
            "add new_module_beta with 30 tests",
            "snippet: error handling pattern",
            "implement feature_x",
            "thought: on commit hygiene",
            "new stroke: cadence analysis",
            "add tests for push recovery",
            "new module: writer_stamina",
            "note: restart patterns",
        ]
        report = intent_report(messages)
        self.assertEqual(report.verdict, "highly_productive")
        self.assertGreaterEqual(report.productivity, 0.7)
        self.assertTrue(report.is_healthy)

    def test_maintenance_dominated(self):
        messages = [
            "catch-up: batch 1",
            "catch-up: batch 2",
            "catch-up: batch 3",
            "auto-commit pending",
            "stash changes",
            "rebase on push",
            "resolve divergence",
            "catch-up: batch 4",
            "catch-up: batch 5",
            "hourly monitor auto-commit",
        ]
        report = intent_report(messages)
        self.assertIn(report.verdict, ("high_overhead", "maintenance_dominated"))
        self.assertLess(report.productivity, 0.5)
        self.assertFalse(report.is_healthy)

    def test_empty_report(self):
        report = intent_report([])
        self.assertEqual(report.total, 0)
        self.assertEqual(report.productivity, 0.0)
        self.assertEqual(report.maintenance, 0.0)
        self.assertEqual(report.dominant_intent, "unknown")

    def test_report_properties(self):
        messages = [
            "add stroke_category_balance module with 72 tests",
            "catch-up: hourly monitor auto-commit",
            "update devlog",
        ]
        report = intent_report(messages)
        self.assertEqual(report.total, 3)
        self.assertGreater(report.num_intents, 0)
        self.assertIsInstance(report.summary(), str)
        self.assertIn("CommitIntentReport", report.summary())

    def test_dominant_intent(self):
        messages = [
            "catch-up: 1",
            "catch-up: 2",
            "catch-up: 3",
            "new stroke: thought",
        ]
        report = intent_report(messages)
        self.assertEqual(report.dominant_intent, "maintenance")

    def test_intent_ratios(self):
        messages = [
            "catch-up: 1",
            "new stroke: thought",
            "add module_x with 10 tests",
            "update devlog",
        ]
        report = intent_report(messages)
        self.assertAlmostEqual(report.intent_ratios.get("maintenance", 0), 0.25)
        self.assertAlmostEqual(report.intent_ratios.get("content", 0), 0.25)
        self.assertAlmostEqual(report.intent_ratios.get("test", 0), 0.25)
        self.assertAlmostEqual(report.intent_ratios.get("meta", 0), 0.25)


class TestTrendOverTime(unittest.TestCase):
    """Test trend_over_time sliding window."""

    def test_empty_timeline(self):
        self.assertEqual(trend_over_time([]), [])

    def test_zero_window(self):
        self.assertEqual(trend_over_time([("abc", "msg")], window_size=0), [])

    def test_single_window(self):
        timeline = [
            ("a1", "add module_x with 10 tests"),
            ("a2", "new stroke: thought"),
            ("a3", "catch-up: batch"),
            ("a4", "update devlog"),
        ]
        result = trend_over_time(timeline, window_size=4)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0][0], 0)
        self.assertGreater(result[0][1], 0.0)

    def test_multiple_windows(self):
        timeline = [("h%d" % i, "catch-up: batch %d" % i) for i in range(20)]
        timeline += [("h%d" % i, "add module_%d with 10 tests" % i) for i in range(20)]
        result = trend_over_time(timeline, window_size=20)
        self.assertEqual(len(result), 2)
        # First window is all maintenance
        self.assertAlmostEqual(result[0][1], 0.0)
        # Second window is all test
        self.assertAlmostEqual(result[1][1], 1.0)

    def test_partial_last_window(self):
        timeline = [("h%d" % i, "new stroke: note %d" % i) for i in range(25)]
        result = trend_over_time(timeline, window_size=20)
        # Only one full window fits
        self.assertEqual(len(result), 1)


class TestCommitIntentReportDataclass(unittest.TestCase):
    """Test CommitIntentReport frozen dataclass properties."""

    def test_frozen(self):
        report = CommitIntentReport(
            counts={"content": 1},
            total=1,
            productivity=1.0,
            maintenance=0.0,
            verdict="highly_productive",
            dominant_intent="content",
            intent_ratios={"content": 1.0},
        )
        with self.assertRaises(AttributeError):
            report.total = 2  # type: ignore[misc]

    def test_is_healthy_boundary(self):
        report = CommitIntentReport(
            counts={"content": 1, "maintenance": 1},
            total=2,
            productivity=0.5,
            maintenance=0.45,
            verdict="moderate_overhead",
            dominant_intent="content",
            intent_ratios={"content": 0.5, "maintenance": 0.45},
        )
        # productivity >= 0.5 but maintenance > 0.4 → not healthy
        self.assertFalse(report.is_healthy)

    def test_summary_format(self):
        report = CommitIntentReport(
            counts={"content": 3, "maintenance": 1},
            total=4,
            productivity=0.75,
            maintenance=0.25,
            verdict="healthy",
            dominant_intent="content",
            intent_ratios={"content": 0.75, "maintenance": 0.25},
        )
        s = report.summary()
        self.assertIn("total=4", s)
        self.assertIn("productivity=0.75", s)
        self.assertIn("healthy", s)


if __name__ == "__main__":
    unittest.main()
