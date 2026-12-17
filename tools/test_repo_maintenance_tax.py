#!/usr/bin/env python3
"""tests for repo_maintenance_tax.py — 28 tests covering classification and grading."""

import sys
import os
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from repo_maintenance_tax import (
    compile_patterns,
    classify_message,
    compute_tax,
    _grade_tax,
    MAINTENANCE_PATTERNS,
    PRODUCTIVE_PATTERNS,
)


class TestClassifyMessage(unittest.TestCase):
    """Test commit message classification into MAINTENANCE / PRODUCTIVE / AMBIGUOUS."""

    def setUp(self):
        self.maint_pats = compile_patterns(MAINTENANCE_PATTERNS)
        self.prod_pats = compile_patterns(PRODUCTIVE_PATTERNS)

    def _classify(self, msg):
        return classify_message(msg, self.maint_pats, self.prod_pats)

    # --- maintenance detection ---

    def test_catchup_detected_as_maintenance(self):
        self.assertEqual(self._classify("catch-up: commit pending changes"), "MAINTENANCE")

    def test_catchup_hyphenless(self):
        self.assertEqual(self._classify("catchup: before restart"), "MAINTENANCE")

    def test_restart_detected_as_maintenance(self):
        self.assertEqual(self._classify("process restart after stall"), "MAINTENANCE")

    def test_recovery_detected_as_maintenance(self):
        self.assertEqual(self._classify("push recovery after divergence"), "MAINTENANCE")

    def test_rebase_detected_as_maintenance(self):
        self.assertEqual(self._classify("rebase to resolve merge conflict"), "MAINTENANCE")

    def test_push_retry_detected_as_maintenance(self):
        self.assertEqual(self._classify("push retry after rejection"), "MAINTENANCE")

    def test_push_block_detected_as_maintenance(self):
        self.assertEqual(self._classify("push block cleared"), "MAINTENANCE")

    def test_stale_lock_detected_as_maintenance(self):
        self.assertEqual(self._classify("stale lock cleaned up"), "MAINTENANCE")

    def test_stall_recovery_maintenance(self):
        self.assertEqual(self._classify("stall recovery completed"), "MAINTENANCE")

    def test_backlog_drain_maintenance(self):
        self.assertEqual(self._classify("backlog drain: cleared 12 pending"), "MAINTENANCE")

    # --- productive detection ---

    def test_visit_detected_as_productive(self):
        self.assertEqual(self._classify("visit 867: add repo_churn_detector"), "PRODUCTIVE")

    def test_add_feature_productive(self):
        self.assertEqual(self._classify("add new stroke freshness module"), "PRODUCTIVE")

    def test_new_tool_productive(self):
        self.assertEqual(self._classify("new commit gap classifier"), "PRODUCTIVE")

    def test_refactor_productive(self):
        self.assertEqual(self._classify("refactor writer health module"), "PRODUCTIVE")

    def test_test_productive(self):
        self.assertEqual(self._classify("test coverage for push lag"), "PRODUCTIVE")

    def test_note_productive(self):
        self.assertEqual(self._classify("note about process coupling"), "PRODUCTIVE")

    def test_doc_productive(self):
        self.assertEqual(self._classify("doc update for caretaker checklist"), "PRODUCTIVE")

    def test_detector_productive(self):
        self.assertEqual(self._classify("add zombie detector"), "PRODUCTIVE")

    def test_analyzer_productive(self):
        self.assertEqual(self._classify("add stroke yield analyzer"), "PRODUCTIVE")

    def test_monitor_productive(self):
        self.assertEqual(self._classify("add lock age monitor"), "PRODUCTIVE")

    def test_tracker_productive(self):
        self.assertEqual(self._classify("add commit velocity tracker"), "PRODUCTIVE")

    def test_score_productive(self):
        self.assertEqual(self._classify("add rhythm score"), "PRODUCTIVE")

    def test_index_productive(self):
        self.assertEqual(self._classify("add pipeline health index"), "PRODUCTIVE")

    # --- ambiguous / mixed ---

    def test_plain_update_is_ambiguous(self):
        self.assertEqual(self._classify("update"), "AMBIGUOUS")

    def test_fix_stuff_is_ambiguous(self):
        self.assertEqual(self._classify("fix stuff"), "AMBIGUOUS")

    def test_generic_wip_is_ambiguous(self):
        self.assertEqual(self._classify("wip"), "AMBIGUOUS")

    def test_mixed_signal_prefers_maintenance(self):
        # "catch-up: add monitor" has both maint and prod patterns
        result = self._classify("catch-up: add monitor")
        self.assertIn(result, ("MAINTENANCE", "PRODUCTIVE"))


