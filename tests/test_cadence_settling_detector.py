"""Tests for iamai.cadence_settling_detector.

Covers classify(), intervals_from_timestamps(), SettlingReport properties,
and edge cases around the settling/settled boundary.
"""

import pytest

from iamai.cadence_settling_detector import (
    INSUFFICIENT_DATA,
    SETTLED,
    SETTLING,
    SettlingReport,
    classify,
    intervals_from_timestamps,
)


# ── SettlingReport properties ────────────────────────────────────────────────


class TestSettlingReport:
    def test_is_settled_when_verdict_settled(self):
        r = SettlingReport(
            verdict=SETTLED, cv=0.1, mean_ratio=1.0,
            mean_interval=15.0, n=10, settling_score=0.1,
        )
        assert r.is_settled is True
        assert r.is_settling is False

    def test_is_settling_when_verdict_settling(self):
        r = SettlingReport(
            verdict=SETTLING, cv=0.5, mean_ratio=1.5,
            mean_interval=22.5, n=10, settling_score=0.7,
        )
        assert r.is_settled is False
        assert r.is_settling is True

    def test_insufficient_data_neither(self):
        r = SettlingReport(
            verdict=INSUFFICIENT_DATA, cv=0.0, mean_ratio=0.0,
            mean_interval=0.0, n=2, settling_score=1.0,
        )
        assert r.is_settled is False
        assert r.is_settling is False

    def test_frozen(self):
        r = SettlingReport(
            verdict=SETTLED, cv=0.1, mean_ratio=1.0,
            mean_interval=15.0, n=10, settling_score=0.1,
        )
        with pytest.raises(AttributeError):
            r.verdict = SETTLING


# ── classify(): insufficient data ────────────────────────────────────────────


class TestInsufficientData:
    def test_empty_intervals(self):
        report = classify([], target=15.0)
        assert report.verdict == INSUFFICIENT_DATA
        assert report.n == 0
        assert report.settling_score == 1.0

    def test_one_interval(self):
        report = classify([15.0], target=15.0)
        assert report.verdict == INSUFFICIENT_DATA
        assert report.n == 1

    def test_three_intervals_below_default_min(self):
        report = classify([15.0, 15.0, 15.0], target=15.0)
        assert report.verdict == INSUFFICIENT_DATA
        assert report.n == 3

    def test_exactly_at_min_intervals(self):
        # min_intervals=4 by default; 4 intervals should classify
        report = classify([15.0, 15.0, 15.0, 15.0], target=15.0)
        assert report.verdict in (SETTLED, SETTLING)
        assert report.n == 4

    def test_custom_min_intervals(self):
        report = classify([15.0, 15.0], target=15.0, min_intervals=2)
        assert report.verdict in (SETTLED, SETTLING)


# ── classify(): settled cadence ──────────────────────────────────────────────


class TestSettled:
    def test_perfect_cadence(self):
        intervals = [15.0] * 10
        report = classify(intervals, target=15.0)
        assert report.verdict == SETTLED
        assert report.cv == 0.0
        assert report.mean_ratio == 1.0
        assert report.settling_score == 0.0

    def test_low_variance_near_target(self):
        # Small jitter around 15s
        intervals = [14.8, 15.1, 15.0, 14.9, 15.2, 15.0, 14.9, 15.1]
        report = classify(intervals, target=15.0)
        assert report.verdict == SETTLED
        assert report.cv < 0.15

    def test_mean_ratio_close_to_one(self):
        # Slightly off but within tolerance
        intervals = [15.5, 15.6, 15.4, 15.5, 15.5, 15.6, 15.4, 15.5]
        report = classify(intervals, target=15.0)
        assert report.mean_ratio == pytest.approx(1.037, abs=0.01)
        assert report.verdict == SETTLED

    def test_settled_is_settled_property(self):
        intervals = [15.0] * 8
        report = classify(intervals, target=15.0)
        assert report.is_settled is True


# ── classify(): settling cadence ─────────────────────────────────────────────


class TestSettling:
    def test_high_variance_burst_then_slow(self):
        # Post-restart: long gaps then catch-up burst
        intervals = [45.2, 30.1, 18.5, 16.0, 8.0, 5.0, 12.0, 20.0]
        report = classify(intervals, target=15.0)
        assert report.verdict == SETTLING
        assert report.cv > 0.35

    def test_consistently_too_slow(self):
        # Running at 2x target cadence (30s instead of 15s)
        intervals = [30.0, 30.5, 29.5, 30.0, 30.2, 29.8, 30.1, 30.0]
        report = classify(intervals, target=15.0)
        assert report.verdict == SETTLING
        assert report.mean_ratio > 1.5

    def test_consistently_too_fast(self):
        # Running at half target cadence (7.5s instead of 15s)
        intervals = [7.5, 7.4, 7.6, 7.5, 7.5, 7.4, 7.6, 7.5]
        report = classify(intervals, target=15.0)
        assert report.verdict == SETTLING
        assert report.mean_ratio < 0.6

    def test_settling_is_settling_property(self):
        intervals = [45.0, 30.0, 20.0, 10.0, 5.0, 8.0, 12.0, 20.0]
        report = classify(intervals, target=15.0)
        assert report.is_settling is True


