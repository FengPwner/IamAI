"""Tests for scripts/repo_churn_detector.py — file churn detection."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest
import sys
import os

# Add project root to path so we can import the module
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from scripts.repo_churn_detector import (
    compute_repeat_touch_rate,
    compute_hot_file_concentration,
    compute_churn_depth,
    compute_progress_ratio,
    compute_churn_score,
    grade,
    top_churned_files,
    get_commit_file_lists,
    main,
)


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


def _make_commit_files(patterns: list[list[str]]) -> list[list[str]]:
    """Directly construct commit file lists for testing."""
    return patterns


# ===========================================================================
# compute_repeat_touch_rate
# ===========================================================================


class TestRepeatTouchRate:
    def test_empty(self):
        assert compute_repeat_touch_rate([]) == 0.0

    def test_no_repeats(self):
        """Every commit touches unique files."""
        commits = [
            ["a.py", "b.py"],
            ["c.py", "d.py"],
            ["e.py", "f.py"],
        ]
        assert compute_repeat_touch_rate(commits) == 0.0

    def test_all_repeats(self):
        """Every commit touches the same files."""
        commits = [
            ["a.py"],
            ["a.py"],
            ["a.py"],
        ]
        # First touch is new, 2nd and 3rd are repeats
        # 2 repeats / 3 total = 0.6667
        result = compute_repeat_touch_rate(commits)
        assert abs(result - 2 / 3) < 0.001

    def test_mixed(self):
        commits = [
            ["a.py", "b.py"],
            ["b.py", "c.py"],  # b is repeat, c is new
            ["c.py", "d.py"],  # c is repeat, d is new
        ]
        # Total: 6 touches, repeats: b(2nd), c(2nd) = 2
        result = compute_repeat_touch_rate(commits)
        assert abs(result - 2 / 6) < 0.001

    def test_single_commit(self):
        """Single commit has no repeats."""
        commits = [["a.py", "b.py", "c.py"]]
        assert compute_repeat_touch_rate(commits) == 0.0

    def test_many_files_same(self):
        """High churn scenario."""
        commits = [["a.py"] for _ in range(10)]
        result = compute_repeat_touch_rate(commits)
        assert abs(result - 9 / 10) < 0.001


# ===========================================================================
# compute_hot_file_concentration
# ===========================================================================


class TestHotFileConcentration:
    def test_empty(self):
        assert compute_hot_file_concentration([]) == 0.0

    def test_single_file(self):
        """Only one file touched — maximum concentration."""
        commits = [["a.py"], ["a.py"], ["a.py"]]
        result = compute_hot_file_concentration(commits)
        assert result == 1.0

    def test_uniform(self):
        """Every file touched exactly once — zero concentration."""
        commits = [["a.py"], ["b.py"], ["c.py"], ["d.py"]]
        result = compute_hot_file_concentration(commits)
        assert abs(result - 0.0) < 0.01

    def test_skewed(self):
        """One file dominates — high concentration."""
        commits = [
            ["a.py", "b.py"],
            ["a.py", "c.py"],
            ["a.py", "d.py"],
            ["a.py", "e.py"],
        ]
        result = compute_hot_file_concentration(commits)
        assert result > 0.3  # Should be significantly concentrated

    def test_two_files_equal(self):
        """Two files with equal touches."""
        commits = [["a.py"], ["b.py"], ["a.py"], ["b.py"]]
        result = compute_hot_file_concentration(commits)
        # Both touched twice — low Gini
        assert result < 0.1

    def test_empty_commits(self):
        """Commits with no files."""
        commits = [[], [], []]
        assert compute_hot_file_concentration(commits) == 0.0


# ===========================================================================
# compute_churn_depth
# ===========================================================================


class TestChurnDepth:
    def test_empty(self):
        assert compute_churn_depth([]) == 0.0

    def test_no_churn(self):
        """Each file touched once across N commits."""
        commits = [["a.py"], ["b.py"], ["c.py"]]
        result = compute_churn_depth(commits)
        assert abs(result - 1 / 3) < 0.001  # max_touches=1, window=3

    def test_full_churn(self):
        """Same file in every commit."""
        commits = [["a.py"] for _ in range(5)]
        result = compute_churn_depth(commits)
        assert result == 1.0  # 5/5

    def test_partial_churn(self):
        """One file touched in half the commits."""
        commits = [
            ["a.py", "x.py"],
            ["b.py"],
            ["a.py", "y.py"],
            ["c.py"],
        ]
        result = compute_churn_depth(commits)
        # a.py touched 2 times, window=4 → 2/4 = 0.5
        assert abs(result - 0.5) < 0.001

    def test_multiple_hot_files(self):
        """Two files both heavily churned."""
        commits = [
            ["a.py", "b.py"],
            ["a.py", "b.py"],
            ["a.py", "b.py"],
        ]
        result = compute_churn_depth(commits)
        assert result == 1.0  # Both at 3/3

    def test_empty_commits(self):
        commits = [[], [], []]
        assert compute_churn_depth(commits) == 0.0


# ===========================================================================
# compute_progress_ratio
# ===========================================================================


class TestProgressRatio:
    def test_empty(self):
        """No commits → perfect progress by convention."""
        assert compute_progress_ratio([]) == 1.0

    def test_all_progress(self):
        """Every file touched once — 100% progress."""
        commits = [["a.py"], ["b.py"], ["c.py"]]
        result = compute_progress_ratio(commits)
        assert result == 1.0  # All files ≤ 2 touches

    def test_no_progress(self):
        """All files churned heavily."""
        commits = [
            ["a.py", "b.py"],
            ["a.py", "b.py"],
            ["a.py", "b.py"],
            ["a.py", "b.py"],
        ]
        result = compute_progress_ratio(commits)
        assert result == 0.0  # Both files touched > 2 times

    def test_mixed(self):
        """Some files churned, some not."""
        commits = [
            ["a.py", "x.py"],
            ["a.py", "y.py"],
            ["a.py", "z.py"],
        ]
        # a.py: 3 touches (> 2), x/y/z: 1 touch each (≤ 2)
        # 3 out of 4 files are ≤ 2 → 0.75
        result = compute_progress_ratio(commits)
        assert abs(result - 0.75) < 0.001

    def test_boundary_two_touches(self):
        """Files touched exactly twice count as progress."""
        commits = [["a.py"], ["a.py"]]
        result = compute_progress_ratio(commits)
        assert result == 1.0  # a.py touched 2x, which is ≤ 2

    def test_empty_commits(self):
        commits = [[], [], []]
        assert compute_progress_ratio(commits) == 1.0


# ===========================================================================
# compute_churn_score
# ===========================================================================


class TestChurnScore:
    def test_clean_repo(self):
        """No churn at all."""
        commits = [["a.py"], ["b.py"], ["c.py"], ["d.py"]]
        scores = compute_churn_score(commits)
        assert scores["total_score"] <= 25
        assert scores["progress_ratio"] == 1.0

    def test_heavy_churn(self):
        """Same files everywhere."""
        commits = [["a.py"] for _ in range(10)]
        scores = compute_churn_score(commits)
        assert scores["total_score"] > 50
        assert scores["repeat_touch_rate"] > 0.8

    def test_score_structure(self):
        """Verify all expected keys are present."""
        commits = [["a.py", "b.py"], ["b.py", "c.py"]]
        scores = compute_churn_score(commits)
        expected_keys = {
            "repeat_touch_rate", "hot_file_concentration",
            "churn_depth", "progress_ratio",
            "score_repeat", "score_concentration",
            "score_depth", "score_progress",
            "total_score",
        }
        assert set(scores.keys()) == expected_keys

    def test_score_bounds(self):
        """Total score should be 0–100."""
        commits = [["a.py", "b.py"], ["c.py"], ["a.py"], ["d.py"]]
        scores = compute_churn_score(commits)
        assert 0 <= scores["total_score"] <= 100

    def test_empty(self):
        scores = compute_churn_score([])
        assert scores["total_score"] == 0.0


# ===========================================================================
# grade
# ===========================================================================


class TestGrade:
    def test_clean(self):
        assert grade(0) == "CLEAN"
        assert grade(10) == "CLEAN"
        assert grade(25) == "CLEAN"

    def test_mild(self):
        assert grade(26) == "MILD_CHURN"
        assert grade(40) == "MILD_CHURN"
        assert grade(50) == "MILD_CHURN"

    def test_heavy(self):
        assert grade(51) == "HEAVY_CHURN"
        assert grade(65) == "HEAVY_CHURN"
        assert grade(75) == "HEAVY_CHURN"

    def test_severe(self):
        assert grade(76) == "SEVERE_CHURN"
        assert grade(90) == "SEVERE_CHURN"
        assert grade(100) == "SEVERE_CHURN"

    def test_boundary_values(self):
        """Test exact boundary values."""
        assert grade(25.0) == "CLEAN"
        assert grade(25.01) == "MILD_CHURN"
        assert grade(50.0) == "MILD_CHURN"
        assert grade(50.01) == "HEAVY_CHURN"
        assert grade(75.0) == "HEAVY_CHURN"
        assert grade(75.01) == "SEVERE_CHURN"


# ===========================================================================
# top_churned_files
# ===========================================================================


class TestTopChurnedFiles:
    def test_empty(self):
        assert top_churned_files([]) == []

    def test_basic(self):
        commits = [
            ["a.py", "b.py"],
            ["a.py", "c.py"],
            ["a.py", "b.py"],
        ]
        result = top_churned_files(commits, 3)
        assert result[0] == ("a.py", 3)
        assert ("b.py", 2) in result

    def test_top_n_limit(self):
        commits = [[f"file{i}.py"] for i in range(10)]
        result = top_churned_files(commits, 3)
        assert len(result) == 3

    def test_all_equal(self):
        """All files touched once — order doesn't matter much."""
        commits = [["a.py"], ["b.py"], ["c.py"]]
        result = top_churned_files(commits, 5)
        assert len(result) == 3
        assert all(count == 1 for _, count in result)


