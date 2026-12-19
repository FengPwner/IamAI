"""Tests for iamai.stroke_gap_analyzer — visit 918 contribution.

The stroke gap analyzer diagnoses cadence anomalies by analyzing the
distribution of inter-stroke gaps. These tests verify:

    - Gap classification into severity bands
    - StallFingerprint construction and context extraction
    - DriftResult trend detection via linear regression
    - GapReport properties, severity, and summary formatting
    - analyze() integration with various timestamp patterns
    - Edge cases: empty input, single timestamp, unsorted input

Written by QwenGo during caretaker visit 918, 2026-12-20.
"""

from __future__ import annotations

import time
from unittest.mock import patch

import pytest

from iamai.stroke_gap_analyzer import (
    SEVERITY_CRITICAL,
    SEVERITY_NORMAL,
    SEVERITY_STALL,
    SEVERITY_WARNING,
    DriftResult,
    GapReport,
    StallFingerprint,
    _build_fingerprints,
    _classify_gap,
    _compute_drift,
    _compute_gaps,
    _determine_severity,
    _hour_of_day,
    analyze,
)


# ---------------------------------------------------------------------------
# Gap classification
# ---------------------------------------------------------------------------


class TestClassifyGap:
    """Test _classify_gap band assignment."""

    def test_normal_gap_small(self):
        # 10s gap with 15s cadence → ratio 0.67 → normal
        assert _classify_gap(10.0, 15.0) == SEVERITY_NORMAL

    def test_normal_gap_at_boundary(self):
        # 22.5s gap with 15s cadence → ratio 1.5 → normal (<=1.5)
        assert _classify_gap(22.5, 15.0) == SEVERITY_NORMAL

    def test_warning_gap(self):
        # 25s gap with 15s cadence → ratio 1.67 → warning
        assert _classify_gap(25.0, 15.0) == SEVERITY_WARNING

    def test_warning_at_upper_boundary(self):
        # 30s gap with 15s cadence → ratio 2.0 → warning (<=2.0)
        assert _classify_gap(30.0, 15.0) == SEVERITY_WARNING

    def test_stall_gap(self):
        # 60s gap with 15s cadence → ratio 4.0 → stall
        assert _classify_gap(60.0, 15.0) == SEVERITY_STALL

    def test_stall_at_upper_boundary(self):
        # 150s gap with 15s cadence → ratio 10.0 → stall (<=10)
        assert _classify_gap(150.0, 15.0) == SEVERITY_STALL

    def test_critical_gap(self):
        # 200s gap with 15s cadence → ratio 13.3 → critical
        assert _classify_gap(200.0, 15.0) == SEVERITY_CRITICAL

    def test_very_large_gap(self):
        # 3115s gap (the historical stall) → critical
        assert _classify_gap(3115.0, 15.0) == SEVERITY_CRITICAL

    def test_zero_cadence_returns_critical(self):
        # division by zero → inf → critical
        assert _classify_gap(10.0, 0.0) == SEVERITY_CRITICAL

    def test_zero_gap_is_normal(self):
        # 0s gap → ratio 0 → normal
        assert _classify_gap(0.0, 15.0) == SEVERITY_NORMAL

    def test_negative_gap_is_normal(self):
        # negative gap (clock skew) → negative ratio → normal
        assert _classify_gap(-5.0, 15.0) == SEVERITY_NORMAL


# ---------------------------------------------------------------------------
# Compute gaps
# ---------------------------------------------------------------------------


class TestComputeGaps:
    """Test _compute_gaps helper."""

    def test_empty_list(self):
        assert _compute_gaps([]) == []

    def test_single_timestamp(self):
        assert _compute_gaps([100.0]) == []

    def test_two_timestamps(self):
        assert _compute_gaps([100.0, 115.0]) == [15.0]

    def test_multiple_timestamps(self):
        result = _compute_gaps([100.0, 115.0, 130.0, 145.0])
        assert result == [15.0, 15.0, 15.0]

    def test_irregular_gaps(self):
        result = _compute_gaps([0.0, 10.0, 40.0, 45.0])
        assert result == [10.0, 30.0, 5.0]


# ---------------------------------------------------------------------------
# Hour of day
# ---------------------------------------------------------------------------


