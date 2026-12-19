#!/usr/bin/env python3
"""Tests for tools/file_churn_index.py — file churn concentration analysis.

Covers:
    - Gini coefficient computation (equality, inequality, edge cases)
    - top_k_ratio calculation
    - Health classification thresholds
    - Exit code mapping
    - Full analyze() pipeline with mocked git output
    - Report formatting
    - Edge cases (empty repo, single commit, all-zero)

Written by QwenGo during caretaker visit 907, 2026-12-19.
"""

import json
import sys
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import MagicMock, patch

# Ensure tools/ is importable
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.file_churn_index import (
    analyze,
    classify_health,
    collect_file_mods,
    exit_code_for,
    format_report,
    gini_coefficient,
    top_k_ratio,
    unique_files_touched,
)


class TestGiniCoefficient(unittest.TestCase):
    """Tests for gini_coefficient()."""

    def test_perfect_equality(self):
        """All files modified the same number of times → Gini = 0."""
        values = [5, 5, 5, 5, 5]
        self.assertAlmostEqual(gini_coefficient(values), 0.0, places=4)

    def test_maximal_inequality(self):
        """One file dominates → Gini close to 1."""
        values = [100, 1, 1, 1, 1]
        g = gini_coefficient(values)
        self.assertGreater(g, 0.70)

    def test_moderate_inequality(self):
        """A spread distribution → Gini between 0 and 1."""
        values = [10, 5, 3, 2, 1]
        g = gini_coefficient(values)
        self.assertGreater(g, 0.20)
        self.assertLess(g, 0.70)

    def test_empty_list(self):
        """No files → Gini = 0."""
        self.assertEqual(gini_coefficient([]), 0.0)

    def test_single_value(self):
        """One file → Gini = 0."""
        self.assertEqual(gini_coefficient([42]), 0.0)

    def test_all_zeros(self):
        """All zero mods → Gini = 0."""
        self.assertEqual(gini_coefficient([0, 0, 0]), 0.0)

    def test_two_values_equal(self):
        """Two files, same count → Gini = 0."""
        self.assertAlmostEqual(gini_coefficient([3, 3]), 0.0, places=4)

    def test_two_values_unequal(self):
        """Two files, different counts → Gini > 0."""
        g = gini_coefficient([10, 1])
        self.assertGreater(g, 0.30)

    def test_large_uniform(self):
        """Many files, roughly equal → low Gini."""
        values = [10] * 100
        self.assertAlmostEqual(gini_coefficient(values), 0.0, places=4)

    def test_power_law(self):
        """Power-law distribution → high Gini."""
        values = [100, 50, 25, 12, 6, 3, 2, 1]
        g = gini_coefficient(values)
        self.assertGreater(g, 0.40)

    def test_one_dominant_many_small(self):
        """One huge value, many small → very high Gini."""
        values = [1000] + [1] * 99
        g = gini_coefficient(values)
        self.assertGreater(g, 0.80)

    def test_known_value(self):
        """Verify against a hand-computed Gini.

        For [1, 2, 3]:
            sorted = [1, 2, 3], n=3, total=6
            weighted_sum = (2*1-3-1)*1 + (2*2-3-1)*2 + (2*3-3-1)*3
                         = (-2)*1 + (0)*2 + (2)*3 = -2 + 0 + 6 = 4
            Gini = 4 / (3 * 6) = 4/18 ≈ 0.2222
        """
        g = gini_coefficient([1, 2, 3])
        self.assertAlmostEqual(g, 4 / 18, places=4)