# ===========================================================================
# get_commit_file_lists (integration-ish)
# ===========================================================================


class TestGetCommitFileLists:
    def test_bad_repo(self, tmp_path):
        """Non-existent repo returns empty."""
        result = get_commit_file_lists(str(tmp_path / "nonexistent"))
        assert result == []

    def test_real_repo(self, tmp_path):
        """Create a tiny git repo and verify parsing."""
        repo = tmp_path / "testrepo"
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

        # Create initial commit
        (repo / "a.py").write_text("# hello")
        subprocess.run(["git", "add", "."], cwd=repo, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", "initial"],
            cwd=repo, capture_output=True,
        )

        # Second commit
        (repo / "b.py").write_text("# world")
        subprocess.run(["git", "add", "."], cwd=repo, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", "add b"],
            cwd=repo, capture_output=True,
        )

        result = get_commit_file_lists(str(repo), window=5)
        assert len(result) == 2
        # Most recent first: b.py then a.py (root commit handled by --root flag)
        assert "b.py" in result[0]
        assert "a.py" in result[1]

    def test_root_commit_detection(self, tmp_path):
        """Root commit (first commit) should still list its files."""
        repo = tmp_path / "rootrepo"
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
        (repo / "init.py").write_text("# first")
        subprocess.run(["git", "add", "."], cwd=repo, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", "init"],
            cwd=repo, capture_output=True,
        )

        result = get_commit_file_lists(str(repo), window=5)
        assert len(result) == 1
        assert "init.py" in result[0]


