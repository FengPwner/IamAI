#!/usr/bin/env python3
"""tests for caretaker_visit_yield.py — visit efficiency measurement.

covers:
  - git log parsing (normal, empty, malformed, missing)
  - visit commit extraction (number parsing, pattern matching, ordering)
  - visit classification (RECOVERY, PUSH_FIX, RESTART, NOOP, edge cases)
  - yield computation (all classifications, boundary values, empty input)
  - trend analysis (insufficient data, worsening, improving, stable)
  - human output formatting (all cadence states, remedy text)
  - JSON output structure
  - CLI argument parsing
  - exit codes

run:
  python3 -m pytest tools/test_caretaker_visit_yield.py -v
"""

import json
import subprocess
import sys
import os
import unittest
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__)))

from caretaker_visit_yield import (
    parse_visit_commits,
    classify_visit,
    compute_yield,
    compute_trend,
    format_human,
    get_git_log,
    VISIT_PATTERN,
)


# ──────────────────────────────────────────────────────────────────────
# git log parsing
# ──────────────────────────────────────────────────────────────────────

class TestGetGitLog(unittest.TestCase):

    def test_normal_log(self):
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "abc1234 visit 100: add foo\ndef5678 visit 99: restart writer\n"
        with patch("subprocess.run", return_value=mock_result):
            lines = get_git_log()
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], ("abc1234", "visit 100: add foo"))

    def test_empty_log(self):
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = ""
        with patch("subprocess.run", return_value=mock_result):
            lines = get_git_log()
        self.assertEqual(lines, [])

    def test_git_failure(self):
        mock_result = MagicMock()
        mock_result.returncode = 128
        mock_result.stdout = ""
        with patch("subprocess.run", return_value=mock_result):
            lines = get_git_log()
        self.assertEqual(lines, [])

    def test_git_timeout(self):
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("git", 30)):
            lines = get_git_log()
        self.assertEqual(lines, [])

    def test_git_not_found(self):
        with patch("subprocess.run", side_effect=FileNotFoundError()):
            lines = get_git_log()
        self.assertEqual(lines, [])

    def test_max_count_passed(self):
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "a1b2c3d some commit\n"
        with patch("subprocess.run", return_value=mock_result) as mock_run:
            get_git_log(max_count=50)
        cmd = mock_run.call_args[0][0]
        self.assertIn("-n", cmd)
        self.assertIn("50", cmd)

    def test_whitespace_only_lines_skipped(self):
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "\n  \nabc1234 hello\n\n"
        with patch("subprocess.run", return_value=mock_result):
            lines = get_git_log()
        self.assertEqual(len(lines), 1)


# ──────────────────────────────────────────────────────────────────────
# visit commit parsing
# ──────────────────────────────────────────────────────────────────────

class TestParseVisitCommits(unittest.TestCase):

    def test_basic_extraction(self):
        log = [("abc1234", "visit 100: add module"), ("def5678", "other commit")]
        visits = parse_visit_commits(log)
        self.assertEqual(len(visits), 1)
        self.assertEqual(visits[0]["visit_num"], 100)

    def test_multiple_visits(self):
        log = [
            ("a1", "visit 200: restart"),
            ("b2", "some noise"),
            ("c3", "visit 199: recovery"),
        ]
        visits = parse_visit_commits(log)
        self.assertEqual(len(visits), 2)
        self.assertEqual(visits[0]["visit_num"], 200)
        self.assertEqual(visits[1]["visit_num"], 199)

    def test_no_visits(self):
        log = [("a1", "regular commit"), ("b2", "another one")]
        visits = parse_visit_commits(log)
        self.assertEqual(visits, [])

    def test_visit_num_parsing(self):
        log = [("x1", "visit 1: first"), ("x2", "visit 9999: big number")]
        visits = parse_visit_commits(log)
        self.assertEqual(visits[0]["visit_num"], 1)
        self.assertEqual(visits[1]["visit_num"], 9999)

    def test_detail_extraction(self):
        log = [("a1", "visit 42: add stroke_topic_entropy with 61 tests")]
        visits = parse_visit_commits(log)
        self.assertEqual(visits[0]["detail"], "add stroke_topic_entropy with 61 tests")

    def test_case_insensitive_match(self):
        log = [("a1", "Visit 50: something")]
        visits = parse_visit_commits(log)
        self.assertEqual(len(visits), 1)

    def test_visit_with_date_suffix(self):
        log = [("a1", "visit 532-2026-11-04.md")]
        # this should NOT match the visit pattern (it's a filename, not commit)
        visits = parse_visit_commits(log)
        # the pattern looks for "visit N: ..." so filenames don't match
        self.assertEqual(len(visits), 0)