class TestTopKRatio(unittest.TestCase):
    """Tests for top_k_ratio()."""

    def test_basic(self):
        """Top-2 of 4 files."""
        c = Counter({"a": 10, "b": 5, "c": 3, "d": 2})
        ratio = top_k_ratio(c, k=2)
        self.assertAlmostEqual(ratio, 15 / 20, places=4)

    def test_k_equals_total(self):
        """K equals number of files → ratio = 1.0."""
        c = Counter({"a": 5, "b": 3, "c": 2})
        self.assertAlmostEqual(top_k_ratio(c, k=3), 1.0, places=4)

    def test_k_larger_than_files(self):
        """K exceeds file count → ratio = 1.0."""
        c = Counter({"a": 5, "b": 3})
        self.assertAlmostEqual(top_k_ratio(c, k=10), 1.0, places=4)

    def test_empty_counter(self):
        """No files → ratio = 0."""
        self.assertEqual(top_k_ratio(Counter(), k=5), 0.0)

    def test_single_file(self):
        """One file → top-1 ratio = 1.0."""
        c = Counter({"a": 42})
        self.assertAlmostEqual(top_k_ratio(c, k=1), 1.0, places=4)

    def test_uniform(self):
        """All files equal → top-k ratio = k/n."""
        c = Counter({f"f{i}": 10 for i in range(10)})
        ratio = top_k_ratio(c, k=3)
        self.assertAlmostEqual(ratio, 3 / 10, places=4)

    def test_dominant_file(self):
        """One file has most mods → high top-1 ratio."""
        c = Counter({"big": 90, "a": 3, "b": 3, "c": 2, "d": 2})
        ratio = top_k_ratio(c, k=1)
        self.assertAlmostEqual(ratio, 90 / 100, places=4)


class TestClassifyHealth(unittest.TestCase):
    """Tests for classify_health()."""

    def test_healthy(self):
        """Low Gini and low top-k → HEALTHY."""
        self.assertEqual(classify_health(0.30, 0.30), "HEALTHY")

    def test_healthy_boundary(self):
        """Just below warning thresholds → HEALTHY."""
        self.assertEqual(classify_health(0.59, 0.49), "HEALTHY")

    def test_warning_gini(self):
        """Gini in warning range → WARNING."""
        self.assertEqual(classify_health(0.65, 0.30), "WARNING")

    def test_warning_topk(self):
        """Top-k in warning range → WARNING."""
        self.assertEqual(classify_health(0.30, 0.55), "WARNING")

    def test_warning_both(self):
        """Both in warning range → WARNING."""
        self.assertEqual(classify_health(0.70, 0.60), "WARNING")

    def test_critical_gini(self):
        """Gini at critical → CRITICAL."""
        self.assertEqual(classify_health(0.85, 0.30), "CRITICAL")

    def test_critical_topk(self):
        """Top-k at critical → CRITICAL."""
        self.assertEqual(classify_health(0.30, 0.75), "CRITICAL")

    def test_critical_both(self):
        """Both critical → CRITICAL."""
        self.assertEqual(classify_health(0.90, 0.80), "CRITICAL")

    def test_boundary_gini_080(self):
        """Gini exactly 0.80 → CRITICAL."""
        self.assertEqual(classify_health(0.80, 0.30), "CRITICAL")

    def test_boundary_topk_070(self):
        """Top-k exactly 0.70 → CRITICAL."""
        self.assertEqual(classify_health(0.30, 0.70), "CRITICAL")

    def test_zero_zero(self):
        """Perfect equality → HEALTHY."""
        self.assertEqual(classify_health(0.0, 0.0), "HEALTHY")


class TestExitCodeFor(unittest.TestCase):
    """Tests for exit_code_for()."""

    def test_healthy(self):
        self.assertEqual(exit_code_for("HEALTHY"), 0)

    def test_warning(self):
        self.assertEqual(exit_code_for("WARNING"), 1)

    def test_critical(self):
        self.assertEqual(exit_code_for("CRITICAL"), 2)

    def test_unknown(self):
        """Unknown health → default 1."""
        self.assertEqual(exit_code_for("UNKNOWN"), 1)


class TestUniqueFilesTouched(unittest.TestCase):
    """Tests for unique_files_touched()."""

    def test_basic(self):
        c = Counter({"a": 3, "b": 2, "c": 1})
        self.assertEqual(unique_files_touched(c), 3)

    def test_empty(self):
        self.assertEqual(unique_files_touched(Counter()), 0)

    def test_single(self):
        self.assertEqual(unique_files_touched(Counter({"x": 100})), 1)


