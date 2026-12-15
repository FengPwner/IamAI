#!/usr/bin/env python3
"""Tests for iamai.commit_surface_area — commit subsystem breadth analysis."""

import json
import os
import subprocess
import tempfile
from unittest.mock import MagicMock, patch

import pytest

from iamai.commit_surface_area import (
    SUBSYSTEMS,
    TOTAL_SUBSYSTEMS,
    _classify_breadth,
    _classify_health,
    aggregate_breadth,
    classify_file,
    classify_subsystems,
    compute_surface_area,
    surface_area_from_git,
    surface_area_report,
)


# ---------------------------------------------------------------------------
# classify_file
# ---------------------------------------------------------------------------

class TestClassifyFile:
    def test_iamai_module(self):
        assert classify_file("iamai/batch.py") == "iamai"

    def test_iamai_nested(self):
        assert classify_file("iamai/sub/module.py") == "iamai"

    def test_tests_file(self):
        assert classify_file("tests/test_batch.py") == "tests"

    def test_notes_file(self):
        assert classify_file("notes/conventions.md") == "notes"

    def test_docs_file(self):
        assert classify_file("docs/DEVLOG.md") == "docs"

    def test_tools_file(self):
        assert classify_file("tools/run_both.sh") == "tools"

    def test_data_file(self):
        assert classify_file("data/strokes.jsonl") == "data"

    def test_root_file(self):
        assert classify_file("README.md") == "root"

    def test_root_config(self):
        assert classify_file(".gitignore") == "root"

    def test_unknown_dir_is_root(self):
        assert classify_file("random/file.txt") == "root"

    def test_empty_path(self):
        assert classify_file("") == "root"


# ---------------------------------------------------------------------------
# classify_subsystems
# ---------------------------------------------------------------------------

class TestClassifySubsystems:
    def test_single_subsystem(self):
        assert classify_subsystems(["iamai/a.py", "iamai/b.py"]) == {"iamai"}

    def test_multiple_subsystems(self):
        result = classify_subsystems(["iamai/a.py", "tests/test_a.py"])
        assert result == {"iamai", "tests"}

    def test_all_subsystems(self):
        files = [
            "iamai/a.py", "tests/t.py", "notes/n.md",
            "docs/d.md", "tools/s.sh", "data/d.jsonl", "README.md",
        ]
        result = classify_subsystems(files)
        assert result == {"iamai", "tests", "notes", "docs", "tools", "data", "root"}

    def test_empty(self):
        assert classify_subsystems([]) == set()

    def test_duplicates_collapsed(self):
        files = ["iamai/a.py", "iamai/b.py", "iamai/c.py"]
        assert classify_subsystems(files) == {"iamai"}


# ---------------------------------------------------------------------------
# compute_surface_area
# ---------------------------------------------------------------------------

class TestComputeSurfaceArea:
    def test_empty_files(self):
        result = compute_surface_area([])
        assert result["file_count"] == 0
        assert result["subsystems"] == []
        assert result["subsystem_count"] == 0
        assert result["breadth"] == 0.0
        assert result["label"] == "pinpoint"
        assert result["breakdown"] == {}

    def test_single_file(self):
        result = compute_surface_area(["iamai/a.py"])
        assert result["file_count"] == 1
        assert result["subsystem_count"] == 1
        assert result["subsystems"] == ["iamai"]
        expected_breadth = round(1 / TOTAL_SUBSYSTEMS, 4)
        assert result["breadth"] == expected_breadth

    def test_two_subsystems(self):
        result = compute_surface_area(["iamai/a.py", "tests/test_a.py"])
        assert result["subsystem_count"] == 2
        assert set(result["subsystems"]) == {"iamai", "tests"}

    def test_breakdown_counts(self):
        files = ["iamai/a.py", "iamai/b.py", "tests/test_a.py"]
        result = compute_surface_area(files)
        assert result["breakdown"]["iamai"] == 2
        assert result["breakdown"]["tests"] == 1

    def test_all_subsystems_breadth(self):
        files = [
            "iamai/a.py", "tests/t.py", "notes/n.md",
            "docs/d.md", "tools/s.sh", "data/d.jsonl", "R.md",
        ]
        result = compute_surface_area(files)
        assert result["subsystem_count"] == 7
        assert result["breadth"] == 1.0
        assert result["label"] == "sprawling"

    def test_breadth_bounded(self):
        result = compute_surface_area(["iamai/a.py"])
        assert 0.0 <= result["breadth"] <= 1.0

    def test_label_present(self):
        result = compute_surface_area(["iamai/a.py"])
        assert result["label"] in {
            "pinpoint", "focused", "spanning", "cross_cutting", "sprawling"
        }

    def test_field_completeness(self):
        result = compute_surface_area(["iamai/a.py"])
        expected_keys = {
            "file_count", "subsystems", "subsystem_count",
            "breadth", "label", "breakdown",
        }
        assert set(result.keys()) == expected_keys