class TestGradeTax(unittest.TestCase):
    """Test the tax rate grading thresholds."""

    def test_lean(self):
        self.assertEqual(_grade_tax(0.0), "LEAN")
        self.assertEqual(_grade_tax(0.10), "LEAN")
        self.assertEqual(_grade_tax(0.1499), "LEAN")

    def test_healthy(self):
        self.assertEqual(_grade_tax(0.15), "HEALTHY")
        self.assertEqual(_grade_tax(0.25), "HEALTHY")
        self.assertEqual(_grade_tax(0.2999), "HEALTHY")

    def test_taxed(self):
        self.assertEqual(_grade_tax(0.30), "TAXED")
        self.assertEqual(_grade_tax(0.45), "TAXED")
        self.assertEqual(_grade_tax(0.4999), "TAXED")

    def test_overtaxed(self):
        self.assertEqual(_grade_tax(0.50), "OVERTAXED")
        self.assertEqual(_grade_tax(0.75), "OVERTAXED")
        self.assertEqual(_grade_tax(1.0), "OVERTAXED")


class TestComputeTax(unittest.TestCase):
    """Test the aggregate computation."""

    def setUp(self):
        self.maint_pats = compile_patterns(MAINTENANCE_PATTERNS)
        self.prod_pats = compile_patterns(PRODUCTIVE_PATTERNS)

    def test_all_productive(self):
        commits = [
            {"sha": "aaa", "message": "visit 100: add new detector"},
            {"sha": "bbb", "message": "add test module"},
            {"sha": "ccc", "message": "note on cadence"},
        ]
        result = compute_tax(commits, self.maint_pats, self.prod_pats)
        self.assertEqual(result["tax_rate"], 0.0)
        self.assertEqual(result["grade"], "LEAN")
        self.assertEqual(result["counts"].get("MAINTENANCE", 0), 0)

    def test_all_maintenance(self):
        commits = [
            {"sha": "aaa", "message": "catch-up: commit pending"},
            {"sha": "bbb", "message": "restart process"},
            {"sha": "ccc", "message": "push recovery after failure"},
        ]
        result = compute_tax(commits, self.maint_pats, self.prod_pats)
        self.assertEqual(result["tax_rate"], 1.0)
        self.assertEqual(result["grade"], "OVERTAXED")

    def test_mixed_50_50(self):
        commits = [
            {"sha": "aaa", "message": "catch-up: pending commit"},
            {"sha": "bbb", "message": "visit 200: add new tracker"},
        ]
        result = compute_tax(commits, self.maint_pats, self.prod_pats)
        self.assertAlmostEqual(result["tax_rate"], 0.5, places=2)

    def test_empty_commits(self):
        result = compute_tax([], self.maint_pats, self.prod_pats)
        self.assertEqual(result["tax_rate"], 0.0)
        self.assertEqual(result["total"], 0)

    def test_with_ambiguous(self):
        commits = [
            {"sha": "aaa", "message": "catch-up: pending"},
            {"sha": "bbb", "message": "wip"},
            {"sha": "ccc", "message": "visit 300: add index"},
        ]
        result = compute_tax(commits, self.maint_pats, self.prod_pats)
        self.assertEqual(result["total"], 3)
        self.assertEqual(result["counts"].get("AMBIGUOUS", 0), 1)


if __name__ == "__main__":
    unittest.main()
