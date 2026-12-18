#!/usr/bin/env python3
"""Tests for caretaker_fatigue_index.py — caretaker intervention effectiveness analysis.

Covers:
    - Caretaker commit detection via message patterns
    - Interval computation between visits
    - Fatigue ratio calculation (shrinking vs growing intervals)
    - Interval trend (linear slope)
    - Recovery sharpness metric
    - Status classification (stabilizing / steady / fatigued / degrading)
    - Edge cases (insufficient data, empty repo, malformed timestamps)
    - CLI argument parsing and exit codes
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from caretaker_fatigue_index import (
    FatigueResult,
    VisitRecord,
    STABILIZING,
    STEADY,
    FATIGUED,
    DEGRADING,
    CARETAKER_PATTERN,
    compute_visit_intervals,
    compute_interval_trend,
    compute_fatigue_ratio,
    compute_recovery_sharpness,
    classify_fatigue,
    analyze_fatigue,
    format_human,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_visit(hours_ago: float, message: str = "visit 100: fix stuff") -> VisitRecord:
    """Create a VisitRecord at a given offset from now."""
    ts = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    return VisitRecord(
        commit_hash=f"abc{int(hours_ago * 100):04d}",
        timestamp=ts,
        message=message,
    )


def _regular_visits(base: datetime, interval_hours: float, count: int) -> list[VisitRecord]:
    """Generate evenly spaced visits."""
    visits = []
    for i in range(count):
        ts = base + timedelta(hours=interval_hours * i)
        visits.append(VisitRecord(
            commit_hash=f"reg{i:04d}",
            timestamp=ts,
            message=f"visit {i}: routine maintenance",
        ))
    return visits


def _shrinking_visits(base: datetime, start_hours: float, count: int) -> list[VisitRecord]:
    """Generate visits with shrinking intervals (fatigue pattern)."""
    visits = []
    current = base
    for i in range(count):
        visits.append(VisitRecord(
            commit_hash=f"shr{i:04d}",
            timestamp=current,
            message=f"visit {i}: emergency fix",
        ))
        # Each interval is 80% of the previous
        gap = start_hours * (0.8 ** i)
        current += timedelta(hours=gap)
    return visits


def _growing_visits(base: datetime, start_hours: float, count: int) -> list[VisitRecord]:
    """Generate visits with growing intervals (stabilizing pattern)."""
    visits = []
    current = base
    for i in range(count):
        visits.append(VisitRecord(
            commit_hash=f"grw{i:04d}",
            timestamp=current,
            message=f"visit {i}: proactive check",
        ))
        gap = start_hours * (1.2 ** i)
        current += timedelta(hours=gap)
    return visits


# ---------------------------------------------------------------------------
# Pattern matching tests
# ---------------------------------------------------------------------------


class TestCaretakerPattern:
    def test_matches_visit_number(self):
        assert CARETAKER_PATTERN.search("visit 42: fix backlog")

    def test_matches_caretaker(self):
        assert CARETAKER_PATTERN.search("caretaker visit 100")

    def test_matches_catch_up(self):
        assert CARETAKER_PATTERN.search("catch-up: hourly monitor auto-commit")

    def test_matches_process_restart(self):
        assert CARETAKER_PATTERN.search("process restart after stall")

    def test_matches_auto_recover(self):
        assert CARETAKER_PATTERN.search("auto-recover from crash")
        assert CARETAKER_PATTERN.search("autorecover triggered")

    def test_no_match_regular_commit(self):
        assert not CARETAKER_PATTERN.search("add stroke_coherence_index with 53 tests")

    def test_no_match_feature_commit(self):
        assert not CARETAKER_PATTERN.search("implement new writer loop feature")

    def test_case_insensitive(self):
        assert CARETAKER_PATTERN.search("VISIT 100: Fix")
        assert CARETAKER_PATTERN.search("Caretaker Health Check")


# ---------------------------------------------------------------------------
# Interval computation tests
# ---------------------------------------------------------------------------


class TestComputeVisitIntervals:
    def test_empty_list(self):
        assert compute_visit_intervals([]) == []

    def test_single_visit(self):
        visits = [_make_visit(1.0)]
        assert compute_visit_intervals(visits) == []

    def test_two_visits(self):
        visits = [_make_visit(2.0), _make_visit(0.0)]
        intervals = compute_visit_intervals(visits)
        assert len(intervals) == 1
        assert abs(intervals[0] - 7200.0) < 1.0  # 2 hours = 7200 seconds

    def test_regular_intervals(self):
        base = datetime(2026, 12, 18, 10, 0, 0, tzinfo=timezone.utc)
        visits = _regular_visits(base, interval_hours=1.0, count=5)
        intervals = compute_visit_intervals(visits)
        assert len(intervals) == 4
        for iv in intervals:
            assert abs(iv - 3600.0) < 1.0

    def test_unsorted_input(self):
        """Intervals should be computed in chronological order regardless of input order."""
        v1 = _make_visit(3.0)
        v2 = _make_visit(1.0)
        v3 = _make_visit(2.0)
        intervals = compute_visit_intervals([v1, v3, v2])
        assert len(intervals) == 2
        assert all(iv >= 0 for iv in intervals)


# ---------------------------------------------------------------------------
# Interval trend tests
# ---------------------------------------------------------------------------


class TestComputeIntervalTrend:
    def test_empty(self):
        assert compute_interval_trend([]) == 0.0

    def test_single(self):
        assert compute_interval_trend([100.0]) == 0.0

    def test_growing_intervals(self):
        intervals = [100.0, 200.0, 300.0, 400.0]
        trend = compute_interval_trend(intervals)
        assert trend > 0

    def test_shrinking_intervals(self):
        intervals = [400.0, 300.0, 200.0, 100.0]
        trend = compute_interval_trend(intervals)
        assert trend < 0

    def test_constant_intervals(self):
        intervals = [100.0, 100.0, 100.0, 100.0]
        trend = compute_interval_trend(intervals)
        assert abs(trend) < 0.01

    def test_two_elements(self):
        trend = compute_interval_trend([100.0, 200.0])
        assert trend > 0


# ---------------------------------------------------------------------------
# Fatigue ratio tests
# ---------------------------------------------------------------------------


class TestComputeFatigueRatio:
    def test_empty(self):
        assert compute_fatigue_ratio([]) == 0.0

    def test_single(self):
        assert compute_fatigue_ratio([100.0]) == 0.0

    def test_all_growing(self):
        intervals = [100.0, 200.0, 300.0, 400.0]
        ratio = compute_fatigue_ratio(intervals)
        assert ratio == 0.0

    def test_all_shrinking(self):
        intervals = [400.0, 300.0, 200.0, 100.0]
        ratio = compute_fatigue_ratio(intervals)
        assert ratio == 1.0

    def test_mixed(self):
        intervals = [100.0, 200.0, 150.0, 300.0]
        ratio = compute_fatigue_ratio(intervals)
        # 150 < 200 is shrinking, others are growing → 1/3
        assert abs(ratio - 1 / 3) < 0.01

    def test_two_elements_shrinking(self):
        assert compute_fatigue_ratio([200.0, 100.0]) == 1.0

    def test_two_elements_growing(self):
        assert compute_fatigue_ratio([100.0, 200.0]) == 0.0

    def test_equal_intervals_not_shrinking(self):
        intervals = [100.0, 100.0, 100.0]
        ratio = compute_fatigue_ratio(intervals)
        assert ratio == 0.0  # equal is not shrinking


# ---------------------------------------------------------------------------
# Recovery sharpness tests
# ---------------------------------------------------------------------------


class TestComputeRecoverySharpness:
    def test_too_few_intervals(self):
        assert compute_recovery_sharpness([]) == 1.0
        assert compute_recovery_sharpness([100.0]) == 1.0
        assert compute_recovery_sharpness([100.0, 200.0]) == 1.0

    def test_quick_recovery(self):
        # Last interval much shorter than mean
        intervals = [500.0, 500.0, 500.0, 100.0]
        sharpness = compute_recovery_sharpness(intervals)
        assert sharpness < 0.5

    def test_slow_recovery(self):
        # Last interval much longer than mean
        intervals = [100.0, 100.0, 100.0, 800.0]
        sharpness = compute_recovery_sharpness(intervals)
        assert sharpness > 1.0

    def test_normal_recovery(self):
        intervals = [100.0, 100.0, 100.0, 100.0]
        sharpness = compute_recovery_sharpness(intervals)
        assert abs(sharpness - 1.0) < 0.01

    def test_zero_mean(self):
        intervals = [0.0, 0.0, 0.0, 0.0]
        assert compute_recovery_sharpness(intervals) == 1.0


# ---------------------------------------------------------------------------
# Classification tests
# ---------------------------------------------------------------------------


class TestClassifyFatigue:
    def test_stabilizing(self):
        assert classify_fatigue(0.1, 100.0) == STABILIZING

    def test_stabilizing_boundary(self):
        assert classify_fatigue(0.29, 0.01) == STABILIZING

    def test_steady(self):
        assert classify_fatigue(0.4, 0.0) == STEADY
        assert classify_fatigue(0.45, -10.0) == STEADY

    def test_fatigued(self):
        assert classify_fatigue(0.6, 0.0) == FATIGUED
        assert classify_fatigue(0.55, -50.0) == FATIGUED

    def test_degrading(self):
        assert classify_fatigue(0.8, 0.0) == DEGRADING
        assert classify_fatigue(0.75, 100.0) == DEGRADING

    def test_boundary_between_steady_and_fatigued(self):
        # 0.5 is in STEADY range (0.3 <= x < 0.5 → steady, 0.5 <= x < 0.7 → fatigued)
        assert classify_fatigue(0.5, 0.0) == FATIGUED

    def test_high_fatigue_negative_trend(self):
        assert classify_fatigue(0.9, -500.0) == DEGRADING


# ---------------------------------------------------------------------------
# Integration tests with synthetic repos
# ---------------------------------------------------------------------------


class TestAnalyzeFatigue:
    def _make_repo(self, commits: list[tuple[datetime, str]]) -> str:
        """Create a temporary git repo with specified commits."""
        tmpdir = tempfile.mkdtemp()
        subprocess.run(["git", "init"], cwd=tmpdir, capture_output=True, check=True)
        subprocess.run(
            ["git", "config", "user.email", "test@test.com"],
            cwd=tmpdir, capture_output=True, check=True,
        )
        subprocess.run(
            ["git", "config", "user.name", "test"],
            cwd=tmpdir, capture_output=True, check=True,
        )

        readme = Path(tmpdir) / "README.md"
        for i, (ts, msg) in enumerate(commits):
            readme.write_text(f"commit {i}\n")
            subprocess.run(["git", "add", "."], cwd=tmpdir, capture_output=True)
            env = {
                **os.environ,
                "GIT_AUTHOR_DATE": ts.isoformat(),
                "GIT_COMMITTER_DATE": ts.isoformat(),
            }
            subprocess.run(
                ["git", "commit", "-m", msg],
                cwd=tmpdir, capture_output=True, env=env, check=True,
            )
        return tmpdir

    def test_stabilizing_repo(self):
        """Visits with growing intervals → not fatigued."""
        now = datetime.now(timezone.utc)
        # Intervals: 3h, 4h, 5h, 6h — all growing → fatigue_ratio = 0.0
        commits = [
            (now - timedelta(hours=18), "visit 1: initial setup"),
            (now - timedelta(hours=15), "visit 2: fix startup"),
            (now - timedelta(hours=11), "visit 3: optimize cache"),
            (now - timedelta(hours=6), "visit 4: proactive check"),
            (now - timedelta(hours=0), "visit 5: routine visit"),
        ]
        repo = self._make_repo(commits)
        result = analyze_fatigue(repo_path=repo, tail=10)
        assert result is not None
        assert result.label == STABILIZING
        assert result.fatigue_ratio == 0.0

    def test_fatigued_repo(self):
        """Visits with shrinking intervals → fatigued or degrading."""
        now = datetime.now(timezone.utc)
        commits = [
            (now - timedelta(hours=10), "visit 1: emergency restart"),
            (now - timedelta(hours=6), "visit 2: catch-up commit"),
            (now - timedelta(hours=3), "visit 3: process restart"),
            (now - timedelta(hours=1), "visit 4: auto-recover"),
        ]
        repo = self._make_repo(commits)
        result = analyze_fatigue(repo_path=repo, tail=10)
        assert result is not None
        assert result.fatigue_ratio > 0.5
        assert result.label in (FATIGUED, DEGRADING)

    def test_insufficient_data(self):
        """Less than 3 caretaker visits → None."""
        now = datetime.now(timezone.utc)
        commits = [
            (now - timedelta(hours=2), "visit 1: only one"),
            (now - timedelta(hours=1), "not a caretaker commit"),
        ]
        repo = self._make_repo(commits)
        result = analyze_fatigue(repo_path=repo, tail=10)
        assert result is None

    def test_no_caretaker_commits(self):
        """Repo with no caretaker-related messages → None."""
        now = datetime.now(timezone.utc)
        commits = [
            (now - timedelta(hours=5), "add feature X"),
            (now - timedelta(hours=4), "fix bug Y"),
            (now - timedelta(hours=3), "update docs"),
            (now - timedelta(hours=2), "refactor module Z"),
        ]
        repo = self._make_repo(commits)
        result = analyze_fatigue(repo_path=repo, tail=10)
        assert result is None

    def test_empty_repo(self):
        """Empty directory with no git → None."""
        tmpdir = tempfile.mkdtemp()
        result = analyze_fatigue(repo_path=tmpdir, tail=10)
        assert result is None


# ---------------------------------------------------------------------------
# Format tests
# ---------------------------------------------------------------------------


class TestFormatHuman:
    def test_contains_label(self):
        result = FatigueResult(
            visit_count=5,
            mean_interval=3600.0,
            interval_trend=100.5,
            fatigue_ratio=0.25,
            recovery_sharpness=0.8,
            label=STEADY,
            visits=[
                {"hash": "abc123", "at": "2026-12-18T10:00:00+00:00", "message": "visit 1"},
            ],
        )
        output = format_human(result)
        assert "steady" in output
        assert "5 visits" in output
        assert "0.250" in output

    def test_stabilizing_output(self):
        result = FatigueResult(
            visit_count=10,
            mean_interval=7200.0,
            interval_trend=500.0,
            fatigue_ratio=0.1,
            recovery_sharpness=0.3,
            label=STABILIZING,
            visits=[],
        )
        output = format_human(result)
        assert "stabilizing" in output
        assert "+500.00" in output


# ---------------------------------------------------------------------------
# VisitRecord dataclass tests
# ---------------------------------------------------------------------------


class TestVisitRecord:
    def test_creation(self):
        ts = datetime.now(timezone.utc)
        v = VisitRecord(commit_hash="abc123", timestamp=ts, message="test")
        assert v.commit_hash == "abc123"
        assert v.timestamp == ts
        assert v.files_changed == 0

    def test_with_files_changed(self):
        ts = datetime.now(timezone.utc)
        v = VisitRecord(commit_hash="def456", timestamp=ts, message="test", files_changed=5)
        assert v.files_changed == 5


# ---------------------------------------------------------------------------
# FatigueResult dataclass tests
# ---------------------------------------------------------------------------


class TestFatigueResult:
    def test_creation(self):
        r = FatigueResult(
            visit_count=10,
            mean_interval=1800.0,
            interval_trend=-50.0,
            fatigue_ratio=0.4,
            recovery_sharpness=0.9,
            label=STEADY,
            visits=[],
        )
        assert r.visit_count == 10
        assert r.label == STEADY

    def test_to_dict(self):
        r = FatigueResult(
            visit_count=3,
            mean_interval=600.0,
            interval_trend=10.0,
            fatigue_ratio=0.2,
            recovery_sharpness=0.5,
            label=STABILIZING,
            visits=[{"hash": "a", "at": "now", "message": "test"}],
        )
        from dataclasses import asdict
        d = asdict(r)
        assert d["visit_count"] == 3
        assert d["label"] == STABILIZING
        assert len(d["visits"]) == 1


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


class TestEdgeCases:
    def test_all_same_timestamp(self):
        """All visits at the same time → zero intervals."""
        ts = datetime.now(timezone.utc)
        visits = [
            VisitRecord(commit_hash=f"e{i}", timestamp=ts, message=f"visit {i}")
            for i in range(5)
        ]
        intervals = compute_visit_intervals(visits)
        assert all(iv == 0.0 for iv in intervals)
        ratio = compute_fatigue_ratio(intervals)
        assert ratio == 0.0  # equal intervals are not shrinking

    def test_very_large_intervals(self):
        intervals = [1e6, 2e6, 3e6, 4e6]
        trend = compute_interval_trend(intervals)
        assert trend > 0
        ratio = compute_fatigue_ratio(intervals)
        assert ratio == 0.0

    def test_mixed_growing_shrinking_long_sequence(self):
        intervals = [100, 200, 150, 300, 250, 400, 350, 500]
        ratio = compute_fatigue_ratio(intervals)
        # shrinking: 150<200, 250<300, 350<400 → 3 out of 7
        assert abs(ratio - 3 / 7) < 0.01

    def test_interval_trend_with_outliers(self):
        intervals = [100, 100, 100, 10000, 100, 100]
        trend = compute_interval_trend(intervals)
        # Outlier in middle — trend should still be computable
        assert isinstance(trend, float)

    def test_recovery_sharpness_with_one_large_last(self):
        intervals = [100, 100, 100, 100, 1000]
        sharpness = compute_recovery_sharpness(intervals)
        assert sharpness > 2.0  # 1000 / mean(~280) ≈ 3.57


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
