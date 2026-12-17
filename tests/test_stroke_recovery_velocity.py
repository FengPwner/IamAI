"""Tests for iamai.stroke_recovery_velocity."""

from __future__ import annotations

import pytest

from iamai.stroke_recovery_velocity import (
    best_grade,
    detect_stalls,
    grade_breakdown,
    needs_alert,
    recovery_grade,
    recovery_profile,
    recovery_report,
    recovery_trend,
    recovery_velocity,
    sliding_window_velocities,
    stall_duration,
    velocities_from_stalls,
    worst_grade,
)


# ---------------------------------------------------------------------------
# recovery_grade
# ---------------------------------------------------------------------------

class TestRecoveryGrade:
    def test_snap_zero(self):
        assert recovery_grade(0.0) == "snap"

    def test_snap_one(self):
        assert recovery_grade(1.0) == "snap"

    def test_snap_boundary(self):
        assert recovery_grade(1.49) == "snap"

    def test_elastic_at_threshold(self):
        assert recovery_grade(1.5) == "elastic"

    def test_elastic_mid(self):
        assert recovery_grade(2.5) == "elastic"

    def test_sluggish_at_threshold(self):
        assert recovery_grade(3.0) == "sluggish"

    def test_sluggish_mid(self):
        assert recovery_grade(4.0) == "sluggish"

    def test_dead_at_threshold(self):
        assert recovery_grade(5.0) == "dead"

    def test_dead_high(self):
        assert recovery_grade(50.0) == "dead"

    def test_negative_clamps_to_snap(self):
        assert recovery_grade(-1.0) == "snap"


# ---------------------------------------------------------------------------
# stall_duration
# ---------------------------------------------------------------------------

class TestStallDuration:
    def test_normal(self):
        assert stall_duration(100, 200) == 100.0

    def test_zero_gap(self):
        assert stall_duration(50, 50) == 0.0

    def test_reversed_clamps(self):
        assert stall_duration(200, 100) == 0.0

    def test_large_gap(self):
        assert stall_duration(0, 86400) == 86400.0

    def test_float_precision(self):
        result = stall_duration(1.1, 2.3)
        assert abs(result - 1.2) < 1e-9

    def test_negative_start(self):
        assert stall_duration(-10, 10) == 20.0


# ---------------------------------------------------------------------------
# recovery_velocity
# ---------------------------------------------------------------------------

class TestRecoveryVelocity:
    def test_one_cadence(self):
        assert recovery_velocity(15, 15) == 1.0

    def test_two_cadences(self):
        assert recovery_velocity(30, 15) == 2.0

    def test_zero_stall(self):
        assert recovery_velocity(0, 15) == 0.0

    def test_zero_cadence(self):
        assert recovery_velocity(100, 0) == 0.0

    def test_negative_cadence(self):
        assert recovery_velocity(100, -5) == 0.0

    def test_fractional(self):
        assert round(recovery_velocity(7, 3), 4) == 2.3333

    def test_large_stall(self):
        assert recovery_velocity(3600, 15) == 240.0

    def test_small_cadence(self):
        assert recovery_velocity(10, 0.5) == 20.0


# ---------------------------------------------------------------------------
# detect_stalls
# ---------------------------------------------------------------------------

class TestDetectStalls:
    def test_no_stalls(self):
        ts = [0, 15, 30, 45, 60]
        assert detect_stalls(ts, threshold=120) == []

    def test_single_stall(self):
        ts = [0, 15, 30, 3600, 3615]
        stalls = detect_stalls(ts, threshold=120)
        assert len(stalls) == 1
        assert stalls[0]["gap_start"] == 30.0
        assert stalls[0]["gap_end"] == 3600.0
        assert stalls[0]["duration"] == 3570.0

    def test_multiple_stalls(self):
        ts = [0, 15, 3600, 3615, 7200, 7215]
        stalls = detect_stalls(ts, threshold=120)
        assert len(stalls) == 2

    def test_empty_timestamps(self):
        assert detect_stalls([], threshold=120) == []

    def test_single_timestamp(self):
        assert detect_stalls([100], threshold=120) == []

    def test_threshold_boundary(self):
        ts = [0, 120]
        assert detect_stalls(ts, threshold=120) == []

    def test_threshold_just_over(self):
        ts = [0, 121]
        stalls = detect_stalls(ts, threshold=120)
        assert len(stalls) == 1
        assert stalls[0]["duration"] == 121.0

    def test_two_timestamps_no_stall(self):
        ts = [0, 10]
        assert detect_stalls(ts, threshold=120) == []

    def test_zero_threshold(self):
        ts = [0, 1, 2]
        stalls = detect_stalls(ts, threshold=0)
        assert len(stalls) == 2


# ---------------------------------------------------------------------------
# velocities_from_stalls
# ---------------------------------------------------------------------------