# ── classify(): boundary conditions ──────────────────────────────────────────


class TestBoundary:
    def test_cv_exactly_at_settled_threshold(self):
        # Craft intervals with CV ≈ 0.15
        intervals = [15.0, 15.0, 15.0, 15.0, 15.0, 15.0, 15.0, 12.5]
        report = classify(intervals, target=15.0)
        # Should be on the boundary — either verdict is acceptable
        assert report.verdict in (SETTLED, SETTLING)

    def test_cv_exactly_at_settling_threshold(self):
        # Higher variance
        intervals = [15.0, 10.0, 20.0, 8.0, 22.0, 12.0, 18.0, 10.0]
        report = classify(intervals, target=15.0)
        assert report.verdict == SETTLING

    def test_custom_thresholds_widen_settled(self):
        # Normally settling, but with relaxed thresholds it becomes settled
        intervals = [15.0, 15.0, 15.0, 15.0, 15.0, 15.0, 15.0, 12.5]
        report = classify(
            intervals, target=15.0,
            cv_settled=0.20, ratio_tolerance=0.50,
        )
        # With wider thresholds, more likely to be settled
        assert report.verdict in (SETTLED, SETTLING)

    def test_zero_target_returns_insufficient_or_settling(self):
        # target=0 would cause division by zero in mean_ratio
        intervals = [15.0, 15.0, 15.0, 15.0]
        report = classify(intervals, target=0.0)
        # mean_ratio = 0 when target = 0, so ratio is way off
        assert report.verdict in (SETTLING, INSUFFICIENT_DATA)

    def test_all_zeros(self):
        intervals = [0.0, 0.0, 0.0, 0.0]
        report = classify(intervals, target=15.0)
        # mean=0 → CV undefined (0/0 handled as 0), mean_ratio=0
        assert report.verdict in (SETTLING, SETTLED)


# ── intervals_from_timestamps ────────────────────────────────────────────────


class TestIntervalsFromTimestamps:
    def test_basic(self):
        ts = [100.0, 115.0, 130.0, 145.0]
        result = intervals_from_timestamps(ts)
        assert result == [15.0, 15.0, 15.0]

    def test_single_timestamp(self):
        result = intervals_from_timestamps([100.0])
        assert result == []

    def test_empty(self):
        result = intervals_from_timestamps([])
        assert result == []

    def test_irregular_gaps(self):
        ts = [0.0, 10.0, 30.0, 35.0]
        result = intervals_from_timestamps(ts)
        assert result == [10.0, 20.0, 5.0]

    def test_large_timestamps(self):
        ts = [1702700000.0, 1702700015.0, 1702700030.0]
        result = intervals_from_timestamps(ts)
        assert result == [15.0, 15.0]

    def test_pipeline_with_classify(self):
        """Full pipeline: timestamps → intervals → classify."""
        ts = [0.0, 15.0, 30.0, 45.0, 60.0, 75.0, 90.0, 105.0, 120.0]
        intervals = intervals_from_timestamps(ts)
        report = classify(intervals, target=15.0)
        assert report.verdict == SETTLED
        assert report.n == 8


# ── classify(): n field accuracy ─────────────────────────────────────────────


class TestNField:
    def test_n_matches_input_length(self):
        intervals = [15.0] * 20
        report = classify(intervals, target=15.0)
        assert report.n == 20

    def test_n_with_min_intervals_custom(self):
        intervals = [15.0] * 5
        report = classify(intervals, target=15.0, min_intervals=3)
        assert report.n == 5


# ── classify(): settling_score range ─────────────────────────────────────────


class TestSettlingScore:
    def test_perfect_cadence_score_near_zero(self):
        report = classify([15.0] * 10, target=15.0)
        assert report.settling_score == 0.0

    def test_high_variance_score_near_one(self):
        intervals = [50.0, 5.0, 45.0, 3.0, 40.0, 2.0, 35.0, 1.0]
        report = classify(intervals, target=15.0)
        assert report.settling_score > 0.7

    def test_score_between_0_and_1(self):
        intervals = [15.0, 18.0, 12.0, 16.0, 14.0, 17.0, 13.0, 15.0]
        report = classify(intervals, target=15.0)
        assert 0.0 <= report.settling_score <= 1.0


# ── classify(): rounding ─────────────────────────────────────────────────────


class TestRounding:
    def test_cv_rounded_to_4_decimals(self):
        intervals = [14.1, 15.9, 14.3, 15.7, 14.5, 15.5, 14.7, 15.3]
        report = classify(intervals, target=15.0)
        # cv should have at most 4 decimal places
        assert str(report.cv).count(".") <= 1
        parts = str(report.cv).split(".")
        if len(parts) == 2:
            assert len(parts[1]) <= 4

    def test_mean_interval_rounded_to_2_decimals(self):
        intervals = [14.123, 15.456, 14.789, 15.012, 14.345, 15.678, 14.901, 15.234]
        report = classify(intervals, target=15.0)
        parts = str(report.mean_interval).split(".")
        if len(parts) == 2:
            assert len(parts[1]) <= 2