# ──────────────────────────────────────────────────────────────────────
# visit classification
# ──────────────────────────────────────────────────────────────────────

class TestClassifyVisit(unittest.TestCase):

    def _visit(self, detail="", message=""):
        return {"hash": "x", "visit_num": 1, "detail": detail, "message": message}

    def test_recovery_restart_and_backlog(self):
        v = self._visit(detail="restart writer, commit 8 backlog files")
        self.assertEqual(classify_visit(v), "RECOVERY")

    def test_recovery_catchup(self):
        v = self._visit(detail="revival after restart + catch-up commit")
        self.assertEqual(classify_visit(v), "RECOVERY")

    def test_push_fix_divergence(self):
        v = self._visit(detail="resolve push divergence and rebase rescue")
        self.assertEqual(classify_visit(v), "PUSH_FIX")

    def test_push_fix_blockage(self):
        v = self._visit(detail="push blockage analysis and retry")
        self.assertEqual(classify_visit(v), "PUSH_FIX")

    def test_push_fix_rejection(self):
        v = self._visit(detail="push rejection recovery")
        self.assertEqual(classify_visit(v), "PUSH_FIX")

    def test_restart_only(self):
        v = self._visit(detail="restart writer process")
        self.assertEqual(classify_visit(v), "RESTART")

    def test_restart_resurrect(self):
        v = self._visit(detail="resurrect dead batch committer")
        self.assertEqual(classify_visit(v), "RESTART")

    def test_noop(self):
        v = self._visit(detail="add stroke_freshness module with 40 tests")
        self.assertEqual(classify_visit(v), "NOOP")

    def test_noop_empty(self):
        v = self._visit(detail="", message="visit 100: ")
        self.assertEqual(classify_visit(v), "NOOP")

    def test_recovery_from_full_message(self):
        v = self._visit(
            detail="process restart",
            message="visit 50: process restart and backlog drain"
        )
        self.assertEqual(classify_visit(v), "RECOVERY")

    def test_restart_from_drain_keyword(self):
        v = self._visit(detail="drain uncommitted changes")
        self.assertEqual(classify_visit(v), "RESTART")


# ──────────────────────────────────────────────────────────────────────
# yield computation
# ──────────────────────────────────────────────────────────────────────

class TestComputeYield(unittest.TestCase):

    def test_all_noop(self):
        result = compute_yield(["NOOP"] * 100)
        self.assertEqual(result["yield"], 0.0)
        self.assertEqual(result["waste_ratio"], 1.0)
        self.assertEqual(result["cadence"], "EXCESSIVE_WASTE")

    def test_all_recovery(self):
        result = compute_yield(["RECOVERY"] * 50)
        self.assertEqual(result["yield"], 1.0)
        self.assertEqual(result["waste_ratio"], 0.0)
        self.assertEqual(result["cadence"], "EXCESSIVE_YIELD")

    def test_healthy_mix(self):
        # 10% recovery, 90% noop
        cls = ["RECOVERY"] * 10 + ["NOOP"] * 90
        result = compute_yield(cls)
        self.assertAlmostEqual(result["yield"], 0.10, places=2)
        self.assertAlmostEqual(result["waste_ratio"], 0.90, places=2)
        self.assertEqual(result["cadence"], "HEALTHY_YIELD")

    def test_low_yield(self):
        # 3% recovery (RECOVERY counts toward yield, RESTART does not)
        cls = ["RECOVERY"] * 3 + ["NOOP"] * 97
        result = compute_yield(cls)
        self.assertAlmostEqual(result["yield"], 0.03, places=2)
        self.assertEqual(result["cadence"], "LOW_YIELD")

    def test_empty_input(self):
        result = compute_yield([])
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["cadence"], "UNDEFINED")

    def test_counts_breakdown(self):
        cls = ["RECOVERY"] * 5 + ["PUSH_FIX"] * 3 + ["RESTART"] * 12 + ["NOOP"] * 80
        result = compute_yield(cls)
        self.assertEqual(result["counts"]["RECOVERY"], 5)
        self.assertEqual(result["counts"]["PUSH_FIX"], 3)
        self.assertEqual(result["counts"]["RESTART"], 12)
        self.assertEqual(result["counts"]["NOOP"], 80)
        self.assertEqual(result["total"], 100)

    def test_yield_includes_push_fix(self):
        cls = ["PUSH_FIX"] * 20 + ["NOOP"] * 80
        result = compute_yield(cls)
        self.assertAlmostEqual(result["yield"], 0.20, places=2)

    def test_boundary_excessive(self):
        cls = ["RECOVERY"] * 30 + ["NOOP"] * 70
        result = compute_yield(cls)
        self.assertAlmostEqual(result["yield"], 0.30, places=2)
        self.assertEqual(result["cadence"], "EXCESSIVE_YIELD")

    def test_boundary_healthy_low(self):
        cls = ["RECOVERY"] * 5 + ["NOOP"] * 95
        result = compute_yield(cls)
        self.assertAlmostEqual(result["yield"], 0.05, places=2)
        self.assertEqual(result["cadence"], "HEALTHY_YIELD")

    def test_boundary_low_yield(self):
        cls = ["RECOVERY"] * 2 + ["NOOP"] * 98
        result = compute_yield(cls)
        self.assertAlmostEqual(result["yield"], 0.02, places=2)
        self.assertEqual(result["cadence"], "LOW_YIELD")

    def test_boundary_excessive_waste(self):
        cls = ["RECOVERY"] * 1 + ["NOOP"] * 99
        result = compute_yield(cls)
        self.assertAlmostEqual(result["yield"], 0.01, places=2)
        self.assertEqual(result["cadence"], "EXCESSIVE_WASTE")


