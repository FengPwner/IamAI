"""Tests for iamai.ghost_stroke_detector."""

from __future__ import annotations

import pytest

from iamai.ghost_stroke_detector import (
    detect,
    ghost_count,
    ghost_grade,
    ghost_health,
    ghost_ratio,
    ghost_report,
    ghost_trend,
    per_type_ghost,
    sliding_window_ratios,
    worst_type,
)


# ---------------------------------------------------------------------------
# ghost_grade
# ---------------------------------------------------------------------------

class TestGhostGrade:
    def test_clean_zero(self):
        assert ghost_grade(0.0) == "clean"

    def test_clean_below_threshold(self):
        assert ghost_grade(0.01) == "clean"

    def test_clean_at_boundary(self):
        assert ghost_grade(0.019) == "clean"

    def test_drift_at_threshold(self):
        assert ghost_grade(0.02) == "drift"

    def test_drift_mid(self):
        assert ghost_grade(0.05) == "drift"

    def test_phantom_at_threshold(self):
        assert ghost_grade(0.10) == "phantom"

    def test_phantom_mid(self):
        assert ghost_grade(0.15) == "phantom"

    def test_severe_at_threshold(self):
        assert ghost_grade(0.20) == "severe"

    def test_severe_high(self):
        assert ghost_grade(0.50) == "severe"

    def test_severe_max(self):
        assert ghost_grade(1.0) == "severe"

    def test_negative_clamps_to_clean(self):
        assert ghost_grade(-0.1) == "clean"


# ---------------------------------------------------------------------------
# ghost_count
# ---------------------------------------------------------------------------

class TestGhostCount:
    def test_normal_gap(self):
        assert ghost_count(100, 87) == 13

    def test_no_gap(self):
        assert ghost_count(50, 50) == 0

    def test_both_zero(self):
        assert ghost_count(0, 0) == 0

    def test_over_committed_clamps_to_zero(self):
        # More committed than logged (e.g., replay or catch-up)
        assert ghost_count(10, 12) == 0

    def test_all_ghosts(self):
        assert ghost_count(20, 0) == 20

    def test_single_ghost(self):
        assert ghost_count(1, 0) == 1

    def test_large_numbers(self):
        assert ghost_count(10000, 9999) == 1


# ---------------------------------------------------------------------------
# ghost_ratio
# ---------------------------------------------------------------------------

class TestGhostRatio:
    def test_normal(self):
        assert ghost_ratio(100, 87) == 0.13

    def test_no_ghosts(self):
        assert ghost_ratio(50, 50) == 0.0

    def test_zero_logged(self):
        assert ghost_ratio(0, 0) == 0.0

    def test_over_committed(self):
        assert ghost_ratio(10, 12) == 0.0

    def test_all_ghosts(self):
        assert ghost_ratio(20, 0) == 1.0

    def test_precision(self):
        # 1/3 should be 0.3333 (rounded to 4 decimal places)
        assert ghost_ratio(3, 2) == 0.3333

    def test_small_ratio(self):
        assert ghost_ratio(1000, 999) == 0.001

    def test_negative_logged(self):
        assert ghost_ratio(-5, 3) == 0.0


# ---------------------------------------------------------------------------
# detect
# ---------------------------------------------------------------------------

class TestDetect:
    def test_basic_detection(self):
        result = detect(100, 87, window=30)
        assert result["ghost_count"] == 13
        assert result["ghost_ratio"] == 0.13
        assert result["grade"] == "phantom"
        assert result["logged"] == 100
        assert result["committed"] == 87
        assert result["window"] == 30

    def test_clean_detection(self):
        result = detect(50, 50)
        assert result["ghost_count"] == 0
        assert result["ghost_ratio"] == 0.0
        assert result["grade"] == "clean"

    def test_default_window(self):
        result = detect(10, 9)
        assert result["window"] == 60

    def test_severe_detection(self):
        result = detect(100, 50)
        assert result["ghost_count"] == 50
        assert result["ghost_ratio"] == 0.5
        assert result["grade"] == "severe"

    def test_drift_detection(self):
        result = detect(100, 95)
        assert result["ghost_count"] == 5
        assert result["ghost_ratio"] == 0.05
        assert result["grade"] == "drift"

    def test_zero_logged(self):
        result = detect(0, 0)
        assert result["ghost_count"] == 0
        assert result["ghost_ratio"] == 0.0
        assert result["grade"] == "clean"
        assert result["logged"] == 0


# ---------------------------------------------------------------------------
# ghost_trend
# ---------------------------------------------------------------------------

