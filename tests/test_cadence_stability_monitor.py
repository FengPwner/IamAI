"""Tests for iamai.cadence_stability_monitor — rhythm consistency analysis."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from iamai.cadence_stability_monitor import (  # noqa: E402
    coefficient_of_variation,
    compare_periods,
    grade_breakdown,
    intervals_from_timestamps,
    needs_attention,
    stability_grade,
    stability_profile,
    stability_report,
    stability_score,
    stability_trend,
    windowed_stability,
)


# ---------------------------------------------------------------------------
# stability_grade
# ---------------------------------------------------------------------------


class TestStabilityGrade:
    """Unit tests for the stability_grade classifier."""

    def test_crystalline_zero(self):
        assert stability_grade(0.0) == "crystalline"

    def test_crystalline_low(self):
        assert stability_grade(0.01) == "crystalline"

    def test_crystalline_boundary(self):
        assert stability_grade(0.049) == "crystalline"

    def test_steady_boundary(self):
        assert stability_grade(0.05) == "steady"

    def test_steady_mid(self):
        assert stability_grade(0.10) == "steady"

    def test_steady_upper(self):
        assert stability_grade(0.149) == "steady"

    def test_wobbly_boundary(self):
        assert stability_grade(0.15) == "wobbly"

    def test_wobbly_mid(self):
        assert stability_grade(0.22) == "wobbly"

    def test_wobbly_upper(self):
        assert stability_grade(0.29) == "wobbly"

    def test_erratic_boundary(self):
        assert stability_grade(0.30) == "erratic"

    def test_erratic_high(self):
        assert stability_grade(1.0) == "erratic"

    def test_erratic_very_high(self):
        assert stability_grade(5.0) == "erratic"


# ---------------------------------------------------------------------------
# intervals_from_timestamps
# ---------------------------------------------------------------------------


class TestIntervalsFromTimestamps:
    """Tests for computing intervals from timestamp sequences."""

    def test_regular_intervals(self):
        assert intervals_from_timestamps([0, 15, 30, 45]) == [15.0, 15.0, 15.0]

    def test_irregular_intervals(self):
        assert intervals_from_timestamps([0, 10, 30]) == [10.0, 20.0]

    def test_single_timestamp(self):
        assert intervals_from_timestamps([100]) == []

    def test_empty(self):
        assert intervals_from_timestamps([]) == []

    def test_two_timestamps(self):
        assert intervals_from_timestamps([100, 200]) == [100.0]

    def test_large_gaps(self):
        result = intervals_from_timestamps([0, 3600, 7200])
        assert result == [3600.0, 3600.0]

    def test_subsecond_intervals(self):
        result = intervals_from_timestamps([0.0, 0.5, 1.5])
        assert result == [0.5, 1.0]

    def test_returns_floats(self):
        result = intervals_from_timestamps([0, 10, 20])
        assert all(isinstance(v, float) for v in result)


# ---------------------------------------------------------------------------
# coefficient_of_variation
# ---------------------------------------------------------------------------


class TestCoefficientOfVariation:
    """Tests for the CV computation."""

    def test_identical_values(self):
        assert coefficient_of_variation([15, 15, 15, 15]) == 0.0

    def test_known_cv(self):
        # mean=15, stdev=5 => cv = 5/15 ≈ 0.3333
        result = coefficient_of_variation([10, 15, 20])
        assert abs(result - 5.0 / 15.0) < 0.01

    def test_zero_mean(self):
        assert coefficient_of_variation([0, 0, 0]) == 0.0

    def test_single_value(self):
        assert coefficient_of_variation([5]) == 0.0

    def test_empty(self):
        assert coefficient_of_variation([]) == 0.0

    def test_two_values_same(self):
        assert coefficient_of_variation([10, 10]) == 0.0

    def test_two_values_different(self):
        result = coefficient_of_variation([10, 20])
        assert result > 0

    def test_high_variance(self):
        result = coefficient_of_variation([1, 100, 1, 100])
        assert result > 0.5


# ---------------------------------------------------------------------------
# stability_score
# ---------------------------------------------------------------------------


class TestStabilityScore:
    """Tests for the stability_score alias."""

    def test_regular_intervals(self):
        assert stability_score([15, 15, 15, 15]) == 0.0

    def test_irregular_intervals(self):
        result = stability_score([10, 15, 20, 25])
        assert result > 0

    def test_matches_cv(self):
        intervals = [5, 10, 15, 20, 25]
        assert stability_score(intervals) == coefficient_of_variation(intervals)


# ---------------------------------------------------------------------------
# stability_trend
# ---------------------------------------------------------------------------


class TestStabilityTrend:
    """Tests for trend classification."""

    def test_settling(self):
        assert stability_trend([0.30, 0.25, 0.20, 0.10, 0.05]) == "settling"

    def test_destabilizing(self):
        assert stability_trend([0.05, 0.10, 0.15, 0.25, 0.30]) == "destabilizing"

    def test_stable(self):
        assert stability_trend([0.10, 0.10, 0.10]) == "stable"

    def test_empty(self):
        assert stability_trend([]) == "stable"

    def test_single(self):
        assert stability_trend([0.15]) == "stable"

    def test_two_values_improving(self):
        assert stability_trend([0.30, 0.05]) == "settling"

    def test_two_values_degrading(self):
        assert stability_trend([0.05, 0.30]) == "destabilizing"

    def test_small_delta_is_stable(self):
        assert stability_trend([0.10, 0.11, 0.10, 0.11]) == "stable"


# ---------------------------------------------------------------------------
# windowed_stability
# ---------------------------------------------------------------------------


class TestWindowedStability:
    """Tests for sliding window stability analysis."""

    def test_perfectly_regular(self):
        ts = list(range(0, 200, 15))
        windows = windowed_stability(ts, window_size=10)
        assert len(windows) == 1
        assert windows[0]["grade"] == "crystalline"

    def test_multiple_windows(self):
        ts = list(range(0, 400, 15))
        windows = windowed_stability(ts, window_size=10)
        assert len(windows) >= 2

    def test_insufficient_data(self):
        windows = windowed_stability([0, 10], window_size=10)
        assert windows == []

    def test_empty(self):
        windows = windowed_stability([], window_size=10)
        assert windows == []

    def test_window_keys(self):
        ts = list(range(0, 200, 15))
        windows = windowed_stability(ts, window_size=10)
        assert "cv" in windows[0]
        assert "grade" in windows[0]
        assert "mean_interval" in windows[0]
        assert "window_index" in windows[0]

    def test_window_indexing(self):
        ts = list(range(0, 600, 15))
        windows = windowed_stability(ts, window_size=10)
        for i, w in enumerate(windows):
            assert w["window_index"] == i

    def test_irregular_windows(self):
        # First 10 points regular, next 10 very irregular
        ts = (
            list(range(0, 150, 15))
            + [150, 155, 200, 205, 300, 310, 400, 410, 500, 510]
        )
        windows = windowed_stability(ts, window_size=10)
        assert len(windows) == 2
        assert windows[0]["cv"] < windows[1]["cv"]

    def test_mean_interval_positive(self):
        ts = list(range(0, 200, 15))
        windows = windowed_stability(ts, window_size=10)
        assert windows[0]["mean_interval"] > 0


# ---------------------------------------------------------------------------
# stability_profile
# ---------------------------------------------------------------------------


class TestStabilityProfile:
    """Tests for the comprehensive stability profile."""

    def test_regular_timestamps(self):
        ts = list(range(0, 300, 15))
        profile = stability_profile(ts, window_size=10)
        assert profile["overall_grade"] == "crystalline"
        assert profile["trend"] == "stable"

    def test_empty_timestamps(self):
        profile = stability_profile([], window_size=10)
        assert profile["overall_grade"] == "crystalline"
        assert profile["window_count"] == 0

    def test_single_timestamp(self):
        profile = stability_profile([100], window_size=10)
        assert profile["window_count"] == 0

    def test_profile_keys(self):
        ts = list(range(0, 300, 15))
        profile = stability_profile(ts, window_size=10)
        expected_keys = {
            "overall_cv", "overall_grade", "trend", "windows",
            "window_count", "best_grade", "worst_grade", "mean_cv",
        }
        assert set(profile.keys()) == expected_keys

    def test_window_count_matches_windows(self):
        ts = list(range(0, 600, 15))
        profile = stability_profile(ts, window_size=10)
        assert profile["window_count"] == len(profile["windows"])

    def test_irregular_profile(self):
        # Highly irregular timestamps
        ts = [0, 5, 50, 55, 100, 200, 205, 400, 410, 500]
        profile = stability_profile(ts, window_size=5)
        assert profile["overall_cv"] > 0
        assert profile["overall_grade"] in ("steady", "wobbly", "erratic")

    def test_best_worst_grades_differ(self):
        # Mix regular and irregular windows
        ts = (
            list(range(0, 150, 15))
            + [150, 155, 200, 205, 300, 310, 400, 410, 500, 510]
        )
        profile = stability_profile(ts, window_size=10)
        # Best should be at least as good as worst
        grade_order = ["crystalline", "steady", "wobbly", "erratic"]
        best_idx = grade_order.index(profile["best_grade"])
        worst_idx = grade_order.index(profile["worst_grade"])
        assert best_idx <= worst_idx


# ---------------------------------------------------------------------------
# grade_breakdown
# ---------------------------------------------------------------------------


class TestGradeBreakdown:
    """Tests for per-grade counting."""

    def test_mixed_grades(self):
        windows = [
            {"cv": 0.02, "grade": "crystalline"},
            {"cv": 0.08, "grade": "steady"},
            {"cv": 0.35, "grade": "erratic"},
            {"cv": 0.03, "grade": "crystalline"},
        ]
        result = grade_breakdown(windows)
        assert result["crystalline"] == 2
        assert result["steady"] == 1
        assert result["wobbly"] == 0
        assert result["erratic"] == 1

    def test_empty(self):
        result = grade_breakdown([])
        assert result == {"crystalline": 0, "steady": 0, "wobbly": 0, "erratic": 0}

    def test_all_crystalline(self):
        windows = [{"cv": 0.01, "grade": "crystalline"}] * 5
        result = grade_breakdown(windows)
        assert result["crystalline"] == 5
        assert sum(result.values()) == 5

    def test_all_grades_present(self):
        windows = [
            {"cv": 0.01, "grade": "crystalline"},
            {"cv": 0.08, "grade": "steady"},
            {"cv": 0.20, "grade": "wobbly"},
            {"cv": 0.40, "grade": "erratic"},
        ]
        result = grade_breakdown(windows)
        assert all(v == 1 for v in result.values())


# ---------------------------------------------------------------------------
# needs_attention
# ---------------------------------------------------------------------------


class TestNeedsAttention:
    """Tests for the alert threshold logic."""

    def test_high_cv(self):
        assert needs_attention({"overall_cv": 0.35, "trend": "stable"}) is True

    def test_low_cv_stable(self):
        assert needs_attention({"overall_cv": 0.10, "trend": "stable"}) is False

    def test_destabilizing(self):
        assert needs_attention({"overall_cv": 0.20, "trend": "destabilizing"}) is True

    def test_settling(self):
        assert needs_attention({"overall_cv": 0.10, "trend": "settling"}) is False

    def test_boundary_cv(self):
        assert needs_attention({"overall_cv": 0.30, "trend": "stable"}) is True

    def test_custom_threshold(self):
        assert needs_attention(
            {"overall_cv": 0.20, "trend": "stable"},
            max_acceptable_cv=0.15,
        ) is True

    def test_missing_keys(self):
        assert needs_attention({}) is False


# ---------------------------------------------------------------------------
# stability_report
# ---------------------------------------------------------------------------


class TestStabilityReport:
    """Tests for human-readable report formatting."""

    def test_regular_report(self):
        ts = list(range(0, 300, 15))
        profile = stability_profile(ts, window_size=10)
        report = stability_report(profile)
        assert "crystalline" in report
        assert "cadence stability" in report

    def test_empty_report(self):
        report = stability_report(stability_profile([], window_size=10))
        assert "no data" in report

    def test_report_contains_cv(self):
        ts = list(range(0, 300, 15))
        profile = stability_profile(ts, window_size=10)
        report = stability_report(profile)
        assert "CV" in report

    def test_report_contains_trend(self):
        ts = list(range(0, 300, 15))
        profile = stability_profile(ts, window_size=10)
        report = stability_report(profile)
        assert "trend" in report

    def test_report_window_count(self):
        ts = list(range(0, 300, 15))
        profile = stability_profile(ts, window_size=10)
        report = stability_report(profile)
        assert "window" in report


# ---------------------------------------------------------------------------
# compare_periods
# ---------------------------------------------------------------------------


class TestComparePeriods:
    """Tests for comparing stability between two time periods."""

    def test_same_stability(self):
        earlier = list(range(0, 100, 15))
        later = list(range(100, 200, 15))
        result = compare_periods(earlier, later)
        assert result["verdict"] == "same"

    def test_degraded(self):
        earlier = list(range(0, 100, 15))
        later = [100, 105, 130, 135, 160, 190, 195]
        result = compare_periods(earlier, later)
        assert result["verdict"] == "degraded"

    def test_improved(self):
        earlier = [0, 5, 30, 35, 60, 90, 95]
        later = list(range(100, 200, 15))
        result = compare_periods(earlier, later)
        assert result["verdict"] == "improved"

    def test_result_keys(self):
        earlier = list(range(0, 100, 15))
        later = list(range(100, 200, 15))
        result = compare_periods(earlier, later)
        assert "earlier_cv" in result
        assert "later_cv" in result
        assert "delta" in result
        assert "verdict" in result

    def test_delta_positive_when_degraded(self):
        earlier = list(range(0, 100, 15))
        later = [100, 105, 130, 135, 160, 190, 195]
        result = compare_periods(earlier, later)
        assert result["delta"] > 0

    def test_delta_negative_when_improved(self):
        earlier = [0, 5, 30, 35, 60, 90, 95]
        later = list(range(100, 200, 15))
        result = compare_periods(earlier, later)
        assert result["delta"] < 0