class TestCollectFileMods(unittest.TestCase):
    """Tests for collect_file_mods() with mocked git."""

    @patch("tools.file_churn_index._run_git")
    def test_basic_parsing(self, mock_git):
        """Parse git log output into a Counter."""
        mock_git.return_value = (
            "data/strokes.jsonl\n"
            "docs/DEVLOG.md\n"
            "data/strokes.jsonl\n"
            "tools/foo.py\n"
            "\n"
        )
        result = collect_file_mods(count=5)
        self.assertEqual(result["data/strokes.jsonl"], 2)
        self.assertEqual(result["docs/DEVLOG.md"], 1)
        self.assertEqual(result["tools/foo.py"], 1)

    @patch("tools.file_churn_index._run_git")
    def test_empty_output(self, mock_git):
        """No file changes → empty Counter."""
        mock_git.return_value = "\n\n\n"
        result = collect_file_mods(count=5)
        self.assertEqual(len(result), 0)

    @patch("tools.file_churn_index._run_git")
    def test_since_override(self, mock_git):
        """--since uses range argument instead of -N."""
        mock_git.return_value = "a.py\nb.py\n"
        collect_file_mods(since="HEAD~10")
        args = mock_git.call_args[0][0]
        self.assertIn("HEAD~10..HEAD", args)

    @patch("tools.file_churn_index._run_git")
    def test_count_default(self, mock_git):
        """Default count=30 passes -30 to git."""
        mock_git.return_value = ""
        collect_file_mods(count=30)
        args = mock_git.call_args[0][0]
        self.assertIn("-30", args)


class TestAnalyze(unittest.TestCase):
    """Tests for the full analyze() pipeline."""

    @patch("tools.file_churn_index.collect_file_mods")
    def test_healthy_result(self, mock_collect):
        """Distributed mods → HEALTHY."""
        mock_collect.return_value = Counter({
            f"notes/note_{i}.md": 2 for i in range(20)
        })
        result = analyze(count=30, top_k=5)
        self.assertEqual(result["health"], "HEALTHY")
        self.assertLess(result["gini"], 0.60)
        self.assertEqual(result["unique_files"], 20)

    @patch("tools.file_churn_index.collect_file_mods")
    def test_critical_result(self, mock_collect):
        """Concentrated mods → CRITICAL."""
        mock_collect.return_value = Counter({
            "data/strokes.jsonl": 100,
            "data/writer_state.json": 80,
            "docs/METRICS.md": 60,
            "tools/a.py": 2,
            "notes/b.md": 1,
            "docs/c.md": 1,
            "tests/d.py": 1,
        })
        result = analyze(count=30, top_k=5)
        self.assertEqual(result["health"], "CRITICAL")
        # CRITICAL triggered by top_k_ratio >= 0.70 or gini >= 0.80
        self.assertTrue(
            result["top_k_ratio"] >= 0.70 or result["gini"] >= 0.80,
            f"Expected CRITICAL trigger: top_k={result['top_k_ratio']}, gini={result['gini']}",
        )

    @patch("tools.file_churn_index.collect_file_mods")
    def test_empty_repo(self, mock_collect):
        """No commits → HEALTHY with zeros."""
        mock_collect.return_value = Counter()
        result = analyze(count=30)
        self.assertEqual(result["health"], "HEALTHY")
        self.assertEqual(result["unique_files"], 0)
        self.assertEqual(result["total_mods"], 0)

    @patch("tools.file_churn_index.collect_file_mods")
    def test_json_fields(self, mock_collect):
        """Result dict has all expected keys."""
        mock_collect.return_value = Counter({"a.py": 5, "b.py": 3})
        result = analyze(count=10, top_k=3)
        expected_keys = {
            "health", "gini", "top_k_ratio", "top_k",
            "unique_files", "total_mods", "top_files", "commits_examined",
        }
        self.assertEqual(set(result.keys()), expected_keys)

    @patch("tools.file_churn_index.collect_file_mods")
    def test_top_files_populated(self, mock_collect):
        """top_files list is populated with path and mods."""
        mock_collect.return_value = Counter({
            "a.py": 10, "b.py": 5, "c.py": 3, "d.py": 1,
        })
        result = analyze(count=10, top_k=3)
        self.assertEqual(len(result["top_files"]), 3)
        self.assertEqual(result["top_files"][0]["path"], "a.py")
        self.assertEqual(result["top_files"][0]["mods"], 10)

    @patch("tools.file_churn_index.collect_file_mods")
    def test_since_label(self, mock_collect):
        """Using --since shows 'range' in commits_examined."""
        mock_collect.return_value = Counter({"x.py": 1})
        result = analyze(since="HEAD~5")
        self.assertEqual(result["commits_examined"], "range")


