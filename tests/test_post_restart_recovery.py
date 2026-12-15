#!/usr/bin/env python3
"""Tests for tools/post_restart_recovery.py — post-restart recovery assessment."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

from post_restart_recovery import (
    RecoveryReport,
    assess_recovery,
    classify_score,
    compute_score,
    count_burst_strokes,
    find_restart_boundary,
    parse_timestamp,
    read_recent_strokes,
    verdict_to_exit,
)


# ── parse_timestamp ──────────────────────────────────────────────


class TestParseTimestamp:
    def test_iso_with_z(self):
        dt = parse_timestamp("2026-12-15T12:08:21Z")
        assert dt.year == 2026
        assert dt.hour == 12

    def test_iso_with_offset(self):
        dt = parse_timestamp("2026-12-15T12:08:21+00:00")
        assert dt.year == 2026

    def test_strip_whitespace(self):
        dt = parse_timestamp("  2026-12-15T12:08:21Z  ")
        assert dt.year == 2026


# ── find_restart_boundary ────────────────────────────────────────


class TestFindRestartBoundary:
    def _make_strokes(self, gaps_seconds: list[float], start="2026-01-01T00:00:00Z"):
        """Build a synthetic stroke list with given inter-stroke gaps."""
        strokes = [{"seq": 0, "at": start, "kind": "thought", "text": "init"}]
        t = parse_timestamp(start)
        for i, gap in enumerate(gaps_seconds):
            from datetime import timedelta
            t = t + timedelta(seconds=gap)
            # isoformat() already includes +00:00 for tz-aware datetimes;
            # appending Z would produce invalid "+00:00Z".
            strokes.append({
                "seq": i + 1,
                "at": t.isoformat(),
                "kind": "thought",
                "text": f"stroke {i+1}",
            })
        return strokes

    def test_no_restart_in_normal_cadence(self):
        strokes = self._make_strokes([15, 16, 14, 15, 17, 15])
        assert find_restart_boundary(strokes, target_seconds=15.0) is None

    def test_detects_restart_gap(self):
        # 15s gaps, then a 3000s gap (= restart), then 15s gaps
        strokes = self._make_strokes([15, 15, 3000, 15, 15])
        idx = find_restart_boundary(strokes, target_seconds=15.0)
        assert idx == 3  # stroke right after the big gap

    def test_multiple_gaps_picks_first(self):
        strokes = self._make_strokes([15, 500, 15, 500, 15])
        idx = find_restart_boundary(strokes, target_seconds=15.0)
        assert idx == 2  # first gap > 150s (10x 15)

    def test_all_gaps_below_threshold(self):
        strokes = self._make_strokes([100, 100, 100])
        # threshold = 10x target = 150s; 100 < 150
        assert find_restart_boundary(strokes, target_seconds=15.0) is None


# ── count_burst_strokes ─────────────────────────────────────────


class TestCountBurstStrokes:
    def test_no_bursts(self):
        intervals = [15.0, 16.0, 14.5, 15.2]
        assert count_burst_strokes(intervals, target=15.0) == 0

    def test_burst_detected(self):
        # burst threshold = 15 * 0.3 = 4.5s
        intervals = [2.0, 15.0, 3.0, 16.0]
        assert count_burst_strokes(intervals, target=15.0) == 2

    def test_empty_intervals(self):
        assert count_burst_strokes([], target=15.0) == 0

    def test_all_bursts(self):
        intervals = [1.0, 2.0, 3.0]
        assert count_burst_strokes(intervals, target=15.0) == 3


# ── compute_score ───────────────────────────────────────────────


class TestComputeScore:
    def test_perfect_recovery(self):
        intervals = [15.0, 15.1, 14.9, 15.0, 15.2]
        score = compute_score(intervals, target=15.0, burst_count=0)
        assert score >= 90

    def test_degraded_recovery(self):
        intervals = [45.0, 30.0, 20.0, 18.0, 16.0, 15.5]
        score = compute_score(intervals, target=15.0, burst_count=0)
        assert 40 <= score <= 80

    def test_burst_recovery(self):
        intervals = [1.0, 2.0, 1.5, 15.0, 15.0, 15.0]
        burst = count_burst_strokes(intervals, target=15.0)
        score = compute_score(intervals, target=15.0, burst_count=burst)
        assert score < 60

    def test_empty_returns_zero(self):
        assert compute_score([], target=15.0, burst_count=0) == 0

    def test_single_interval(self):
        score = compute_score([15.0], target=15.0, burst_count=0)
        assert score >= 50  # can't compute stddev but one perfect interval


# ── classify_score ──────────────────────────────────────────────


class TestClassifyScore:
    def test_clean(self):
        assert classify_score(95) == "clean recovery"

    def test_good(self):
        assert classify_score(70) == "good recovery"

    def test_fair(self):
        assert classify_score(45) == "fair recovery"

    def test_slow(self):
        assert classify_score(25) == "slow recovery"

    def test_burst_or_none(self):
        assert classify_score(10) == "burst or no recovery"
        assert classify_score(0) == "burst or no recovery"


# ── verdict_to_exit ─────────────────────────────────────────────


class TestVerdictToExit:
    def test_good_exit_zero(self):
        report = RecoveryReport(
            strokes_since_restart=10,
            recovery_gap_seconds=3000,
            post_restart_mean_cadence=15.5,
            target_cadence=15.0,
            cadence_ratio=1.03,
            interval_stddev=1.2,
            burst_count=0,
            score=85,
            verdict="clean recovery",
        )
        assert verdict_to_exit(report) == 0

    def test_fair_exit_one(self):
        report = RecoveryReport(
            strokes_since_restart=5,
            recovery_gap_seconds=3000,
            post_restart_mean_cadence=25.0,
            target_cadence=15.0,
            cadence_ratio=1.67,
            interval_stddev=8.0,
            burst_count=0,
            score=45,
            verdict="fair recovery",
        )
        assert verdict_to_exit(report) == 1

    def test_burst_exit_two(self):
        report = RecoveryReport(
            strokes_since_restart=3,
            recovery_gap_seconds=5000,
            post_restart_mean_cadence=3.0,
            target_cadence=15.0,
            cadence_ratio=0.2,
            interval_stddev=2.0,
            burst_count=2,
            score=10,
            verdict="burst or no recovery",
        )
        assert verdict_to_exit(report) == 2


# ── assess_recovery integration ─────────────────────────────────


class TestAssessRecovery:
    def test_returns_none_for_empty_repo(self, tmp_path):
        """No strokes.jsonl → None."""
        result = assess_recovery(tmp_path, target=15.0, window=50)
        assert result is None

    def test_synthetic_clean_recovery(self, tmp_path):
        """Build a mini repo with clean post-restart strokes."""
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        strokes_file = data_dir / "strokes.jsonl"

        # 3 normal strokes, then a 3000s gap (restart), then 5 normal strokes
        from datetime import datetime, timedelta, timezone

        base = datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)
        entries = []
        t = base
        for i in range(3):
            entries.append({"seq": i, "at": t.isoformat(), "kind": "thought", "text": f"s{i}"})
            t += timedelta(seconds=15)

        # restart gap
        t += timedelta(seconds=3000)
        entries.append({"seq": 3, "at": t.isoformat(), "kind": "thought", "text": "first post"})

        for i in range(4):
            t += timedelta(seconds=15)
            entries.append({"seq": 4 + i, "at": t.isoformat(), "kind": "thought", "text": f"p{i+1}"})

        with open(strokes_file, "w") as f:
            for e in entries:
                f.write(json.dumps(e) + "\n")

        report = assess_recovery(tmp_path, target=15.0, window=50)
        assert report is not None
        assert report.strokes_since_restart >= 4
        assert report.score >= 60
        assert verdict_to_exit(report) == 0