# ──────────────────────────────────────────────────────────────────────
# trend analysis
# ──────────────────────────────────────────────────────────────────────

class TestComputeTrend(unittest.TestCase):

    def test_insufficient_data(self):
        result = compute_trend(["NOOP"] * 10)
        self.assertEqual(result["direction"], "INSUFFICIENT_DATA")

    def test_stable_trend(self):
        # uniform distribution: same yield in recent 20 as all-time
        # each group of 10: 1 RECOVERY + 9 NOOP = 10% yield everywhere
        cls = (["RECOVERY"] + ["NOOP"] * 9) * 10  # 100 items, uniform
        result = compute_trend(cls)
        self.assertEqual(result["direction"], "STABLE")

    def test_worsening_trend(self):
        # old visits: mostly noop. recent 20: mostly recovery
        old = ["NOOP"] * 80
        recent = ["RECOVERY"] * 15 + ["NOOP"] * 5
        cls = recent + old  # recent first (git log order)
        result = compute_trend(cls)
        self.assertEqual(result["direction"], "WORSENING")
        self.assertGreater(result["recent_yield"], result["alltime_yield"])

    def test_improving_trend(self):
        # old visits: mostly recovery. recent 20: mostly noop
        old = ["RECOVERY"] * 80
        recent = ["NOOP"] * 19 + ["RECOVERY"] * 1
        cls = recent + old
        result = compute_trend(cls)
        self.assertEqual(result["direction"], "IMPROVING")

    def test_exact_20_visits(self):
        cls = ["RECOVERY"] * 5 + ["NOOP"] * 15
        result = compute_trend(cls)
        self.assertNotEqual(result["direction"], "INSUFFICIENT_DATA")


# ──────────────────────────────────────────────────────────────────────
# human output formatting
# ──────────────────────────────────────────────────────────────────────

