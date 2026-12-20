#!/usr/bin/env python3
"""Tests for commit_window_classifier.py — hourly window classification.

Covers:
    - Window construction and alignment
    - Commit assignment to windows
    - Classification logic (active, burst, quiet, idle, recovery)
    - Edge cases (empty repos, single commit, boundary commits)
    - CLI argument parsing and output formats
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from commit_window_classifier import (
    ACTIVE,
    BURST,
    QUIET,
    IDLE,
    RECOVERY,
    ACTIVE_MIN_COMMITS,
    BURST_CONCENTRATION,
    build_windows,
    assign_commits_to_windows,
    classify_window,
    analyse,
    format_table,
    get_commit_timestamps,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _dt(hours_ago: float, minutes: int = 0) -> datetime:
    """Create a datetime relative to now, `hours_ago` hours in the past."""
    now = datetime.now(timezone.utc)
    return now - timedelta(hours=hours_ago, minutes=minutes)


def _window_with_commits(timestamps: list[datetime]) -> dict:
    """Build a minimal window dict with pre-set commits."""
    if not timestamps:
        return {"start": _dt(1), "end": _dt(0), "commits": []}
    return {
        "start": min(timestamps) - timedelta(minutes=30),
        "end": max(timestamps) + timedelta(minutes=30),
        "commits": sorted(timestamps),
    }


# ---------------------------------------------------------------------------
# build_windows
# ---------------------------------------------------------------------------


class TestBuildWindows:
    """Time window construction."""

    def test_basic_24h_hourly(self):
        """24 hours with 60-min buckets → ~24 windows."""
        windows = build_windows(24.0, 60)
        assert len(windows) >= 24
        assert len(windows) <= 25  # alignment may add one

    def test_bucket_30(self):
        """24 hours with 30-min buckets → ~48 windows."""
        windows = build_windows(24.0, 30)
        assert len(windows) >= 48
        assert len(windows) <= 49

    def test_short_window(self):
        """2 hours with 60-min buckets → 2-3 windows."""
        windows = build_windows(2.0, 60)
        assert 2 <= len(windows) <= 3

    def test_windows_are_contiguous(self):
        """Each window's end equals the next window's start."""
        windows = build_windows(12.0, 60)
        for i in range(len(windows) - 1):
            assert windows[i]["end"] == windows[i + 1]["start"]

    def test_windows_cover_now(self):
        """Last window should extend to or past now."""
        now = datetime.now(timezone.utc)
        windows = build_windows(6.0, 60, now=now)
        assert windows[-1]["end"] >= now

    def test_windows_have_empty_commits(self):
        """Newly built windows should have no commits."""
        windows = build_windows(6.0, 60)
        for w in windows:
            assert w["commits"] == []

    def test_alignment(self):
        """Window start minutes should be aligned to bucket boundary."""
        windows = build_windows(6.0, 30)
        for w in windows:
            assert w["start"].minute % 30 == 0
            assert w["start"].second == 0


# ---------------------------------------------------------------------------
# assign_commits_to_windows
# ---------------------------------------------------------------------------


class TestAssignCommits:
    """Placing commits into their correct time windows."""

    def test_empty_commits(self):
        """No commits → all windows remain empty."""
        windows = build_windows(6.0, 60)
        assign_commits_to_windows(windows, [])
        total = sum(len(w["commits"]) for w in windows)
        assert total == 0

    def test_single_commit(self):
        """One commit falls into exactly one window."""
        now = datetime.now(timezone.utc)
        windows = build_windows(2.0, 60, now=now)
        commit = now - timedelta(hours=1, minutes=15)
        assign_commits_to_windows(windows, [commit])
        total = sum(len(w["commits"]) for w in windows)
        assert total == 1

    def test_multiple_commits_spread(self):
        """Commits spread across time go to different windows."""
        now = datetime.now(timezone.utc)
        windows = build_windows(3.0, 60, now=now)
        commits = [
            now - timedelta(hours=2, minutes=30),
            now - timedelta(hours=1, minutes=30),
            now - timedelta(minutes=30),
        ]
        assign_commits_to_windows(windows, commits)
        non_empty = sum(1 for w in windows if w["commits"])
        assert non_empty == 3

    def test_commits_at_boundary(self):
        """A commit exactly at window end goes to the next window."""
        now = datetime.now(timezone.utc)
        windows = build_windows(2.0, 60, now=now)
        # Place a commit at the exact end of the first window
        if len(windows) >= 2:
            boundary_commit = windows[0]["end"]
            assign_commits_to_windows(windows, [boundary_commit])
            # Should be in the second window (end is exclusive)
            assert boundary_commit not in windows[0]["commits"]

    def test_old_commit_before_window(self):
        """A commit older than all windows is ignored."""
        now = datetime.now(timezone.utc)
        windows = build_windows(2.0, 60, now=now)
        old_commit = now - timedelta(hours=10)
        assign_commits_to_windows(windows, [old_commit])
        total = sum(len(w["commits"]) for w in windows)
        assert total == 0


# ---------------------------------------------------------------------------
# classify_window
# ---------------------------------------------------------------------------


class TestClassifyWindow:
    """Window classification logic."""

    def test_idle_no_commits(self):
        """Zero commits → idle."""
        w = {"commits": []}
        assert classify_window(w) == IDLE

    def test_quiet_one_commit(self):
        """1 commit → quiet."""
        w = _window_with_commits([_dt(0.5)])
        assert classify_window(w) == QUIET

    def test_quiet_two_commits(self):
        """2 commits → quiet (below ACTIVE_MIN_COMMITS)."""
        w = _window_with_commits([_dt(0.5), _dt(0.3)])
        assert classify_window(w) == QUIET

    def test_active_spread_commits(self):
        """3+ commits spread evenly → active."""
        now = datetime.now(timezone.utc)
        base = now - timedelta(hours=1)
        commits = [
            base + timedelta(minutes=i * 15) for i in range(4)
        ]
        w = _window_with_commits(commits)
        assert classify_window(w) == ACTIVE

    def test_recovery_after_idle(self):
        """Commits present + previous window was idle → recovery."""
        w = _window_with_commits([_dt(0.5), _dt(0.3), _dt(0.1)])
        prev = {"commits": []}
        result = classify_window(w, prev_window=prev)
        assert result == RECOVERY

    def test_not_recovery_prev_had_commits(self):
        """Commits present + previous also had commits → not recovery."""
        w = _window_with_commits([_dt(0.5), _dt(0.3), _dt(0.1)])
        prev = {"commits": [_dt(1.5)]}
        result = classify_window(w, prev_window=prev)
        assert result != RECOVERY

    def test_burst_concentrated(self):
        """>60% of commits in first quarter of the window → burst."""
        now = datetime.now(timezone.utc)
        base = now - timedelta(minutes=50)
        # 10 commits: 7 in the first few seconds, 3 spread out
        early = [base + timedelta(seconds=i) for i in range(7)]
        late = [
            base + timedelta(minutes=20),
            base + timedelta(minutes=35),
            base + timedelta(minutes=48),
        ]
        w = _window_with_commits(early + late)
        result = classify_window(w)
        assert result == BURST

    def test_active_not_burst(self):
        """Commits evenly spread → active, not burst."""
        now = datetime.now(timezone.utc)
        base = now - timedelta(minutes=55)
        # 6 commits evenly spread over 55 minutes
        commits = [base + timedelta(minutes=i * 9) for i in range(6)]
        w = _window_with_commits(commits)
        result = classify_window(w)
        assert result == ACTIVE

    def test_idle_overrides_recovery_check(self):
        """Even if prev was idle, current with 0 commits is idle."""
        w = {"commits": []}
        prev = {"commits": []}
        assert classify_window(w, prev_window=prev) == IDLE

    def test_recovery_requires_prev_idle(self):
        """Recovery only triggers when prev window has exactly 0 commits."""
        w = _window_with_commits([_dt(0.5), _dt(0.3), _dt(0.1)])
        # Prev has 1 commit → not idle → not recovery
        prev = _window_with_commits([_dt(1.5)])
        result = classify_window(w, prev_window=prev)
        assert result != RECOVERY

    def test_exactly_three_commits_spread(self):
        """Exactly ACTIVE_MIN_COMMITS spread out → active."""
        now = datetime.now(timezone.utc)
        base = now - timedelta(minutes=50)
        commits = [
            base,
            base + timedelta(minutes=25),
            base + timedelta(minutes=49),
        ]
        w = _window_with_commits(commits)
        assert classify_window(w) == ACTIVE


# ---------------------------------------------------------------------------
# format_table
# ---------------------------------------------------------------------------


class TestFormatTable:
    """Human-readable table formatting."""

    def test_empty_results(self):
        result = format_table([])
        assert "No windows" in result

    def test_basic_output(self):
        """Table includes header and summary."""
        results = [
            {
                "start": "2026-12-20T08:00:00+00:00",
                "end": "2026-12-20T09:00:00+00:00",
                "commit_count": 5,
                "classification": ACTIVE,
            },
            {
                "start": "2026-12-20T09:00:00+00:00",
                "end": "2026-12-20T10:00:00+00:00",
                "commit_count": 0,
                "classification": IDLE,
            },
        ]
        output = format_table(results)
        assert "Commits" in output
        assert "Class" in output
        assert ACTIVE in output
        assert IDLE in output
        assert "Total windows: 2" in output

    def test_summary_percentages(self):
        """Summary includes counts and percentages per label."""
        results = [
            {"start": f"2026-12-20T{i:02d}:00:00+00:00",
             "end": f"2026-12-20T{i+1:02d}:00:00+00:00",
             "commit_count": 5 if i % 2 == 0 else 0,
             "classification": ACTIVE if i % 2 == 0 else IDLE}
            for i in range(4)
        ]
        output = format_table(results)
        assert "active" in output
        assert "idle" in output
        assert "50%" in output


# ---------------------------------------------------------------------------
# analyse (integration)
# ---------------------------------------------------------------------------


class TestAnalyse:
    """Full analysis pipeline integration."""

    def test_analyse_returns_list(self):
        """analyse() returns a list of window dicts."""
        results = analyse(hours=2.0, bucket_minutes=60)
        assert isinstance(results, list)
        assert len(results) >= 2

    def test_analyse_window_keys(self):
        """Each result dict has the expected keys."""
        results = analyse(hours=1.0, bucket_minutes=30)
        for r in results:
            assert "start" in r
            assert "end" in r
            assert "commit_count" in r
            assert "classification" in r

    def test_analyse_classifications_valid(self):
        """All classification labels are from the known set."""
        valid = {ACTIVE, BURST, QUIET, IDLE, RECOVERY}
        results = analyse(hours=6.0, bucket_minutes=60)
        for r in results:
            assert r["classification"] in valid

    def test_analyse_with_small_bucket(self):
        """Smaller buckets produce more windows."""
        results_60 = analyse(hours=2.0, bucket_minutes=60)
        results_30 = analyse(hours=2.0, bucket_minutes=30)
        assert len(results_30) >= len(results_60)


# ---------------------------------------------------------------------------
# get_commit_timestamps
# ---------------------------------------------------------------------------


class TestGetCommitTimestamps:
    """Git log timestamp extraction."""

    def test_returns_list(self):
        """Should return a list (possibly empty)."""
        result = get_commit_timestamps(Path(__file__).parent.parent, 24.0)
        assert isinstance(result, list)

    def test_timestamps_are_aware(self):
        """All returned datetimes should be timezone-aware."""
        result = get_commit_timestamps(Path(__file__).parent.parent, 48.0)
        for ts in result:
            assert ts.tzinfo is not None

    def test_nonexistent_repo(self, tmp_path):
        """Non-git directory returns empty list."""
        result = get_commit_timestamps(tmp_path, 24.0)
        assert result == []

    def test_sorted_oldest_first(self):
        """Timestamps should be sorted oldest first (ascending)."""
        result = get_commit_timestamps(Path(__file__).parent.parent, 48.0)
        if len(result) >= 2:
            for i in range(len(result) - 1):
                assert result[i] <= result[i + 1]


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


class TestCLI:
    """Command-line interface."""

    def test_help(self):
        result = subprocess.run(
            [sys.executable,
             str(Path(__file__).parent / "commit_window_classifier.py"),
             "--help"],
            capture_output=True, text=True,
        )
        assert result.returncode == 0
        assert "window" in result.stdout.lower() or "classify" in result.stdout.lower()

    def test_json_output(self):
        result = subprocess.run(
            [sys.executable,
             str(Path(__file__).parent / "commit_window_classifier.py"),
             "--hours", "2", "--json"],
            capture_output=True, text=True,
            cwd=str(Path(__file__).parent.parent),
        )
        assert result.returncode == 0
        data = json.loads(result.stdout)
        assert isinstance(data, list)
        if data:
            assert "classification" in data[0]

    def test_table_output(self):
        result = subprocess.run(
            [sys.executable,
             str(Path(__file__).parent / "commit_window_classifier.py"),
             "--hours", "2", "--bucket", "30"],
            capture_output=True, text=True,
            cwd=str(Path(__file__).parent.parent),
        )
        assert result.returncode == 0
        assert "Total windows" in result.stdout

    def test_nonexistent_repo(self, tmp_path):
        result = subprocess.run(
            [sys.executable,
             str(Path(__file__).parent / "commit_window_classifier.py"),
             "--repo", str(tmp_path)],
            capture_output=True, text=True,
        )
        assert result.returncode == 1


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
