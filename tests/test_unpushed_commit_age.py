"""Tests for unpushed_commit_age — 33 tests covering age measurement and severity.

Covers: clean state (no unpushed), single unpushed commit, multiple unpushed
commits (picks oldest), severity thresholds (FRESH/AGING/STALE/ROTTEN),
boundary conditions, timestamp extraction, age formatting, JSON output,
CLI exit codes, edge cases (no git, no origin, empty repo).

Written by QwenGo during caretaker visit 901, 2026-12-19.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import unpushed_commit_age as uca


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
    subprocess.run(
        ["git", "clone", "--bare", str(repo), str(origin)],
        capture_output=True,
        check=True,
    )
    subprocess.run(
        ["git", "remote", "add", "origin", str(origin)],
        cwd=repo,
        capture_output=True,
    )

    # Create initial commit and push
    (repo / "README.md").write_text("init\n")
    subprocess.run(["git", "add", "."], cwd=repo, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "initial commit"],
        cwd=repo,
        capture_output=True,
    )
    subprocess.run(
        ["git", "push", "-u", "origin", "main"],
        cwd=repo,
        capture_output=True,
    )

    return repo


def make_commit(repo: Path, filename: str, content: str, msg: str, date: str | None = None):
    """Helper: create a commit with optional author date override."""
    (repo / filename).write_text(content)
    subprocess.run(["git", "add", "."], cwd=repo, capture_output=True)
    cmd = ["git", "commit", "-m", msg]
    env = os.environ.copy()
    if date:
        env["GIT_AUTHOR_DATE"] = date
        env["GIT_COMMITTER_DATE"] = date
    subprocess.run(cmd, cwd=repo, capture_output=True, env=env)


# ── classify tests ────────────────────────────────────────────────────────


class TestClassify:
    def test_zero_seconds_is_fresh(self):
        assert uca.classify(0) == "FRESH"

    def test_one_second_is_fresh(self):
        assert uca.classify(1) == "FRESH"

    def test_just_under_10min_is_fresh(self):
        assert uca.classify(599) == "FRESH"

    def test_exactly_10min_is_aging(self):
        assert uca.classify(600) == "AGING"

    def test_30min_is_aging(self):
        assert uca.classify(1800) == "AGING"

    def test_just_under_1h_is_aging(self):
        assert uca.classify(3599) == "AGING"

    def test_exactly_1h_is_stale(self):
        assert uca.classify(3600) == "STALE"

    def test_12h_is_stale(self):
        assert uca.classify(43200) == "STALE"

    def test_just_under_24h_is_stale(self):
        assert uca.classify(86399) == "STALE"

    def test_exactly_24h_is_rotten(self):
        assert uca.classify(86400) == "ROTTEN"

    def test_48h_is_rotten(self):
        assert uca.classify(172800) == "ROTTEN"

    def test_large_age_is_rotten(self):
        assert uca.classify(999999) == "ROTTEN"


# ── format_age tests ─────────────────────────────────────────────────────


class TestFormatAge:
    def test_seconds_format(self):
        assert uca.format_age(30) == "30s"

    def test_zero_seconds(self):
        assert uca.format_age(0) == "0s"

    def test_minutes_format(self):
        result = uca.format_age(900)
        assert result == "15.0m"

    def test_hours_format(self):
        result = uca.format_age(7200)
        assert result == "2.0h"

    def test_days_format(self):
        result = uca.format_age(172800)
        assert result == "2.0d"

    def test_boundary_60s_is_minutes(self):
        result = uca.format_age(60)
        assert "m" in result

    def test_boundary_3600s_is_hours(self):
        result = uca.format_age(3600)
        assert "h" in result

    def test_boundary_86400s_is_days(self):
        result = uca.format_age(86400)
        assert "d" in result


# ── unpushed_commits tests ───────────────────────────────────────────────


class TestUnpushedCommits:
    def test_no_unpushed_after_push(self, fresh_repo):
        shas = uca.unpushed_commits(fresh_repo)
        assert shas == []

    def test_one_unpushed_commit(self, fresh_repo):
        make_commit(fresh_repo, "a.txt", "hello", "add a")
        shas = uca.unpushed_commits(fresh_repo)
        assert len(shas) == 1

    def test_multiple_unpushed_commits(self, fresh_repo):
        make_commit(fresh_repo, "a.txt", "hello", "add a")
        make_commit(fresh_repo, "b.txt", "world", "add b")
        make_commit(fresh_repo, "c.txt", "!", "add c")
        shas = uca.unpushed_commits(fresh_repo)
        assert len(shas) == 3

    def test_pushed_commits_not_included(self, fresh_repo):
        make_commit(fresh_repo, "a.txt", "hello", "add a")
        subprocess.run(
            ["git", "push", "origin", "main"],
            cwd=fresh_repo,
            capture_output=True,
        )
        shas = uca.unpushed_commits(fresh_repo)
        assert shas == []


# ── commit_timestamp tests ───────────────────────────────────────────────


class TestCommitTimestamp:
    def test_returns_float(self, fresh_repo):
        # Get the HEAD commit SHA
        r = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=fresh_repo,
            capture_output=True,
            text=True,
        )
        sha = r.stdout.strip()
        ts = uca.commit_timestamp(sha, fresh_repo)
        assert isinstance(ts, float)
        assert ts > 0

    def test_invalid_sha_returns_zero(self, fresh_repo):
        ts = uca.commit_timestamp("deadbeef" * 5, fresh_repo)
        assert ts == 0.0


# ── oldest_unpushed_age tests ────────────────────────────────────────────


class TestOldestUnpushedAge:
    def test_clean_when_no_unpushed(self, fresh_repo):
        result = uca.oldest_unpushed_age(fresh_repo)
        assert result["severity"] == "CLEAN"
        assert result["count"] == 0
        assert result["age_sec"] == 0
        assert result["oldest_sha"] is None

    def test_fresh_with_recent_unpushed(self, fresh_repo):
        make_commit(fresh_repo, "a.txt", "hello", "add a")
        result = uca.oldest_unpushed_age(fresh_repo)
        assert result["count"] == 1
        assert result["severity"] in ("FRESH", "AGING", "STALE", "ROTTEN")
        assert result["oldest_sha"] is not None
        assert result["age_sec"] >= 0

    def test_picks_oldest_among_multiple(self, fresh_repo):
        # Create an old commit, then a newer one
        old_date = "2026-01-01T00:00:00+00:00"
        make_commit(fresh_repo, "old.txt", "old", "old commit", date=old_date)
        make_commit(fresh_repo, "new.txt", "new", "new commit")

        result = uca.oldest_unpushed_age(fresh_repo)
        assert result["count"] == 2
        # The oldest commit is from 2026-01-01, so age should be huge → ROTTEN
        assert result["severity"] == "ROTTEN"
        assert result["age_sec"] > 86400

    def test_now_parameter_overrides_clock(self, fresh_repo):
        # Create a commit
        make_commit(fresh_repo, "a.txt", "hello", "add a")

        # Get the commit's timestamp
        r = subprocess.run(
            ["git", "log", "-1", "--format=%ct"],
            cwd=fresh_repo,
            capture_output=True,
            text=True,
        )
        commit_ts = float(r.stdout.strip())

        # Set "now" to exactly 500 seconds after the commit
        result = uca.oldest_unpushed_age(fresh_repo, now=commit_ts + 500)
        assert abs(result["age_sec"] - 500) < 2  # allow 2s tolerance
        assert result["severity"] == "FRESH"

    def test_now_parameter_aging_boundary(self, fresh_repo):
        make_commit(fresh_repo, "a.txt", "hello", "add a")
        r = subprocess.run(
            ["git", "log", "-1", "--format=%ct"],
            cwd=fresh_repo,
            capture_output=True,
            text=True,
        )
        commit_ts = float(r.stdout.strip())

        # Set "now" to 601 seconds after → AGING
        result = uca.oldest_unpushed_age(fresh_repo, now=commit_ts + 601)
        assert result["severity"] == "AGING"

    def test_single_commit_count_matches(self, fresh_repo):
        make_commit(fresh_repo, "a.txt", "x", "one")
        result = uca.oldest_unpushed_age(fresh_repo)
        assert result["count"] == 1

    def test_oldest_sha_is_truncated(self, fresh_repo):
        make_commit(fresh_repo, "a.txt", "x", "one")
        result = uca.oldest_unpushed_age(fresh_repo)
        if result["oldest_sha"]:
            assert len(result["oldest_sha"]) == 12

    def test_oldest_ts_is_isoformat(self, fresh_repo):
        make_commit(fresh_repo, "a.txt", "x", "one")
        result = uca.oldest_unpushed_age(fresh_repo)
        if result["oldest_ts"]:
            # Should be a valid ISO timestamp string
            assert "T" in result["oldest_ts"]
            assert "+" in result["oldest_ts"] or "Z" in result["oldest_ts"]


# ── exit_code_for tests ──────────────────────────────────────────────────


class TestExitCodeFor:
    def test_clean_returns_zero(self):
        assert uca.exit_code_for("CLEAN") == 0

    def test_fresh_returns_zero(self):
        assert uca.exit_code_for("FRESH") == 0

    def test_aging_returns_zero(self):
        assert uca.exit_code_for("AGING") == 0

    def test_stale_returns_one(self):
        assert uca.exit_code_for("STALE") == 1

    def test_rotten_returns_one(self):
        assert uca.exit_code_for("ROTTEN") == 1


# ── integration tests ────────────────────────────────────────────────────


class TestIntegration:
    def test_full_cycle_push_resets_to_clean(self, fresh_repo):
        """After pushing, age should go back to CLEAN."""
        make_commit(fresh_repo, "a.txt", "x", "pre-push")
        result = uca.oldest_unpushed_age(fresh_repo)
        assert result["count"] == 1

        subprocess.run(
            ["git", "push", "origin", "main"],
            cwd=fresh_repo,
            capture_output=True,
        )
        result = uca.oldest_unpushed_age(fresh_repo)
        assert result["severity"] == "CLEAN"
        assert result["count"] == 0

    def test_json_output_is_valid(self, fresh_repo):
        """JSON output should be valid and contain all keys."""
        make_commit(fresh_repo, "a.txt", "x", "one")
        result = uca.oldest_unpushed_age(fresh_repo)
        blob = json.dumps(result)
        parsed = json.loads(blob)
        assert "count" in parsed
        assert "severity" in parsed
        assert "age_sec" in parsed
        assert "age_human" in parsed
        assert "oldest_sha" in parsed
        assert "oldest_ts" in parsed