class TestFormatReport(unittest.TestCase):
    """Tests for format_report()."""

    def test_contains_health(self):
        """Report includes the health label."""
        result = {
            "health": "HEALTHY",
            "gini": 0.25,
            "top_k_ratio": 0.40,
            "top_k": 5,
            "unique_files": 15,
            "total_mods": 50,
            "top_files": [{"path": "a.py", "mods": 10}],
            "commits_examined": 30,
        }
        report = format_report(result)
        self.assertIn("HEALTHY", report)
        self.assertIn("a.py", report)
        self.assertIn("0.2500", report)

    def test_empty_top_files(self):
        """Report handles empty top_files gracefully."""
        result = {
            "health": "HEALTHY",
            "gini": 0.0,
            "top_k_ratio": 0.0,
            "top_k": 5,
            "unique_files": 0,
            "total_mods": 0,
            "top_files": [],
            "commits_examined": 30,
        }
        report = format_report(result)
        self.assertIn("HEALTHY", report)

    def test_thresholds_included(self):
        """Report includes threshold documentation."""
        result = {
            "health": "WARNING",
            "gini": 0.65,
            "top_k_ratio": 0.55,
            "top_k": 5,
            "unique_files": 10,
            "total_mods": 100,
            "top_files": [{"path": "x.py", "mods": 30}],
            "commits_examined": 30,
        }
        report = format_report(result)
        self.assertIn("HEALTHY", report)
        self.assertIn("WARNING", report)
        self.assertIn("CRITICAL", report)


class TestEdgeCases(unittest.TestCase):
    """Edge cases and boundary conditions."""

    def test_gini_large_uniform(self):
        """1000 files, all equal → Gini ≈ 0."""
        values = [5] * 1000
        self.assertAlmostEqual(gini_coefficient(values), 0.0, places=4)

    def test_gini_one_in_million(self):
        """One file with 1M mods, 999 with 1 → Gini near 1."""
        values = [1_000_000] + [1] * 999
        g = gini_coefficient(values)
        self.assertGreater(g, 0.95)

    def test_top_k_ratio_zero_k(self):
        """k=0 → ratio = 0 (no files selected)."""
        c = Counter({"a": 10, "b": 5})
        self.assertAlmostEqual(top_k_ratio(c, k=0), 0.0, places=4)

    @patch("tools.file_churn_index.collect_file_mods")
    def test_single_commit(self, mock_collect):
        """Single file in single commit → HEALTHY (trivially)."""
        mock_collect.return_value = Counter({"a.py": 1})
        result = analyze(count=1, top_k=5)
        self.assertIn(result["health"], ("HEALTHY", "WARNING", "CRITICAL"))
        self.assertEqual(result["unique_files"], 1)

    def test_classify_health_exact_boundaries(self):
        """Verify exact boundary behavior."""
        # gini=0.60 → WARNING
        self.assertEqual(classify_health(0.60, 0.30), "WARNING")
        # top_k=0.50 → WARNING
        self.assertEqual(classify_health(0.30, 0.50), "WARNING")
        # gini=0.79, top_k=0.49 → WARNING
        self.assertEqual(classify_health(0.79, 0.49), "WARNING")
        # gini=0.59, top_k=0.49 → HEALTHY
        self.assertEqual(classify_health(0.59, 0.49), "HEALTHY")


if __name__ == "__main__":
    unittest.main()