class TestHourOfDay:
    """Test _hour_of_day extraction."""

    def test_midnight_cst(self):
        # 2026-12-20 00:00:00 CST (UTC+8) = 2026-12-19 16:00:00 UTC
        # epoch for 2026-12-19 16:00 UTC
        # We just verify it returns a float in [0, 24)
        result = _hour_of_day(0.0)
        assert 0.0 <= result < 24.0

    def test_returns_float(self):
        result = _hour_of_day(time.time())
        assert isinstance(result, float)

    def test_range_bounds(self):
        for epoch in [0, 86400, 172800, 1000000, time.time()]:
            h = _hour_of_day(epoch)
            assert 0.0 <= h < 24.0, f"hour {h} out of range for epoch {epoch}"


# ---------------------------------------------------------------------------
# Build fingerprints
# ---------------------------------------------------------------------------


class TestBuildFingerprints:
    """Test _build_fingerprints for worst-gap identification."""

    def test_empty_gaps(self):
        assert _build_fingerprints([], [], 15.0) == []

    def test_all_normal_gaps_no_fingerprints(self):
        gaps = [15.0, 14.0, 16.0, 15.0]
        ts = [0.0, 15.0, 29.0, 45.0, 60.0]
        result = _build_fingerprints(gaps, ts, 15.0)
        assert result == []

    def test_single_stall_gap(self):
        gaps = [15.0, 60.0, 15.0]
        ts = [0.0, 15.0, 75.0, 90.0]
        result = _build_fingerprints(gaps, ts, 15.0, top_n=3)
        assert len(result) == 1
        assert result[0].index == 1
        assert result[0].gap_seconds == 60.0
        assert result[0].severity == SEVERITY_STALL

    def test_top_n_limits_results(self):
        gaps = [60.0, 120.0, 200.0, 15.0, 15.0]
        ts = [0.0, 60.0, 180.0, 380.0, 395.0, 410.0]
        result = _build_fingerprints(gaps, ts, 15.0, top_n=2)
        assert len(result) == 2

    def test_fingerprint_fields(self):
        gaps = [15.0, 300.0]
        ts = [0.0, 15.0, 315.0]
        result = _build_fingerprints(gaps, ts, 15.0)
        fp = result[0]
        assert isinstance(fp, StallFingerprint)
        assert fp.index == 1
        assert fp.gap_seconds == 300.0
        assert fp.timestamp_before == 15.0
        assert fp.timestamp_after == 315.0
        assert fp.severity == SEVERITY_CRITICAL  # 300/15 = 20× → critical

    def test_fingerprint_to_dict(self):
        gaps = [200.0]
        ts = [1000.0, 1200.0]
        result = _build_fingerprints(gaps, ts, 15.0)
        d = result[0].to_dict()
        assert d["gap_seconds"] == 200.0
        assert d["severity"] == SEVERITY_CRITICAL
        assert "hour_of_day" in d

    def test_warning_gap_included(self):
        gaps = [25.0, 15.0]  # 25/15 = 1.67 → warning
        ts = [0.0, 25.0, 40.0]
        result = _build_fingerprints(gaps, ts, 15.0)
        assert len(result) == 1
        assert result[0].severity == SEVERITY_WARNING


# ---------------------------------------------------------------------------
# Drift computation
# ---------------------------------------------------------------------------


class TestComputeDrift:
    """Test _compute_drift linear regression."""

    def test_too_few_samples(self):
        assert _compute_drift([15.0, 15.0, 15.0], min_samples=5) is None

    def test_stable_cadence(self):
        # Use small noise so ss_tot > 0 (identical values → ss_tot=0, R²=0)
        gaps = [15.0 + (i % 3 - 1) * 0.5 for i in range(50)]
        result = _compute_drift(gaps, min_samples=10)
        assert result is not None
        assert result.trend == "stable"
        assert abs(result.slope) < 0.05

    def test_decelerating_trend(self):
        # Gaps increasing over time
        gaps = [10.0 + i * 0.5 for i in range(50)]
        result = _compute_drift(gaps, min_samples=10)
        assert result is not None
        assert result.trend == "decelerating"
        assert result.slope > 0.01

    def test_accelerating_trend(self):
        # Gaps decreasing over time
        gaps = [30.0 - i * 0.3 for i in range(50)]
        result = _compute_drift(gaps, min_samples=10)
        assert result is not None
        assert result.trend == "accelerating"
        assert result.slope < -0.01

    def test_r_squared_range(self):
        gaps = [15.0 + (i % 3) for i in range(30)]
        result = _compute_drift(gaps, min_samples=10)
        assert result is not None
        assert 0.0 <= result.r_squared <= 1.0

    def test_sample_count(self):
        gaps = [15.0] * 25
        result = _compute_drift(gaps, min_samples=10)
        assert result is not None
        assert result.sample_count == 25

    def test_to_dict(self):
        gaps = [15.0] * 20
        result = _compute_drift(gaps, min_samples=10)
        d = result.to_dict()
        assert "slope" in d
        assert "r_squared" in d
        assert "sample_count" in d
        assert "trend" in d
        assert d["trend"] == "stable"