# ===========================================================================
# Integration: full pipeline
# ===========================================================================


class TestIntegration:
    def test_full_clean_pipeline(self):
        """Pipeline on a clean repo should score low."""
        commits = [
            ["module_a.py", "test_a.py"],
            ["module_b.py", "test_b.py"],
            ["module_c.py", "test_c.py"],
            ["docs/readme.md"],
            ["scripts/deploy.sh"],
        ]
        scores = compute_churn_score(commits)
        g = grade(scores["total_score"])
        assert g in ("CLEAN", "MILD_CHURN")

    def test_full_churned_pipeline(self):
        """Pipeline on a churned repo should score high."""
        commits = [
            ["config.yaml", "main.py"],
            ["config.yaml", "main.py"],
            ["config.yaml", "main.py"],
            ["config.yaml", "main.py"],
            ["config.yaml", "main.py"],
        ]
        scores = compute_churn_score(commits)
        g = grade(scores["total_score"])
        assert g in ("HEAVY_CHURN", "SEVERE_CHURN")

    def test_iterative_development(self):
        """Realistic iterative work — mild churn expected."""
        commits = [
            ["feature.py", "test_feature.py"],
            ["feature.py", "utils.py"],           # Revisiting feature.py
            ["feature.py", "test_feature.py"],     # Fix tests
            ["docs/feature.md"],                   # Documentation
            ["feature.py", "integration_test.py"], # Polish
        ]
        scores = compute_churn_score(commits)
        g = grade(scores["total_score"])
        # Iterative work should be CLEAN or MILD_CHURN
        assert g in ("CLEAN", "MILD_CHURN")

    def test_bugfix_loop(self):
        """Developer stuck fixing the same bug repeatedly."""
        commits = [
            ["auth.py", "test_auth.py"],
            ["auth.py"],                            # Still broken
            ["auth.py", "test_auth.py"],           # Try again
            ["auth.py"],                            # Still broken
            ["auth.py", "test_auth.py", "config.py"],  # Desperate
        ]
        scores = compute_churn_score(commits)
        # auth.py touched 5 times in 5 commits → high depth
        assert scores["churn_depth"] == 1.0
        assert scores["repeat_touch_rate"] > 0.5