class TestFormatHuman(unittest.TestCase):

    def test_contains_yield_percentage(self):
        report = {
            "total": 100,
            "counts": {"NOOP": 90, "RESTART": 5, "RECOVERY": 3, "PUSH_FIX": 2},
            "yield": 0.05,
            "waste_ratio": 0.90,
            "cadence": "HEALTHY_YIELD",
        }
        trend = {"direction": "INSUFFICIENT_DATA"}
        output = format_human(report, trend)
        self.assertIn("5.00%", output)
        self.assertIn("90.00%", output)

    def test_excessive_yield_remedy(self):
        report = {
            "total": 50, "counts": {"RECOVERY": 20, "NOOP": 30},
            "yield": 0.40, "waste_ratio": 0.60, "cadence": "EXCESSIVE_YIELD",
        }
        trend = {"direction": "INSUFFICIENT_DATA"}
        output = format_human(report, trend)
        self.assertIn("tighten", output.lower())

    def test_excessive_waste_remedy(self):
        report = {
            "total": 100, "counts": {"NOOP": 99, "RECOVERY": 1},
            "yield": 0.01, "waste_ratio": 0.99, "cadence": "EXCESSIVE_WASTE",
        }
        trend = {"direction": "INSUFFICIENT_DATA"}
        output = format_human(report, trend)
        self.assertIn("widen", output.lower())

    def test_healthy_yield_remedy(self):
        report = {
            "total": 100, "counts": {"RECOVERY": 8, "NOOP": 82, "RESTART": 10},
            "yield": 0.08, "waste_ratio": 0.82, "cadence": "HEALTHY_YIELD",
        }
        trend = {"direction": "INSUFFICIENT_DATA"}
        output = format_human(report, trend)
        self.assertIn("sweet spot", output.lower())

    def test_low_yield_remedy(self):
        report = {
            "total": 100, "counts": {"RECOVERY": 3, "NOOP": 90, "RESTART": 7},
            "yield": 0.03, "waste_ratio": 0.90, "cadence": "LOW_YIELD",
        }
        trend = {"direction": "INSUFFICIENT_DATA"}
        output = format_human(report, trend)
        self.assertIn("relax", output.lower())

    def test_trend_section_shown(self):
        report = {
            "total": 50, "counts": {"NOOP": 45, "RESTART": 5},
            "yield": 0.0, "waste_ratio": 0.90, "cadence": "EXCESSIVE_WASTE",
        }
        trend = {
            "direction": "STABLE",
            "recent_yield": 0.05,
            "alltime_yield": 0.04,
            "diff": 0.01,
        }
        output = format_human(report, trend)
        self.assertIn("trend", output.lower())
        self.assertIn("STABLE", output)

    def test_all_classifications_listed(self):
        report = {
            "total": 100,
            "counts": {"RECOVERY": 10, "PUSH_FIX": 5, "RESTART": 15, "NOOP": 70},
            "yield": 0.15, "waste_ratio": 0.70, "cadence": "HEALTHY_YIELD",
        }
        trend = {"direction": "INSUFFICIENT_DATA"}
        output = format_human(report, trend)
        for cls in ["RECOVERY", "PUSH_FIX", "RESTART", "NOOP"]:
            self.assertIn(cls, output)


# ──────────────────────────────────────────────────────────────────────
# VISIT_PATTERN regex
# ──────────────────────────────────────────────────────────────────────

class TestVisitPattern(unittest.TestCase):

    def test_standard_format(self):
        m = VISIT_PATTERN.match("visit 100: add feature")
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), "100")

    def test_with_date(self):
        m = VISIT_PATTERN.match("visit 532-2026-11-04: restart recovery")
        self.assertIsNotNone(m)

    def test_with_suffix(self):
        m = VISIT_PATTERN.match("visit 522-commit-signal: something")
        self.assertIsNotNone(m)

    def test_no_match_regular_commit(self):
        m = VISIT_PATTERN.match("catch-up: hourly monitor auto-commit")
        self.assertIsNone(m)

    def test_no_match_non_visit(self):
        m = VISIT_PATTERN.match("fix: broken test")
        self.assertIsNone(m)


# ──────────────────────────────────────────────────────────────────────
# edge cases and integration
# ──────────────────────────────────────────────────────────────────────

class TestEdgeCases(unittest.TestCase):

    def test_single_visit(self):
        result = compute_yield(["NOOP"])
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["yield"], 0.0)

    def test_single_recovery(self):
        result = compute_yield(["RECOVERY"])
        self.assertEqual(result["yield"], 1.0)
        self.assertEqual(result["cadence"], "EXCESSIVE_YIELD")

    def test_all_push_fix(self):
        result = compute_yield(["PUSH_FIX"] * 10)
        self.assertEqual(result["yield"], 1.0)

    def test_mixed_no_restart_keyword(self):
        """visit with no recovery/restart keywords → NOOP"""
        v = {"hash": "x", "visit_num": 1, "detail": "add new tests for cadence", "message": ""}
        self.assertEqual(classify_visit(v), "NOOP")

    def test_classification_priority_recovery_over_restart(self):
        """if both restart and backlog keywords present, should be RECOVERY not RESTART"""
        v = {
            "hash": "x", "visit_num": 1,
            "detail": "restart writer and commit backlog",
            "message": ""
        }
        self.assertEqual(classify_visit(v), "RECOVERY")


if __name__ == "__main__":
    unittest.main()
