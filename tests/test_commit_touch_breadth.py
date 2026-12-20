"""Tests for iamai/commit_touch_breadth.py — commit touch breadth analysis.

Covers top-level dir extraction, per-commit breadth, classification,
trend analysis, statistics, full report, and edge cases.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from iamai.commit_touch_breadth import (
    breadth_report,
    breadth_stats,
    breadth_trend,
    classify_breadth,
    classify_trend,
    commit_breadth,
    top_level_dir,
)


# ---------------------------------------------------------------------------
# top_level_dir
# ---------------------------------------------------------------------------

class TestTopLevelDir:
    def test_subdirectory(self):
        assert top_level_dir("src/main.py") == "src"

    def test_root_file(self):
        assert top_level_dir("README.md") == "."

    def test_nested_path(self):
        assert top_level_dir("tests/unit/test_foo.py") == "tests"

    def test_deeply_nested(self):
        assert top_level_dir("a/b/c/d/e.py") == "a"

    def test_empty_string(self):
        assert top_level_dir("") == "."

    def test_no_extension(self):
        assert top_level_dir("Makefile") == "."

    def test_dotfile(self):
        assert top_level_dir(".gitignore") == "."

    def test_directory_trailing_slash(self):
        # "dir/" has no file component but split on "/" gives "dir"
        assert top_level_dir("dir/") == "dir"


# ---------------------------------------------------------------------------
# commit_breadth
# ---------------------------------------------------------------------------

class TestCommitBreadth:
    def test_single_file(self):
        assert commit_breadth(["src/a.py"]) == 1

    def test_same_directory(self):
        assert commit_breadth(["src/a.py", "src/b.py", "src/c.py"]) == 1

    def test_two_directories(self):
        assert commit_breadth(["src/a.py", "tests/test_a.py"]) == 2

    def test_three_areas(self):
        files = ["src/a.py", "tests/test_a.py", "docs/api.md"]
        assert commit_breadth(files) == 3

    def test_root_file_counts(self):
        files = ["README.md", "src/a.py"]
        assert commit_breadth(files) == 2

    def test_empty_list(self):
        assert commit_breadth([]) == 0

    def test_all_root_files(self):
        files = ["README.md", "LICENSE", "setup.py"]
        assert commit_breadth(files) == 1  # all map to "."

    def test_many_areas(self):
        files = [
            "src/a.py", "tests/test_a.py", "docs/api.md",
            "tools/run.sh", "data/strokes.jsonl", "notes/x.md",
        ]
        assert commit_breadth(files) == 6

    def test_duplicates_ignored(self):
        files = ["src/a.py", "src/b.py", "src/a.py"]
        assert commit_breadth(files) == 1


# ---------------------------------------------------------------------------
# classify_breadth
# ---------------------------------------------------------------------------

class TestClassifyBreadth:
    def test_zero_is_empty(self):
        assert classify_breadth(0) == "empty"

    def test_negative_is_empty(self):
        assert classify_breadth(-1) == "empty"

    def test_one_is_narrow(self):
        assert classify_breadth(1) == "narrow"

    def test_two_is_focused(self):
        assert classify_breadth(2) == "focused"

    def test_three_is_broad(self):
        assert classify_breadth(3) == "broad"

    def test_four_is_broad(self):
        assert classify_breadth(4) == "broad"

    def test_five_is_sprawling(self):
        assert classify_breadth(5) == "sprawling"

    def test_large_is_sprawling(self):
        assert classify_breadth(20) == "sprawling"


# ---------------------------------------------------------------------------
# classify_trend
# ---------------------------------------------------------------------------

class TestClassifyTrend:
    def test_strong_tightening(self):
        assert classify_trend(-0.5) == "tightening"

    def test_boundary_tightening(self):
        assert classify_trend(-0.3) == "tightening"

    def test_stable_zero(self):
        assert classify_trend(0.0) == "stable"

    def test_stable_small_positive(self):
        assert classify_trend(0.2) == "stable"

    def test_stable_small_negative(self):
        assert classify_trend(-0.2) == "stable"

    def test_boundary_widening(self):
        assert classify_trend(0.3) == "widening"

    def test_strong_widening(self):
        assert classify_trend(1.5) == "widening"


# ---------------------------------------------------------------------------
# breadth_trend
# ---------------------------------------------------------------------------

class TestBreadthTrend:
    def test_widening(self):
        # early: [1,1,1] mean=1.0, late: [4,5,5] mean=4.67, delta=3.67
        breadths = [1, 1, 1, 2, 3, 4, 5, 5]
        result = breadth_trend(breadths, window_pct=0.3)
        assert result["label"] == "widening"
        assert result["delta"] > 0

    def test_tightening(self):
        # early: [5,5,5] mean=5.0, late: [1,1,1] mean=1.0
        breadths = [5, 5, 5, 3, 2, 1, 1, 1]
        result = breadth_trend(breadths, window_pct=0.3)
        assert result["label"] == "tightening"
        assert result["delta"] < 0

    def test_stable(self):
        breadths = [2, 2, 2, 2, 2, 2, 2, 2]
        result = breadth_trend(breadths)
        assert result["label"] == "stable"
        assert result["delta"] == 0.0

    def test_single_element(self):
        result = breadth_trend([3])
        assert result["label"] == "stable"
        assert result["early_count"] == 1

    def test_empty_list(self):
        result = breadth_trend([])
        assert result["label"] == "stable"
        assert result["early_mean"] == 0.0
        assert result["late_mean"] == 0.0

    def test_two_elements(self):
        result = breadth_trend([1, 5])
        assert "early_mean" in result
        assert "late_mean" in result
        assert "delta" in result

    def test_window_pct_respected(self):
        breadths = list(range(10))  # [0,1,2,...,9]
        result = breadth_trend(breadths, window_pct=0.5)
        # window = 5; early=[0,1,2,3,4] mean=2.0; late=[5,6,7,8,9] mean=7.0
        assert result["early_mean"] == 2.0
        assert result["late_mean"] == 7.0
        assert result["delta"] == 5.0

    def test_result_keys(self):
        result = breadth_trend([1, 2, 3])
        expected = {"early_mean", "late_mean", "delta", "label",
                    "early_count", "late_count"}
        assert expected == set(result.keys())


# ---------------------------------------------------------------------------
# breadth_stats
# ---------------------------------------------------------------------------

class TestBreadthStats:
    def test_basic(self):
        stats = breadth_stats([1, 2, 3, 4, 5])
        assert stats["count"] == 5
        assert stats["mean"] == 3.0
        assert stats["median"] == 3.0
        assert stats["min"] == 1
        assert stats["max"] == 5
        assert stats["stdev"] > 0

    def test_single_value(self):
        stats = breadth_stats([3])
        assert stats["count"] == 1
        assert stats["mean"] == 3.0
        assert stats["stdev"] == 0.0

    def test_empty(self):
        stats = breadth_stats([])
        assert stats["count"] == 0
        assert stats["mean"] == 0.0
        assert stats["distribution"] == {}

    def test_distribution(self):
        # [1, 1, 2, 3, 5] → narrow:2, focused:1, broad:1, sprawling:1
        stats = breadth_stats([1, 1, 2, 3, 5])
        dist = stats["distribution"]
        assert dist["narrow"] == 2
        assert dist["focused"] == 1
        assert dist["broad"] == 1
        assert dist["sprawling"] == 1

    def test_all_same(self):
        stats = breadth_stats([2, 2, 2, 2])
        assert stats["stdev"] == 0.0
        assert stats["mean"] == 2.0

    def test_result_keys(self):
        stats = breadth_stats([1, 2])
        expected = {"count", "mean", "median", "stdev", "min", "max",
                    "distribution"}
        assert expected == set(stats.keys())


# ---------------------------------------------------------------------------
# breadth_report
# ---------------------------------------------------------------------------

class TestBreadthReport:
    def _sample_commits(self):
        """Create sample commit data for testing."""
        return [
            ("abc001", ["src/a.py"]),
            ("abc002", ["src/a.py", "src/b.py"]),
            ("abc003", ["src/a.py", "tests/test_a.py"]),
            ("abc004", ["README.md"]),
            ("abc005", ["src/a.py", "tests/test_a.py", "docs/api.md"]),
            ("abc006", ["tools/run.sh"]),
            ("abc007", ["src/x.py", "src/y.py"]),
            ("abc008", ["src/a.py", "tests/test_a.py", "docs/guide.md",
                        "tools/deploy.sh", "data/output.json"]),
            ("abc009", ["notes/daily.md"]),
            ("abc010", ["src/main.py"]),
        ]

    def test_basic_report(self):
        report = breadth_report(self._sample_commits())
        assert report["commit_count"] == 10
        assert "stats" in report
        assert "trend" in report
        assert "broadest" in report

    def test_broadest_sorted_descending(self):
        report = breadth_report(self._sample_commits())
        breadths = [c["breadth"] for c in report["broadest"]]
        assert breadths == sorted(breadths, reverse=True)

    def test_broadest_max_five(self):
        report = breadth_report(self._sample_commits())
        assert len(report["broadest"]) <= 5

    def test_broadest_includes_hash(self):
        report = breadth_report(self._sample_commits())
        for entry in report["broadest"]:
            assert "hash" in entry
            assert "breadth" in entry
            assert "label" in entry

    def test_stats_consistent(self):
        commits = self._sample_commits()
        report = breadth_report(commits)
        # commit_count matches stats.count
        assert report["stats"]["count"] == report["commit_count"]

    def test_empty_input(self):
        report = breadth_report([])
        assert report["commit_count"] == 0
        assert report["broadest"] == []
        assert report["stats"]["count"] == 0

    def test_single_commit(self):
        commits = [("abc001", ["src/a.py", "tests/test_a.py"])]
        report = breadth_report(commits)
        assert report["commit_count"] == 1
        assert report["broadest"][0]["breadth"] == 2
        assert report["broadest"][0]["label"] == "focused"

    def test_all_narrow(self):
        commits = [
            (f"hash{i}", ["src/file.py"]) for i in range(10)
        ]
        report = breadth_report(commits)
        assert report["stats"]["distribution"].get("narrow", 0) == 10
        assert report["trend"]["label"] == "stable"

    def test_trend_detection_widening(self):
        # first 5 are narrow, last 5 are sprawling
        commits = []
        for i in range(5):
            commits.append((f"narrow{i}", ["src/a.py"]))
        for i in range(5):
            commits.append((f"broad{i}", [
                "src/a.py", "tests/t.py", "docs/d.md",
                "tools/t.sh", "data/d.json",
            ]))
        report = breadth_report(commits, window_pct=0.3)
        assert report["trend"]["label"] == "widening"


# ---------------------------------------------------------------------------
# Edge cases & integration
# ---------------------------------------------------------------------------

class TestEdgeCases:
    def test_very_long_path(self):
        long_path = "a/" + "/".join(["d"] * 50) + "/file.py"
        assert top_level_dir(long_path) == "a"

    def test_unicode_paths(self):
        assert top_level_dir("src/café.py") == "src"
        assert commit_breadth(["src/café.py", "tests/测试.py"]) == 2

    def test_windows_style_paths(self):
        # backslash is not a path separator on POSIX; treated as part of filename
        assert top_level_dir("src\\main.py") == "."

    def test_breadth_report_with_empty_commits(self):
        commits = [
            ("abc001", []),
            ("abc002", ["src/a.py"]),
            ("abc003", []),
        ]
        report = breadth_report(commits)
        assert report["commit_count"] == 3
        # empty commits have breadth 0
        assert report["stats"]["min"] == 0

    def test_classify_breadth_consistency(self):
        """All positive integers should produce a valid label."""
        valid = {"empty", "narrow", "focused", "broad", "sprawling"}
        for n in range(100):
            assert classify_breadth(n) in valid

    def test_classify_trend_consistency(self):
        """All floats should produce a valid label."""
        valid = {"tightening", "stable", "widening"}
        for d in [-10, -1, -0.3, -0.1, 0, 0.1, 0.3, 1, 10]:
            assert classify_trend(float(d)) in valid

    def test_trend_window_pct_one(self):
        """window_pct=1.0 means entire sequence for both windows."""
        breadths = [1, 2, 3, 4, 5]
        result = breadth_trend(breadths, window_pct=1.0)
        assert result["early_mean"] == result["late_mean"]
        assert result["delta"] == 0.0

    def test_large_breadth_value(self):
        files = [f"dir{i}/file.py" for i in range(100)]
        assert commit_breadth(files) == 100
        assert classify_breadth(100) == "sprawling"
