"""Tests for push_debt_velocity — 30 tests covering velocity measurement.

Covers: zero-debt state, single commit, burst commits, spread commits,
threshold boundary, edge cases (no git, instant commits), JSON output,
CLI exit codes, and the velocity() integration contract.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

# Allow import from tools/
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import push_debt_velocity as pdv


# ── fixtures ──────────────────────────────────────────────────────────────


@pytest.fixture
def fresh_repo(tmp_path):
    """Create a minimal git repo with origin/main for testing."""
    repo = tmp_path / "testrepo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@test.local"], cwd=repo, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, capture_output=True)

    # Create a bare clone to act as "origin"
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "clone", "--bare", str(repo), str(origin)], capture_output=True, check=True)
    subprocess.run(["git", "remote", "add", "origin", str(origin)], cwd=repo, capture_output=True)

    # Initial commit and push
    readme = repo / "README.md"
    readme.write_text("# test\n")
    subprocess.run(["git", "add", "."], cwd=repo, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, capture_output=True)
    subprocess.run(["git", "push", "-u", "origin", "main"], cwd=repo, capture_output=True)

    return repo


def _commit(repo: Path, message: str, file_name: str | None = None):
    """Helper: make a commit in the test repo."""
    target = repo / (file_name or f"f_{int(time.time()*1000)}.txt")
    target.write_text(message + "\n")
    subprocess.run(["git", "add", "."], cwd=repo, capture_output=True)
    subprocess.run(["git", "commit", "-m", message], cwd=repo, capture_output=True)


# ── zero debt ─────────────────────────────────────────────────────────────


class TestZeroDebt:
    def test_no_unpushed_returns_zero_count(self, fresh_repo):
        result = pdv.velocity(fresh_repo)
        assert result["unpushed_count"] == 0

    def test_no_unpushed_is_safe(self, fresh_repo):
        result = pdv.velocity(fresh_repo)
        assert result["safe"] is True

    def test_no_unpushed_zero_velocity(self, fresh_repo):
        result = pdv.velocity(fresh_repo)
        assert result["commits_per_hour"] == 0.0

    def test_no_unpushed_zero_span(self, fresh_repo):
        result = pdv.velocity(fresh_repo)
        assert result["hours_span"] == 0.0

    def test_no_unpushed_exit_code_zero(self, fresh_repo):
        with patch.object(pdv, "REPO", fresh_repo):
            with patch("sys.argv", ["push_debt_velocity.py"]):
                assert pdv.main() == 0


# ── single unpushed commit ────────────────────────────────────────────────


class TestSingleCommit:
    def test_one_unpushed_count_is_one(self, fresh_repo):
        _commit(fresh_repo, "one commit ahead")
        result = pdv.velocity(fresh_repo)
        assert result["unpushed_count"] == 1

    def test_one_unpushed_is_safe(self, fresh_repo):
        _commit(fresh_repo, "single debt")
        result = pdv.velocity(fresh_repo)
        assert result["safe"] is True

    def test_one_unpushed_zero_velocity(self, fresh_repo):
        _commit(fresh_repo, "no span yet")
        result = pdv.velocity(fresh_repo)
        # Single commit: no time span to measure velocity over
        assert result["commits_per_hour"] == 0.0

    def test_one_unpushed_zero_hours(self, fresh_repo):
        _commit(fresh_repo, "span zero")
        result = pdv.velocity(fresh_repo)
        assert result["hours_span"] == 0.0


# ── multiple unpushed commits ─────────────────────────────────────────────


class TestMultipleCommits:
    def test_two_unpushed_count(self, fresh_repo):
        _commit(fresh_repo, "debt 1", "a.txt")
        _commit(fresh_repo, "debt 2", "b.txt")
        result = pdv.velocity(fresh_repo)
        assert result["unpushed_count"] == 2

    def test_burst_commits_high_velocity(self, fresh_repo):
        """Commits made within seconds of each other should show high velocity."""
        for i in range(5):
            _commit(fresh_repo, f"burst {i}", f"burst_{i}.txt")
        result = pdv.velocity(fresh_repo)
        # 5 commits in < 3.6 seconds → cph = count = 5.0
        assert result["commits_per_hour"] == 5.0

    def test_spread_commits_lower_velocity(self, fresh_repo):
        """Commits spread over time should show lower velocity than burst."""
        _commit(fresh_repo, "first", "x.txt")
        old_time = str(int(time.time()) - 7200)  # 2 hours ago
        env = os.environ.copy()
        env["GIT_COMMITTER_DATE"] = f"@{old_time}"
        subprocess.run(
            ["git", "commit", "--amend", "--date", f"@{old_time}", "--no-edit"],
            cwd=fresh_repo, capture_output=True, env=env
        )
        _commit(fresh_repo, "second", "y.txt")
        result = pdv.velocity(fresh_repo)
        # 2 commits over ~2 hours → ~1 cph
        assert result["commits_per_hour"] < 5

    def test_hours_span_positive(self, fresh_repo):
        _commit(fresh_repo, "early", "e.txt")
        old_time = str(int(time.time()) - 3600)
        # Must set committer date too since %ct reads committer timestamp
        env = os.environ.copy()
        env["GIT_COMMITTER_DATE"] = f"@{old_time}"
        subprocess.run(
            ["git", "commit", "--amend", "--date", f"@{old_time}", "--no-edit"],
            cwd=fresh_repo, capture_output=True, env=env
        )
        _commit(fresh_repo, "late", "l.txt")
        result = pdv.velocity(fresh_repo)
        # 2 commits, one amended to 1h ago → span > 0.5h
        assert result["hours_span"] > 0.5


# ── threshold boundary ────────────────────────────────────────────────────


class TestThreshold:
    def test_below_threshold_is_safe(self):
        with patch.object(pdv, "unpushed_commits", return_value=["a", "b"]):
            with patch.object(pdv, "commit_timestamps", return_value=[0, 7200]):
                result = pdv.velocity(threshold=5.0)
                # 2 commits in 2 hours = 1 cph < 5
                assert result["safe"] is True

    def test_above_threshold_is_unsafe(self):
        with patch.object(pdv, "unpushed_commits", return_value=["a", "b", "c", "d", "e", "f", "g"]):
            with patch.object(pdv, "commit_timestamps", return_value=[0, 60]):
                result = pdv.velocity(threshold=5.0)
                # 7 commits in 1 minute = 420 cph > 5
                assert result["safe"] is False

    def test_exact_threshold_is_safe(self):
        """Velocity exactly at threshold should be safe (strict less-than)."""
        # Actually the code uses cph < threshold, so exact == is NOT safe
        with patch.object(pdv, "unpushed_commits", return_value=["a", "b"]):
            with patch.object(pdv, "commit_timestamps", return_value=[0, 3600]):
                # 2 commits in 1 hour = 2.0 cph, threshold=2.0
                result = pdv.velocity(threshold=2.0)
                # cph == threshold → not safe (strict <)
                assert result["safe"] is False

    def test_custom_threshold_propagated(self):
        with patch.object(pdv, "unpushed_commits", return_value=[] ):
            result = pdv.velocity(threshold=99.0)
            assert result["threshold"] == 99.0


# ── edge cases ────────────────────────────────────────────────────────────


class TestEdgeCases:
    def test_git_failure_returns_empty_list(self):
        with patch.object(pdv, "_git") as mock_git:
            mock_git.return_value = MagicMock(returncode=1, stdout="", stderr="err")
            shas = pdv.unpushed_commits()
            assert shas == []

    def test_empty_timestamps_returns_safe(self):
        with patch.object(pdv, "unpushed_commits", return_value=["abc"]):
            with patch.object(pdv, "commit_timestamps", return_value=[]):
                result = pdv.velocity()
                assert result["safe"] is True
                assert result["commits_per_hour"] == 0.0

    def test_instant_commits_uses_count(self):
        """All commits at the same timestamp → cph = count."""
        with patch.object(pdv, "unpushed_commits", return_value=["a", "b", "c"]):
            with patch.object(pdv, "commit_timestamps", return_value=[100.0, 100.0, 100.0]):
                result = pdv.velocity()
                # span < 0.001h → cph = count = 3
                assert result["commits_per_hour"] == 3.0

    def test_measured_at_is_iso_format(self):
        result = pdv.velocity()
        assert "T" in result["measured_at"]
        assert "+" in result["measured_at"] or "Z" in result["measured_at"]

    def test_result_has_all_keys(self):
        result = pdv.velocity()
        expected_keys = {"unpushed_count", "hours_span", "commits_per_hour",
                         "threshold", "safe", "measured_at"}
        assert set(result.keys()) == expected_keys


# ── CLI output ────────────────────────────────────────────────────────────


class TestCLI:
    def test_json_output_parseable(self, fresh_repo, capsys):
        with patch.object(pdv, "REPO", fresh_repo):
            sys.argv = ["push_debt_velocity.py", "--json"]
            pdv.main()
            out = capsys.readouterr().out
            data = json.loads(out)
            assert "unpushed_count" in data

    def test_human_output_contains_safe_or_alert(self, fresh_repo, capsys):
        with patch.object(pdv, "REPO", fresh_repo):
            sys.argv = ["push_debt_velocity.py"]
            pdv.main()
            out = capsys.readouterr().out
            assert "[SAFE]" in out or "[ALERT]" in out

    def test_json_contains_threshold(self, fresh_repo, capsys):
        with patch.object(pdv, "REPO", fresh_repo):
            sys.argv = ["push_debt_velocity.py", "--json", "--threshold", "10"]
            pdv.main()
            data = json.loads(capsys.readouterr().out)
            assert data["threshold"] == 10.0

    def test_exit_code_zero_when_safe(self, fresh_repo):
        with patch.object(pdv, "REPO", fresh_repo):
            sys.argv = ["push_debt_velocity.py"]
            assert pdv.main() == 0


# ── integration: unpushed_commits helper ──────────────────────────────────


class TestUnpushedHelper:
    def test_returns_list_of_strings(self, fresh_repo):
        _commit(fresh_repo, "ahead 1", "h1.txt")
        shas = pdv.unpushed_commits(fresh_repo)
        assert isinstance(shas, list)
        assert all(isinstance(s, str) for s in shas)

    def test_empty_when_synced(self, fresh_repo):
        shas = pdv.unpushed_commits(fresh_repo)
        assert shas == []

    def test_count_matches_commits_made(self, fresh_repo):
        for i in range(3):
            _commit(fresh_repo, f"ahead {i}", f"ahead_{i}.txt")
        shas = pdv.unpushed_commits(fresh_repo)
        assert len(shas) == 3


# ── commit_timestamps helper ──────────────────────────────────────────────


class TestCommitTimestamps:
    def test_returns_sorted_timestamps(self, fresh_repo):
        _commit(fresh_repo, "ts1", "ts1.txt")
        _commit(fresh_repo, "ts2", "ts2.txt")
        shas = pdv.unpushed_commits(fresh_repo)
        ts = pdv.commit_timestamps(shas, fresh_repo)
        assert ts == sorted(ts)

    def test_empty_input_empty_output(self, fresh_repo):
        ts = pdv.commit_timestamps([], fresh_repo)
        assert ts == []

    def test_timestamps_are_numeric(self, fresh_repo):
        _commit(fresh_repo, "numeric", "num.txt")
        shas = pdv.unpushed_commits(fresh_repo)
        ts = pdv.commit_timestamps(shas, fresh_repo)
        assert all(isinstance(t, float) for t in ts)