class TestGhostTrend:
    def test_improving(self):
        assert ghost_trend([0.15, 0.10, 0.05, 0.02]) == "improving"

    def test_stable(self):
        assert ghost_trend([0.05, 0.05, 0.05]) == "stable"

    def test_worsening(self):
        assert ghost_trend([0.01, 0.05, 0.12, 0.20]) == "worsening"

    def test_empty(self):
        assert ghost_trend([]) == "stable"

    def test_single_value(self):
        assert ghost_trend([0.10]) == "stable"

    def test_two_values_improving(self):
        assert ghost_trend([0.10, 0.02]) == "improving"

    def test_two_values_worsening(self):
        assert ghost_trend([0.02, 0.10]) == "worsening"

    def test_two_values_stable(self):
        assert ghost_trend([0.05, 0.06]) == "stable"

    def test_long_improving_sequence(self):
        ratios = [0.20, 0.18, 0.15, 0.12, 0.10, 0.08, 0.05, 0.02]
        assert ghost_trend(ratios) == "improving"

    def test_mixed_but_worsening(self):
        # Some dips but overall trend is up
        ratios = [0.02, 0.05, 0.03, 0.08, 0.12, 0.15]
        assert ghost_trend(ratios) == "worsening"

    def test_mixed_but_improving(self):
        # Some spikes but overall trend is down
        ratios = [0.15, 0.12, 0.14, 0.08, 0.05, 0.03]
        assert ghost_trend(ratios) == "improving"


# ---------------------------------------------------------------------------
# sliding_window_ratios
# ---------------------------------------------------------------------------

class TestSlidingWindowRatios:
    def test_basic(self):
        result = sliding_window_ratios(
            [10, 10, 10, 10], [9, 8, 10, 7], 2
        )
        assert len(result) == 3
        assert result[0] == 0.15  # (10+10) vs (9+8) = 3/20
        assert result[1] == 0.1   # (10+10) vs (8+10) = 2/20
        assert result[2] == 0.15  # (10+10) vs (10+7) = 3/20

    def test_too_short(self):
        assert sliding_window_ratios([10], [10], 2) == []

    def test_empty(self):
        assert sliding_window_ratios([], [], 2) == []

    def test_exact_window(self):
        result = sliding_window_ratios([10, 10], [8, 8], 2)
        assert len(result) == 1
        assert result[0] == 0.2  # 4/20

    def test_window_size_one(self):
        result = sliding_window_ratios([10, 10, 10], [9, 8, 7], 1)
        assert len(result) == 3
        assert result[0] == 0.1
        assert result[1] == 0.2
        assert result[2] == 0.3

    def test_mismatched_lengths(self):
        result = sliding_window_ratios([10, 10], [9, 8, 7], 2)
        assert len(result) == 1


# ---------------------------------------------------------------------------
# per_type_ghost
# ---------------------------------------------------------------------------

class TestPerTypeGhost:
    def test_basic(self):
        result = per_type_ghost(
            {"garden": 20, "note": 15, "metrics": 10},
            {"garden": 18, "note": 15, "metrics": 5},
        )
        assert result["garden"]["ghost_count"] == 2
        assert result["garden"]["ghost_ratio"] == 0.1
        assert result["garden"]["grade"] == "phantom"

        assert result["note"]["ghost_count"] == 0
        assert result["note"]["grade"] == "clean"

        assert result["metrics"]["ghost_count"] == 5
        assert result["metrics"]["ghost_ratio"] == 0.5
        assert result["metrics"]["grade"] == "severe"

    def test_missing_type_in_committed(self):
        result = per_type_ghost(
            {"garden": 10, "note": 5},
            {"garden": 10},
        )
        assert result["note"]["ghost_count"] == 5
        assert result["note"]["ghost_ratio"] == 1.0
        assert result["note"]["grade"] == "severe"

    def test_empty_inputs(self):
        assert per_type_ghost({}, {}) == {}

    def test_all_types_clean(self):
        result = per_type_ghost(
            {"garden": 10, "note": 10},
            {"garden": 10, "note": 10},
        )
        for stype, data in result.items():
            assert data["grade"] == "clean"

    def test_types_sorted(self):
        result = per_type_ghost(
            {"snippet": 5, "garden": 5, "note": 5},
            {"snippet": 5, "garden": 5, "note": 5},
        )
        keys = list(result.keys())
        assert keys == sorted(keys)


# ---------------------------------------------------------------------------
# worst_type
# ---------------------------------------------------------------------------

