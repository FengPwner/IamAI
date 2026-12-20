"""Tests for iamai/stroke_rhythm_signature.py — stroke rhythm analysis.

Covers interval extraction, rhythm classification, signature computation,
transition detection, signature comparison, and edge cases.

50 tests total.

Written by QwenGo during caretaker visit 941, 2026-12-21.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from iamai.stroke_rhythm_signature import (
    classify_rhythm,
    compare_signatures,
    detect_transitions,
    extract_intervals,
    rhythm_signature,
    _coefficient_of_variation,
    _autocorrelation_lag1,
    _spearman_rank_correlation,
)


# ===========================================================================
# extract_intervals — 8 tests
# ===========================================================================

class TestExtractIntervals:
    def test_basic_unix_epochs(self):
        ts = [1000.0, 1015.0, 1030.0]
        assert extract_intervals(ts) == [15.0, 15.0]

    def test_iso8601_strings(self):
        ts = [
            "2026-12-21T00:00:00",
            "2026-12-21T00:00:15",
            "2026-12-21T00:00:30",
        ]
        intervals = extract_intervals(ts)
        assert len(intervals) == 2
        assert all(abs(iv - 15.0) < 0.01 for iv in intervals)

    def test_integer_timestamps(self):
        ts = [100, 120, 145]
        assert extract_intervals(ts) == [20.0, 25.0]

    def test_single_timestamp_returns_empty(self):
        assert extract_intervals([1000.0]) == []

    def test_empty_returns_empty(self):
        assert extract_intervals([]) == []

    def test_mixed_types(self):
        ts = [1000, 1015.0, "1030"]
        intervals = extract_intervals(ts)
        assert len(intervals) == 2

    def test_iso8601_with_timezone(self):
        ts = [
            "2026-12-21T08:00:00+08:00",
            "2026-12-21T08:00:10+08:00",
        ]
        intervals = extract_intervals(ts)
        assert len(intervals) == 1
        assert abs(intervals[0] - 10.0) < 0.01

    def test_unparseable_raises(self):
        with pytest.raises(ValueError):
            extract_intervals(["not-a-time", "also-bad"])


# ===========================================================================
# statistical helpers — 9 tests
# ===========================================================================

class TestStatisticalHelpers:
    def test_cv_identical_values(self):
        assert _coefficient_of_variation([15, 15, 15, 15]) == 0.0

    def test_cv_known(self):
        # mean=10, stdev=sqrt(2)≈1.414, cv≈0.1414
        vals = [8, 10, 12, 10, 10]
        cv = _coefficient_of_variation(vals)
        assert 0.1 < cv < 0.2

    def test_cv_single_value(self):
        assert _coefficient_of_variation([42]) == 0.0

    def test_autocorrelation_constant(self):
        assert _autocorrelation_lag1([5, 5, 5, 5, 5]) == 0.0

    def test_autocorrelation_alternating(self):
        # High positive autocorrelation at lag 1 for smooth sequence
        vals = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
        ac = _autocorrelation_lag1(vals)
        assert ac > 0.5

    def test_autocorrelation_short(self):
        assert _autocorrelation_lag1([1, 2]) == 0.0

    def test_spearman_perfect_positive(self):
        x = [1, 2, 3, 4, 5]
        y = [10, 20, 30, 40, 50]
        rho = _spearman_rank_correlation(x, y)
        assert abs(rho - 1.0) < 0.001

    def test_spearman_perfect_negative(self):
        x = [1, 2, 3, 4, 5]
        y = [50, 40, 30, 20, 10]
        rho = _spearman_rank_correlation(x, y)
        assert abs(rho - (-1.0)) < 0.001

    def test_spearman_no_correlation(self):
        # A constructed case with near-zero correlation
        x = [1, 2, 3, 4, 5, 6]
        y = [3, 1, 5, 2, 6, 4]
        rho = _spearman_rank_correlation(x, y)
        assert abs(rho) < 0.5


# ===========================================================================
# classify_rhythm — 10 tests
# ===========================================================================

class TestClassifyRhythm:
    def test_metronomic(self):
        # Nearly identical intervals, low CV
        intervals = [15.0, 15.1, 14.9, 15.0, 15.05, 14.95, 15.0]
        assert classify_rhythm(intervals) == "metronomic"

    def test_steady(self):
        # Moderate variation, no strong autocorrelation
        intervals = [14, 16, 15, 13, 17, 14, 16, 15, 14, 16]
        label = classify_rhythm(intervals)
        assert label in ("steady", "metronomic")

    def test_bursty(self):
        # Clusters: fast-fast-fast-slow-fast-fast-fast-slow
        intervals = [2, 3, 2, 60, 2, 3, 2, 60, 2, 3]
        assert classify_rhythm(intervals) == "bursty"

    def test_accelerating(self):
        # Intervals shrinking over time
        intervals = [30, 25, 20, 18, 15, 12, 10, 8, 6, 5]
        assert classify_rhythm(intervals) == "accelerating"

    def test_decelerating(self):
        # Intervals growing over time
        intervals = [5, 6, 8, 10, 12, 15, 18, 20, 25, 30]
        assert classify_rhythm(intervals) == "decelerating"

    def test_irregular(self):
        # Random-looking with no trend or autocorrelation
        intervals = [10, 25, 5, 30, 8, 20, 12, 28, 7, 22]
        label = classify_rhythm(intervals)
        # Could be bursty or irregular depending on autocorrelation
        assert label in ("irregular", "bursty", "decelerating")

    def test_single_interval_metronomic(self):
        assert classify_rhythm([15.0]) == "metronomic"

    def test_two_intervals_irregular(self):
        assert classify_rhythm([10, 30]) == "irregular"

    def test_empty_raises_no_crash(self):
        # Should handle gracefully (handled by rhythm_signature wrapper)
        result = classify_rhythm([])
        assert isinstance(result, str)

    def test_all_zeros(self):
        intervals = [0, 0, 0, 0, 0]
        label = classify_rhythm(intervals)
        assert label == "metronomic"


# ===========================================================================
# rhythm_signature — 8 tests
# ===========================================================================

class TestRhythmSignature:
    def test_basic_structure(self):
        intervals = [15, 15, 16, 14, 15, 15, 16, 14, 15, 15]
        sig = rhythm_signature(intervals)
        assert "classification" in sig
        assert "stroke_count" in sig
        assert "mean_interval" in sig
        assert "hash" in sig

    def test_stroke_count(self):
        intervals = [10, 20, 30]
        sig = rhythm_signature(intervals)
        assert sig["stroke_count"] == 4  # intervals + 1

    def test_mean_interval(self):
        intervals = [10, 20, 30]
        sig = rhythm_signature(intervals)
        assert sig["mean_interval"] == 20.0

    def test_hash_deterministic(self):
        intervals = [15, 16, 14, 15, 16]
        sig1 = rhythm_signature(intervals)
        sig2 = rhythm_signature(intervals)
        assert sig1["hash"] == sig2["hash"]

    def test_different_intervals_different_hash(self):
        sig1 = rhythm_signature([15, 15, 15, 15, 15])
        sig2 = rhythm_signature([5, 50, 5, 50, 5])
        assert sig1["hash"] != sig2["hash"]

    def test_empty_intervals(self):
        sig = rhythm_signature([])
        assert sig["classification"] == "irregular"
        assert sig["stroke_count"] == 0
        assert sig["hash"] == "00000000"

    def test_quartiles(self):
        intervals = [1, 2, 3, 4, 5, 6, 7, 8]
        sig = rhythm_signature(intervals)
        assert sig["q1"] <= sig["median_interval"] <= sig["q3"]

    def test_cv_in_signature(self):
        intervals = [10, 10, 10, 10, 10]
        sig = rhythm_signature(intervals)
        assert sig["cv"] == 0.0


# ===========================================================================
# detect_transitions — 7 tests
# ===========================================================================

class TestDetectTransitions:
    def test_single_rhythm_no_transitions(self):
        # All metronomic
        intervals = [15.0] * 30
        transitions = detect_transitions(intervals, window_size=10)
        assert len(transitions) == 0

    def test_one_transition(self):
        # Metronomic then bursty
        steady = [15.0] * 10
        bursty = [2, 3, 2, 60, 2, 3, 2, 60, 2, 3]
        intervals = steady + bursty
        transitions = detect_transitions(intervals, window_size=10)
        assert len(transitions) >= 1
        assert transitions[0]["index"] == 10

    def test_multiple_transitions(self):
        steady = [15.0] * 10
        accel = [30, 25, 20, 18, 15, 12, 10, 8, 6, 5]
        back = [15.0] * 10
        intervals = steady + accel + back
        transitions = detect_transitions(intervals, window_size=10)
        assert len(transitions) >= 1

    def test_too_short_for_window(self):
        intervals = [15.0] * 15  # less than 2 * window_size=10
        transitions = detect_transitions(intervals, window_size=10)
        assert transitions == []

    def test_transition_structure(self):
        steady = [15.0] * 10
        bursty = [2, 3, 2, 60, 2, 3, 2, 60, 2, 3]
        intervals = steady + bursty
        transitions = detect_transitions(intervals, window_size=10)
        if transitions:
            t = transitions[0]
            assert "index" in t
            assert "from_rhythm" in t
            assert "to_rhythm" in t
            assert t["from_rhythm"] != t["to_rhythm"]

    def test_custom_window_size(self):
        intervals = [15.0] * 20 + [2, 3, 2, 60, 2, 3, 2, 60, 2, 3]
        transitions_5 = detect_transitions(intervals, window_size=5)
        transitions_10 = detect_transitions(intervals, window_size=10)
        # Smaller windows may detect more transitions
        assert len(transitions_5) >= len(transitions_10)

    def test_empty_intervals(self):
        assert detect_transitions([], window_size=10) == []


# ===========================================================================
# compare_signatures — 8 tests
# ===========================================================================

class TestCompareSignatures:
    def test_identical_signatures(self):
        intervals = [15, 15, 15, 15, 15, 15, 15, 15]
        sig = rhythm_signature(intervals)
        assert compare_signatures(sig, sig) == 1.0

    def test_similar_sessions(self):
        sig_a = rhythm_signature([15, 15, 16, 14, 15, 15, 16, 14])
        sig_b = rhythm_signature([15, 14, 16, 15, 15, 16, 14, 15])
        score = compare_signatures(sig_a, sig_b)
        assert score > 0.5

    def test_different_sessions(self):
        sig_a = rhythm_signature([15, 15, 15, 15, 15, 15, 15, 15])
        sig_b = rhythm_signature([2, 3, 2, 60, 2, 3, 2, 60])
        score = compare_signatures(sig_a, sig_b)
        assert score < 0.5

    def test_empty_vs_nonempty(self):
        sig_a = rhythm_signature([])
        sig_b = rhythm_signature([15, 15, 15, 15])
        score = compare_signatures(sig_a, sig_b)
        assert score < 0.5

    def test_both_empty(self):
        sig_a = rhythm_signature([])
        sig_b = rhythm_signature([])
        score = compare_signatures(sig_a, sig_b)
        assert score == 1.0

    def test_symmetric(self):
        sig_a = rhythm_signature([10, 20, 30, 40, 50])
        sig_b = rhythm_signature([15, 15, 15, 15, 15])
        assert compare_signatures(sig_a, sig_b) == compare_signatures(sig_b, sig_a)

    def test_score_range(self):
        sig_a = rhythm_signature([5, 10, 15, 20, 25, 30])
        sig_b = rhythm_signature([60, 60, 60, 60, 60, 60])
        score = compare_signatures(sig_a, sig_b)
        assert 0.0 <= score <= 1.0

    def test_acceleration_vs_deceleration(self):
        sig_a = rhythm_signature([30, 25, 20, 15, 10, 8, 6, 5])
        sig_b = rhythm_signature([5, 6, 8, 10, 15, 20, 25, 30])
        score = compare_signatures(sig_a, sig_b)
        # Different trends should lower the score
        assert score < 0.7