# ---------------------------------------------------------------------------
# _classify_breadth
# ---------------------------------------------------------------------------

class TestClassifyBreadth:
    def test_pinpoint_zero(self):
        assert _classify_breadth(0.0) == "pinpoint"

    def test_pinpoint_boundary(self):
        assert _classify_breadth(0.15) == "pinpoint"

    def test_focused(self):
        assert _classify_breadth(0.2) == "focused"

    def test_focused_upper(self):
        assert _classify_breadth(0.3) == "focused"

    def test_spanning(self):
        assert _classify_breadth(0.4) == "spanning"

    def test_spanning_upper(self):
        assert _classify_breadth(0.5) == "spanning"

    def test_cross_cutting(self):
        assert _classify_breadth(0.6) == "cross_cutting"

    def test_cross_cutting_upper(self):
        assert _classify_breadth(0.7) == "cross_cutting"

    def test_sprawling(self):
        assert _classify_breadth(0.8) == "sprawling"

    def test_sprawling_max(self):
        assert _classify_breadth(1.0) == "sprawling"


# ---------------------------------------------------------------------------
# _classify_health
# ---------------------------------------------------------------------------

class TestClassifyHealth:
    def test_siloed(self):
        assert _classify_health(0.1) == "siloed"

    def test_siloed_boundary(self):
        assert _classify_health(0.19) == "siloed"

    def test_balanced(self):
        assert _classify_health(0.25) == "balanced"

    def test_balanced_upper(self):
        assert _classify_health(0.39) == "balanced"

    def test_integrated(self):
        assert _classify_health(0.45) == "integrated"

    def test_integrated_upper(self):
        assert _classify_health(0.59) == "integrated"

    def test_entangled(self):
        assert _classify_health(0.65) == "entangled"

    def test_entangled_max(self):
        assert _classify_health(1.0) == "entangled"


# ---------------------------------------------------------------------------
# aggregate_breadth
# ---------------------------------------------------------------------------

class TestAggregateBreadth:
    def test_empty(self):
        result = aggregate_breadth([])
        assert result["commit_count"] == 0
        assert result["avg_breadth"] == 0.0
        assert result["health"] == "empty"
        assert result["label_distribution"] == {}
        assert result["max_breadth"] == 0.0
        assert result["min_breadth"] == 0.0

    def test_single_commit(self):
        results = [compute_surface_area(["iamai/a.py"])]
        agg = aggregate_breadth(results)
        assert agg["commit_count"] == 1
        assert agg["avg_breadth"] == results[0]["breadth"]
        assert agg["max_breadth"] == results[0]["breadth"]
        assert agg["min_breadth"] == results[0]["breadth"]

    def test_average_calculation(self):
        r1 = compute_surface_area(["iamai/a.py"])
        r2 = compute_surface_area([
            "iamai/a.py", "tests/t.py", "notes/n.md",
            "docs/d.md", "tools/s.sh", "data/d.jsonl", "R.md",
        ])
        agg = aggregate_breadth([r1, r2])
        expected = round((r1["breadth"] + r2["breadth"]) / 2, 4)
        assert agg["avg_breadth"] == expected

    def test_max_min(self):
        r1 = compute_surface_area(["iamai/a.py"])  # narrow
        r2 = compute_surface_area([
            "iamai/a.py", "tests/t.py", "notes/n.md",
            "docs/d.md", "tools/s.sh", "data/d.jsonl", "R.md",
        ])  # wide
        agg = aggregate_breadth([r1, r2])
        assert agg["max_breadth"] == r2["breadth"]
        assert agg["min_breadth"] == r1["breadth"]

    def test_label_distribution(self):
        results = [
            compute_surface_area(["iamai/a.py"]),
            compute_surface_area(["iamai/b.py"]),
            compute_surface_area([
                "iamai/a.py", "tests/t.py", "notes/n.md",
                "docs/d.md", "tools/s.sh", "data/d.jsonl", "R.md",
            ]),
        ]
        agg = aggregate_breadth(results)
        assert "pinpoint" in agg["label_distribution"]
        assert agg["label_distribution"]["pinpoint"] == 2

    def test_health_label(self):
        results = [compute_surface_area(["iamai/a.py"]) for _ in range(5)]
        agg = aggregate_breadth(results)
        assert agg["health"] in {"siloed", "balanced", "integrated", "entangled"}

    def test_field_completeness(self):
        results = [compute_surface_area(["iamai/a.py"])]
        agg = aggregate_breadth(results)
        expected_keys = {
            "commit_count", "avg_breadth", "health",
            "label_distribution", "max_breadth", "min_breadth",
        }
        assert set(agg.keys()) == expected_keys