# ---------------------------------------------------------------------------
# Determine severity
# ---------------------------------------------------------------------------


class TestDetermineSeverity:
    """Test _determine_severity logic."""

    def test_all_normal(self):
        assert _determine_severity(0, 0, 0.0, 100) == SEVERITY_NORMAL

    def test_critical_overrides(self):
        assert _determine_severity(0, 1, 0.01, 100) == SEVERITY_CRITICAL

    def test_stall_count_high(self):
        assert _determine_severity(5, 0, 0.05, 100) == SEVERITY_STALL

    def test_stall_count_low(self):
        assert _determine_severity(1, 0, 0.01, 100) == SEVERITY_WARNING

    def test_stall_count_boundary(self):
        # exactly 3 stalls → stall tier
        assert _determine_severity(3, 0, 0.03, 100) == SEVERITY_STALL

    def test_stall_count_two(self):
        # 2 stalls → warning
        assert _determine_severity(2, 0, 0.02, 100) == SEVERITY_WARNING

    def test_high_stall_ratio(self):
        # no stalls/critical but high ratio → warning
        assert _determine_severity(0, 0, 0.06, 100) == SEVERITY_WARNING

    def test_low_stall_ratio(self):
        assert _determine_severity(0, 0, 0.03, 100) == SEVERITY_NORMAL


# ---------------------------------------------------------------------------
# GapReport dataclass
# ---------------------------------------------------------------------------


class TestGapReport:
    """Test GapReport properties and methods."""

    def test_healthy_when_normal(self):
        r = GapReport(severity=SEVERITY_NORMAL, stall_count=0, critical_count=0)
        assert r.healthy is True

    def test_healthy_when_warning_no_stalls(self):
        r = GapReport(severity=SEVERITY_WARNING, stall_count=0, critical_count=0)
        assert r.healthy is True

    def test_unhealthy_when_stall(self):
        r = GapReport(severity=SEVERITY_STALL, stall_count=2, critical_count=0)
        assert r.healthy is False

    def test_unhealthy_when_critical(self):
        r = GapReport(severity=SEVERITY_CRITICAL, stall_count=0, critical_count=1)
        assert r.healthy is False

    def test_stall_ratio_zero_gaps(self):
        r = GapReport(total_gaps=0, stall_count=0, critical_count=0)
        assert r.stall_ratio == 0.0

    def test_stall_ratio_calculation(self):
        r = GapReport(total_gaps=100, stall_count=3, critical_count=2)
        assert r.stall_ratio == 0.05

    def test_summary_returns_string(self):
        r = analyze([0, 15, 30, 45, 60, 75, 90, 105, 120, 135, 150])
        s = r.summary()
        assert isinstance(s, str)
        assert "Stroke Gap Analysis" in s

    def test_summary_includes_severity(self):
        r = analyze([0, 15, 30, 45, 60])
        assert "severity:" in r.summary()

    def test_summary_includes_distribution(self):
        r = analyze([0, 15, 30, 45, 60])
        s = r.summary()
        assert "distribution:" in s
        assert "normal=" in s

    def test_summary_with_fingerprints(self):
        # Include a big gap to trigger fingerprints
        ts = [0, 15, 30, 45, 60, 75, 90, 105, 120, 420]  # 300s gap at end
        r = analyze(ts)
        s = r.summary()
        assert "worst gaps:" in s

    def test_summary_with_drift(self):
        ts = list(range(0, 300, 15))  # 20 evenly spaced timestamps
        r = analyze(ts, drift_min_samples=5)
        s = r.summary()
        assert "drift:" in s

    def test_summary_with_warnings(self):
        # unsorted input triggers warning
        r = analyze([30, 0, 15, 45])
        s = r.summary()
        assert "warnings:" in s
        assert "not sorted" in s


# ---------------------------------------------------------------------------
# analyze() integration
# ---------------------------------------------------------------------------