class TestVelocitiesFromStalls:
    def test_basic(self):
        stalls = [{"gap_start": 0, "gap_end": 300, "duration": 300}]
        assert velocities_from_stalls(stalls, cadence=15) == [20.0]

    def test_empty(self):
        assert velocities_from_stalls([], cadence=15) == []

    def test_multiple(self):
        stalls = [
            {"gap_start": 0, "gap_end": 150, "duration": 150},
            {"gap_start": 200, "gap_end": 500, "duration": 300},
        ]
        vels = velocities_from_stalls(stalls, cadence=15)
        assert vels == [10.0, 20.0]

    def test_zero_cadence(self):
        stalls = [{"gap_start": 0, "gap_end": 100, "duration": 100}]
        assert velocities_from_stalls(stalls, cadence=0) == [0.0]


# ---------------------------------------------------------------------------
# recovery_trend
# ---------------------------------------------------------------------------

class TestRecoveryTrend:
    def test_improving(self):
        assert recovery_trend([10.0, 5.0, 2.0, 1.0]) == "improving"

    def test_stable(self):
        assert recovery_trend([2.0, 2.0, 2.0]) == "stable"

    def test_degrading(self):
        assert recovery_trend([1.0, 3.0, 5.0, 10.0]) == "degrading"

    def test_empty(self):
        assert recovery_trend([]) == "stable"

    def test_single(self):
        assert recovery_trend([5.0]) == "stable"

    def test_two_improving(self):
        assert recovery_trend([10.0, 1.0]) == "improving"

    def test_two_degrading(self):
        assert recovery_trend([1.0, 10.0]) == "degrading"

    def test_two_stable(self):
        assert recovery_trend([3.0, 3.2]) == "stable"

    def test_odd_count(self):
        # 3 items: first_half=[10], second_half=[3, 1]
        assert recovery_trend([10.0, 3.0, 1.0]) == "improving"


# ---------------------------------------------------------------------------
# recovery_profile
# ---------------------------------------------------------------------------

class TestRecoveryProfile:
    def test_no_stalls(self):
        profile = recovery_profile([], cadence=15)
        assert profile["stall_count"] == 0
        assert profile["worst_grade"] == "snap"
        assert profile["trend"] == "stable"

    def test_single_stall(self):
        stalls = detect_stalls([0, 15, 3600, 3615], threshold=120)
        profile = recovery_profile(stalls, cadence=15)
        assert profile["stall_count"] == 1
        assert profile["worst_grade"] == "dead"
        assert profile["total_stall_time"] == 3585.0

    def test_multiple_stalls(self):
        stalls = detect_stalls(
            [0, 15, 3600, 3615, 7200, 7215], threshold=120,
        )
        profile = recovery_profile(stalls, cadence=15)
        assert profile["stall_count"] == 2
        assert len(profile["velocities"]) == 2

    def test_mean_velocity(self):
        stalls = [{"gap_start": 0, "gap_end": 300, "duration": 300}]
        profile = recovery_profile(stalls, cadence=15)
        assert profile["mean_velocity"] == 20.0

    def test_grades_list(self):
        stalls = [
            {"gap_start": 0, "gap_end": 20, "duration": 20},
            {"gap_start": 30, "gap_end": 200, "duration": 170},
        ]
        profile = recovery_profile(stalls, cadence=15)
        assert profile["grades"] == ["snap", "dead"]


# ---------------------------------------------------------------------------
# grade_breakdown
# ---------------------------------------------------------------------------

class TestGradeBreakdown:
    def test_mixed(self):
        result = grade_breakdown([1.0, 2.0, 3.5, 6.0, 0.5])
        assert result == {"snap": 2, "elastic": 1, "sluggish": 1, "dead": 1}

    def test_empty(self):
        result = grade_breakdown([])
        assert result == {"snap": 0, "elastic": 0, "sluggish": 0, "dead": 0}

    def test_all_snap(self):
        result = grade_breakdown([0.5, 1.0, 1.2])
        assert result["snap"] == 3
        assert result["elastic"] == 0
        assert result["sluggish"] == 0
        assert result["dead"] == 0

    def test_all_dead(self):
        result = grade_breakdown([5.0, 10.0, 100.0])
        assert result["dead"] == 3


# ---------------------------------------------------------------------------
# worst_grade / best_grade
# ---------------------------------------------------------------------------

class TestWorstGrade:
    def test_basic(self):
        assert worst_grade([1.0, 2.0, 6.0]) == ("dead", 6.0)

    def test_empty(self):
        assert worst_grade([]) == ("snap", 0.0)

    def test_single_snap(self):
        assert worst_grade([0.5]) == ("snap", 0.5)


class TestBestGrade:
    def test_basic(self):
        assert best_grade([5.0, 2.0, 0.5]) == ("snap", 0.5)

    def test_empty(self):
        assert best_grade([]) == ("snap", 0.0)

    def test_all_dead(self):
        grade, vel = best_grade([5.0, 10.0])
        assert grade == "dead"
        assert vel == 5.0


# ---------------------------------------------------------------------------
# needs_alert
# ---------------------------------------------------------------------------