# ---------------------------------------------------------------------------
# surface_area_from_git (mocked)
# ---------------------------------------------------------------------------

class TestSurfaceAreaFromGit:
    def _mock_git(self, tmp_path, commits_and_files):
        """Create a mock git repo."""
        repo = tmp_path / "repo"
        repo.mkdir()
        subprocess.run(["git", "init"], cwd=repo, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "test@test.com"],
            cwd=repo, capture_output=True,
        )
        subprocess.run(
            ["git", "config", "user.name", "Test"],
            cwd=repo, capture_output=True,
        )
        for files in commits_and_files:
            for f in files:
                fp = repo / f
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_text("content")
            subprocess.run(["git", "add", "."], cwd=repo, capture_output=True)
            subprocess.run(
                ["git", "commit", "-m", "test commit"],
                cwd=repo, capture_output=True,
            )
        return str(repo)

    def test_basic(self, tmp_path):
        repo = self._mock_git(tmp_path, [
            ["iamai/a.py"],
            ["iamai/b.py", "tests/test_b.py"],
        ])
        results = surface_area_from_git(repo, count=10)
        assert len(results) == 2
        # Newest first
        assert results[0]["subsystem_count"] == 2
        assert results[1]["subsystem_count"] == 1

    def test_count_limit(self, tmp_path):
        repo = self._mock_git(tmp_path, [
            ["iamai/a.py"],
            ["iamai/b.py"],
            ["iamai/c.py"],
        ])
        results = surface_area_from_git(repo, count=2)
        assert len(results) == 2

    def test_empty_repo(self, tmp_path):
        repo = tmp_path / "empty"
        repo.mkdir()
        results = surface_area_from_git(str(repo), count=10)
        assert results == []

    def test_commit_sha_present(self, tmp_path):
        repo = self._mock_git(tmp_path, [["iamai/a.py"]])
        results = surface_area_from_git(repo, count=1)
        assert "commit" in results[0]
        assert len(results[0]["commit"]) == 12


# ---------------------------------------------------------------------------
# surface_area_report (mocked)
# ---------------------------------------------------------------------------

class TestSurfaceAreaReport:
    def test_no_commits(self, tmp_path):
        repo = tmp_path / "empty"
        repo.mkdir()
        report = surface_area_report(str(repo))
        assert "No commits" in report

    def test_report_format(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        subprocess.run(["git", "init"], cwd=repo, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "test@test.com"],
            cwd=repo, capture_output=True,
        )
        subprocess.run(
            ["git", "config", "user.name", "Test"],
            cwd=repo, capture_output=True,
        )
        fp = repo / "iamai" / "a.py"
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text("x = 1")
        subprocess.run(["git", "add", "."], cwd=repo, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", "init"],
            cwd=repo, capture_output=True,
        )
        report = surface_area_report(str(repo), count=5)
        assert "Commit Surface Area Report" in report
        assert "Average breadth" in report
        assert "Repo health" in report


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

class TestConstants:
    def test_total_subsystems_includes_root(self):
        assert TOTAL_SUBSYSTEMS == len(SUBSYSTEMS) + 1

    def test_subsystems_are_unique(self):
        prefixes = list(SUBSYSTEMS.values())
        assert len(prefixes) == len(set(prefixes))

    def test_subsystem_names_match_keys(self):
        for name in SUBSYSTEMS:
            assert classify_file(f"{name}/file.txt") == name


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------

class TestEdgeCases:
    def test_large_file_list(self):
        files = [f"iamai/mod_{i}.py" for i in range(500)]
        result = compute_surface_area(files)
        assert result["file_count"] == 500
        assert result["subsystem_count"] == 1
        assert result["breakdown"]["iamai"] == 500

    def test_mixed_known_and_unknown(self):
        files = ["iamai/a.py", "unknown/dir/file.txt", "README.md"]
        result = compute_surface_area(files)
        assert result["subsystem_count"] == 2  # iamai + root
        assert result["breakdown"]["root"] == 2

    def test_breadth_precision(self):
        result = compute_surface_area(["iamai/a.py"])
        # Should be 1/7 rounded to 4 decimal places
        expected = round(1 / TOTAL_SUBSYSTEMS, 4)
        assert result["breadth"] == expected

    def test_aggregate_single_pinpoint(self):
        results = [compute_surface_area(["iamai/a.py"])]
        agg = aggregate_breadth(results)
        assert agg["health"] == "siloed"

    def test_aggregate_all_sprawling(self):
        files = [
            "iamai/a.py", "tests/t.py", "notes/n.md",
            "docs/d.md", "tools/s.sh", "data/d.jsonl", "R.md",
        ]
        results = [compute_surface_area(files) for _ in range(5)]
        agg = aggregate_breadth(results)
        assert agg["health"] == "entangled"