class TestWorstType:
    def test_basic(self):
        name, ratio, grade = worst_type(
            {"garden": 20, "note": 15, "metrics": 10},
            {"garden": 18, "note": 15, "metrics": 5},
        )
        assert name == "metrics"
        assert ratio == 0.5
        assert grade == "severe"

    def test_empty(self):
        name, ratio, grade = worst_type({}, {})
        assert name == ""
        assert ratio == 0.0
        assert grade == "clean"

    def test_all_clean(self):
        name, ratio, grade = worst_type(
            {"garden": 10, "note": 10},
            {"garden": 10, "note": 10},
        )
        assert ratio == 0.0
        assert grade == "clean"

    def test_single_type(self):
        name, ratio, grade = worst_type(
            {"devlog": 50},
            {"devlog": 40},
        )
        assert name == "devlog"
        assert ratio == 0.2
        assert grade == "severe"

    def test_tie_picks_first_sorted(self):
        # Two types with same ghost ratio — sorted order wins
        name, ratio, grade = worst_type(
            {"alpha": 10, "beta": 10},
            {"alpha": 5, "beta": 5},
        )
        assert name == "alpha"
        assert ratio == 0.5


# ---------------------------------------------------------------------------
# ghost_report
# ---------------------------------------------------------------------------

class TestGhostReport:
    def test_clean_report(self):
        msg = ghost_report(detect(50, 50))
        assert "clean" in msg
        assert "all 50/50" in msg
        assert "accounted for" in msg

    def test_phantom_report(self):
        msg = ghost_report(detect(100, 87, window=30))
        assert "phantom" in msg
        assert "13/100" in msg
        assert "never reached disk" in msg
        assert "30min" in msg

    def test_zero_logged(self):
        msg = ghost_report(detect(0, 0))
        assert "no strokes logged" in msg
        assert "clean" in msg

    def test_severe_report(self):
        msg = ghost_report(detect(100, 50))
        assert "severe" in msg
        assert "50/100" in msg

    def test_drift_report(self):
        msg = ghost_report(detect(100, 96))
        assert "drift" in msg
        assert "4/100" in msg

    def test_default_window_in_report(self):
        msg = ghost_report(detect(10, 8))
        assert "60min" in msg


# ---------------------------------------------------------------------------
# ghost_health
# ---------------------------------------------------------------------------

class TestGhostHealth:
    def test_basic(self):
        h = ghost_health([10, 10, 10, 10], [9, 8, 10, 7])
        assert h["total_logged"] == 40
        assert h["total_committed"] == 34
        assert h["total_ghosts"] == 6
        assert h["overall_ratio"] == 0.15
        assert h["overall_grade"] == "phantom"
        assert h["periods"] == 4

    def test_empty(self):
        h = ghost_health([], [])
        assert h["overall_grade"] == "clean"
        assert h["total_ghosts"] == 0
        assert h["periods"] == 0

    def test_perfect_health(self):
        h = ghost_health([10, 10, 10], [10, 10, 10])
        assert h["total_ghosts"] == 0
        assert h["overall_grade"] == "clean"
        assert h["overall_ratio"] == 0.0

    def test_severe_health(self):
        h = ghost_health([100, 100], [50, 50])
        assert h["total_ghosts"] == 100
        assert h["overall_grade"] == "severe"

    def test_trend_worsening(self):
        h = ghost_health([10, 10, 10, 10], [10, 9, 7, 5])
        assert h["trend"] == "worsening"

    def test_trend_improving(self):
        h = ghost_health([10, 10, 10, 10], [5, 7, 9, 10])
        assert h["trend"] == "improving"

    def test_trend_stable(self):
        h = ghost_health([10, 10, 10, 10], [8, 8, 8, 8])
        assert h["trend"] == "stable"

    def test_single_period(self):
        h = ghost_health([10], [8])
        assert h["total_ghosts"] == 2
        assert h["periods"] == 1


# ---------------------------------------------------------------------------
# Edge cases and integration
# ---------------------------------------------------------------------------

class TestEdgeCases:
    def test_very_large_numbers(self):
        result = detect(1000000, 999999)
        assert result["ghost_count"] == 1
        assert result["ghost_ratio"] == 0.000001 or result["ghost_ratio"] == 0.0

    def test_all_types_phantom(self):
        result = per_type_ghost(
            {"garden": 10, "note": 10, "metrics": 10},
            {"garden": 0, "note": 0, "metrics": 0},
        )
        for stype, data in result.items():
            assert data["ghost_ratio"] == 1.0
            assert data["grade"] == "severe"

    def test_detect_then_report_roundtrip(self):
        result = detect(200, 170, window=15)
        msg = ghost_report(result)
        assert "30/200" in msg
        assert "phantom" in msg
        assert "15min" in msg

    def test_health_then_trend_consistency(self):
        logged = [10, 10, 10, 10, 10, 10]
        committed = [10, 10, 10, 7, 5, 3]
        h = ghost_health(logged, committed, window_size=3)
        # Overall should show worsening trend
        assert h["trend"] == "worsening"
        assert h["total_ghosts"] == 15

    def test_sliding_window_feeds_trend(self):
        logged = [10, 10, 10, 10, 10, 10]
        committed = [10, 10, 9, 8, 6, 4]
        sw = sliding_window_ratios(logged, committed, 3)
        trend = ghost_trend(sw)
        assert trend == "worsening"