class TestNeedsAlert:
    def test_high_velocity(self):
        assert needs_alert({"worst_velocity": 6.0, "trend": "stable"}) is True

    def test_low_velocity_stable(self):
        assert needs_alert({"worst_velocity": 2.0, "trend": "stable"}) is False

    def test_degrading_trend(self):
        assert needs_alert({"worst_velocity": 4.0, "trend": "degrading"}) is True

    def test_improving_trend_low_velocity(self):
        assert needs_alert({"worst_velocity": 1.0, "trend": "improving"}) is False

    def test_exactly_at_threshold(self):
        assert needs_alert({"worst_velocity": 5.0, "trend": "stable"}) is True

    def test_custom_threshold(self):
        assert needs_alert(
            {"worst_velocity": 3.0, "trend": "stable"},
            max_acceptable_velocity=3.0,
        ) is True

    def test_missing_keys(self):
        # Should not crash with missing keys
        assert needs_alert({}) is False


# ---------------------------------------------------------------------------
# recovery_report
# ---------------------------------------------------------------------------

class TestRecoveryReport:
    def test_no_stalls(self):
        profile = recovery_profile([], cadence=15)
        assert "no stalls" in recovery_report(profile)

    def test_single_stall(self):
        stalls = detect_stalls([0, 15, 3600, 3615], threshold=120)
        profile = recovery_profile(stalls, cadence=15)
        report = recovery_report(profile)
        assert "1 stall" in report
        assert "dead" in report
        assert "3585" in report

    def test_plural(self):
        stalls = detect_stalls(
            [0, 15, 3600, 3615, 7200, 7215], threshold=120,
        )
        profile = recovery_profile(stalls, cadence=15)
        report = recovery_report(profile)
        assert "2 stalls" in report


# ---------------------------------------------------------------------------
# sliding_window_velocities
# ---------------------------------------------------------------------------

class TestSlidingWindowVelocities:
    def test_basic(self):
        ts = list(range(0, 150, 15)) + [500] + list(range(515, 665, 15))
        windows = sliding_window_velocities(ts, cadence=15, threshold=120, window_size=10)
        assert len(windows) >= 1

    def test_too_short(self):
        assert sliding_window_velocities([0, 10], cadence=15, window_size=10) == []

    def test_empty(self):
        assert sliding_window_velocities([], cadence=15) == []

    def test_no_stalls_in_windows(self):
        ts = [i * 15 for i in range(20)]
        windows = sliding_window_velocities(ts, cadence=15, threshold=120, window_size=10)
        assert all(w == [] for w in windows)


# ---------------------------------------------------------------------------
# Integration: full pipeline
# ---------------------------------------------------------------------------

class TestIntegration:
    def test_full_pipeline(self):
        """End-to-end: timestamps → stalls → profile → report."""
        timestamps = [
            0, 15, 30, 45, 60,        # normal cadence
            3600, 3615, 3630, 3645,    # stall then recovery
            7200, 7215,                # another stall
        ]
        stalls = detect_stalls(timestamps, threshold=120)
        assert len(stalls) == 2

        profile = recovery_profile(stalls, cadence=15)
        assert profile["stall_count"] == 2
        assert profile["worst_grade"] in ("sluggish", "dead")
        assert profile["total_stall_time"] > 0

        report = recovery_report(profile)
        assert "2 stalls" in report
        assert "trend" in report

    def test_healthy_writer(self):
        """A writer with no stalls should have a clean profile."""
        timestamps = [i * 15 for i in range(100)]
        stalls = detect_stalls(timestamps, threshold=120)
        assert stalls == []
        profile = recovery_profile(stalls, cadence=15)
        assert profile["stall_count"] == 0
        assert profile["worst_grade"] == "snap"
        assert "no stalls" in recovery_report(profile)

    def test_degrading_writer(self):
        """A writer with progressively worse recoveries."""
        timestamps = [
            0, 15, 30,          # normal
            300, 315, 330,      # 270s stall
            900, 915, 930,      # 570s stall
            2400, 2415, 2430,   # 1470s stall
        ]
        stalls = detect_stalls(timestamps, threshold=120)
        assert len(stalls) == 3

        profile = recovery_profile(stalls, cadence=15)
        # Each stall is worse than the last
        vels = profile["velocities"]
        assert vels[0] < vels[1] < vels[2]

    def test_recovery_improvement_after_restart(self):
        """After restart, recovery should improve as the system warms up."""
        timestamps = [
            0, 15, 30,
            1800, 1815, 1830,   # 30min stall → 120x
            2400, 2415, 2430,   # 10min stall → 40x
            2700, 2715, 2730,   # 5min stall → 20x
        ]
        stalls = detect_stalls(timestamps, threshold=120)
        profile = recovery_profile(stalls, cadence=15)
        assert profile["trend"] == "improving"

    def test_alerting_pipeline(self):
        """Verify alert triggers for a problematic writer."""
        timestamps = [0, 15, 18000, 18015]  # 5 hour stall
        stalls = detect_stalls(timestamps, threshold=120)
        profile = recovery_profile(stalls, cadence=15)
        assert needs_alert(profile) is True