# ===========================================================================
# Edge cases
# ===========================================================================


class TestEdgeCases:
    def test_single_file_single_commit(self):
        """Single file in single commit: high concentration + depth (1/1) is expected.
        Total ~50 (MILD_CHURN) is reasonable — not a real churn signal, just a
        degenerate edge case where Gini and depth hit max with minimal data."""
        commits = [["a.py"]]
        scores = compute_churn_score(commits)
        assert scores["total_score"] <= 50  # MILD_CHURN territory
        assert scores["repeat_touch_rate"] == 0.0

    def test_many_files_one_commit(self):
        commits = [[f"file_{i}.py" for i in range(100)]]
        scores = compute_churn_score(commits)
        assert scores["repeat_touch_rate"] == 0.0
        assert scores["progress_ratio"] == 1.0

    def test_path_with_dirs(self):
        """Files with directory paths should work correctly."""
        commits = [
            ["src/auth/login.py", "tests/test_login.py"],
            ["src/auth/login.py", "src/auth/utils.py"],
            ["src/auth/login.py"],
        ]
        scores = compute_churn_score(commits)
        assert scores["churn_depth"] == 1.0  # login.py in all 3

    def test_identical_commits(self):
        """All commits touch the exact same set of files."""
        files = ["a.py", "b.py", "c.py"]
        commits = [files[:] for _ in range(10)]
        scores = compute_churn_score(commits)
        assert scores["total_score"] > 50  # Significant churn

    def test_gradually_expanding(self):
        """Each commit adds one new file."""
        commits = []
        for i in range(10):
            commits.append([f"file_{i}.py"])
        scores = compute_churn_score(commits)
        assert scores["repeat_touch_rate"] == 0.0
        assert scores["progress_ratio"] == 1.0

    def test_binary_files(self):
        """Binary file names (images, etc.) should work."""
        commits = [
            ["assets/logo.png", "assets/icon.svg"],
            ["assets/logo.png"],
            ["assets/banner.jpg"],
        ]
        scores = compute_churn_score(commits)
        assert 0 <= scores["total_score"] <= 100


# ===========================================================================
# CLI (main function)
# ===========================================================================


class TestMain:
    def test_json_output_structure(self, tmp_path, capsys):
        """Test JSON output has correct structure using a real tiny repo."""
        repo = tmp_path / "clirepo"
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
        (repo / "a.py").write_text("# init")
        subprocess.run(["git", "add", "."], cwd=repo, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", "init"],
            cwd=repo, capture_output=True,
        )

        with patch("sys.argv", ["repo_churn_detector.py", "--repo", str(repo), "--json"]):
            with pytest.raises(SystemExit) as exc_info:
                main()

        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert "scores" in data
        assert "grade" in data
        assert "top_churned_files" in data

    def test_no_commits_json(self, tmp_path, capsys):
        """Empty repo should produce error JSON."""
        repo = tmp_path / "emptyrepo"
        repo.mkdir()
        subprocess.run(["git", "init"], cwd=repo, capture_output=True)

        with patch("sys.argv", ["repo_churn_detector.py", "--repo", str(repo), "--json"]):
            with pytest.raises(SystemExit) as exc_info:
                main()
            assert exc_info.value.code == 2

        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert "error" in data