class TestAnalyze:
    """Test the main analyze() function."""

    def test_empty_timestamps(self):
        r = analyze([])
        assert r.total_strokes == 0
        assert r.total_gaps == 0
        assert r.severity == SEVERITY_NORMAL
        assert "no timestamps" in r.warnings[0]

    def test_single_timestamp(self):
        r = analyze([100.0])
        assert r.total_strokes == 1
        assert r.total_gaps == 0
        assert "only one timestamp" in r.warnings[0]

    def test_healthy_sequence(self):
        # 20 strokes at exactly 15s intervals
        ts = [i * 15.0 for i in range(20)]
        r = analyze(ts, drift_min_samples=5)
        assert r.total_strokes == 20
        assert r.total_gaps == 19
        assert r.mean_gap == 15.0
        assert r.median_gap == 15.0
        assert r.max_gap == 15.0
        assert r.min_gap == 15.0
        assert r.severity == SEVERITY_NORMAL
        assert r.healthy is True

    def test_sequence_with_stall(self):
        # Normal cadence then a big gap
        ts = [0, 15, 30, 45, 60, 75, 90, 105, 120, 420, 435]
        r = analyze(ts)
        assert r.max_gap == 300.0
        assert r.stall_count >= 1 or r.critical_count >= 1
        assert r.healthy is False

    def test_unsorted_input_auto_sorted(self):
        ts = [30, 0, 15, 45, 60]
        r = analyze(ts)
        assert len(r.warnings) >= 1
        assert "not sorted" in r.warnings[0]
        # Should still produce correct gaps
        assert r.total_gaps == 4

    def test_custom_cadence(self):
        ts = [0, 30, 60, 90, 120]  # 30s gaps
        r = analyze(ts, cadence=30.0)
        assert r.cadence == 30.0
        assert r.normal_count == 4  # all gaps are exactly cadence

    def test_top_n_parameter(self):
        # Multiple bad gaps
        ts = [0, 15, 200, 215, 500, 515, 800, 815]
        r = analyze(ts, top_n=2)
        assert len(r.worst_fingerprints) <= 2

    def test_drift_min_samples_parameter(self):
        ts = [0, 15, 30, 45]  # only 3 gaps
        r = analyze(ts, drift_min_samples=5)
        assert r.drift is None

    def test_drift_computed_when_enough(self):
        ts = [i * 15.0 for i in range(30)]
        r = analyze(ts, drift_min_samples=10)
        assert r.drift is not None
        assert r.drift.trend == "stable"

    def test_critical_gap_detected(self):
        # 200s gap with 15s cadence → ratio 13.3 → critical
        ts = [0, 15, 30, 230]
        r = analyze(ts)
        assert r.critical_count == 1
        assert r.severity == SEVERITY_CRITICAL

    def test_mixed_bands(self):
        # 4 gaps: normal (15), warning (25), stall (60), critical (200)
        ts = [0, 15, 40, 100, 300]
        r = analyze(ts)
        assert r.normal_count == 1
        assert r.warning_count == 1
        assert r.stall_count == 1
        assert r.critical_count == 1

    def test_large_realistic_sequence(self):
        """Simulate 400 strokes with a few anomalies."""
        import random
        random.seed(42)
        ts = []
        t = 0.0
        for i in range(400):
            ts.append(t)
            if i == 200:
                t += 3115.0  # the historical stall
            elif i == 350:
                t += 120.0  # a smaller stall
            else:
                t += 15.0 + random.uniform(-1.0, 1.0)
        r = analyze(ts)
        assert r.total_strokes == 400
        assert r.total_gaps == 399
        assert r.max_gap == 3115.0
        assert r.critical_count >= 1
        assert r.severity == SEVERITY_CRITICAL
        assert r.healthy is False
        assert len(r.worst_fingerprints) <= 5

    def test_summary_determinism(self):
        """Same input → same output."""
        ts = [0, 15, 30, 45, 60, 75, 90, 105, 120, 135, 150]
        r1 = analyze(ts, drift_min_samples=5)
        r2 = analyze(ts, drift_min_samples=5)
        assert r1.summary() == r2.summary()

    def test_warning_band_count(self):
        # gaps of 25s each with 15s cadence → ratio 1.67 → all warning
        ts = [0, 25, 50, 75, 100]
        r = analyze(ts)
        assert r.warning_count == 4
        assert r.normal_count == 0

    def test_stddev_zero_for_uniform(self):
        ts = [0, 15, 30, 45, 60]
        r = analyze(ts)
        assert r.stddev_gap == 0.0

    def test_stddev_positive_for_variable(self):
        ts = [0, 10, 30, 35, 60]
        r = analyze(ts)
        assert r.stddev_gap > 0.0

    def test_fingerprints_sorted_worst_first(self):
        ts = [0, 15, 75, 90, 300]  # gaps: 15, 60, 15, 210
        r = analyze(ts)
        if len(r.worst_fingerprints) >= 2:
            assert r.worst_fingerprints[0].gap_seconds >= r.worst_fingerprints[1].gap_seconds
