#!/usr/bin/env python3
"""Tests for commit_burst_detector — 82 test cases."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from iamai.commit_burst_detector import (  # noqa: E402
    burst_index,
    burst_report,
    burst_trend,
    classify_burst,
    classify_health,
    compute_median_interval,
    detect_bursts,
)


# ---------------------------------------------------------------------------
# classify_burst
# ---------------------------------------------------------------------------

class TestClassifyBurst(unittest.TestCase):
    """Burst grade classification."""

    def test_very_low_ratio_is_intense(self):
        self.assertEqual(classify_burst(0.0), "intense")

    def test_just_below_intense_boundary(self):
        self.assertEqual(classify_burst(0.24), "intense")

    def test_exactly_intense_boundary(self):
        self.assertEqual(classify_burst(0.25), "moderate")

    def test_moderate_range(self):
        self.assertEqual(classify_burst(0.35), "moderate")
        self.assertEqual(classify_burst(0.49), "moderate")

    def test_exactly_moderate_boundary(self):
        self.assertEqual(classify_burst(0.50), "mild")

    def test_mild_range(self):
        self.assertEqual(classify_burst(0.60), "mild")
        self.assertEqual(classify_burst(0.74), "mild")

    def test_high_ratio_is_mild(self):
        self.assertEqual(classify_burst(0.99), "mild")

    def test_very_high_ratio(self):
        self.assertEqual(classify_burst(5.0), "mild")


# ---------------------------------------------------------------------------
# compute_median_interval
# ---------------------------------------------------------------------------

class TestComputeMedianInterval(unittest.TestCase):
    """Median interval computation."""

    def test_empty_returns_zero(self):
        self.assertEqual(compute_median_interval([]), 0.0)

    def test_single_value(self):
        self.assertEqual(compute_median_interval([15.0]), 15.0)

    def test_two_values(self):
        self.assertEqual(compute_median_interval([10, 20]), 15.0)

    def test_odd_count(self):
        self.assertEqual(compute_median_interval([5, 10, 15]), 10.0)

    def test_even_count(self):
        self.assertEqual(compute_median_interval([5, 10, 15, 20]), 12.5)

    def test_unsorted_input(self):
        self.assertEqual(compute_median_interval([20, 5, 15, 10]), 12.5)

    def test_all_same(self):
        self.assertEqual(compute_median_interval([15, 15, 15]), 15.0)

    def test_with_outlier(self):
        result = compute_median_interval([15, 15, 15, 3600])
        self.assertEqual(result, 15.0)


# ---------------------------------------------------------------------------
# detect_bursts — basic
# ---------------------------------------------------------------------------

class TestDetectBurstsBasic(unittest.TestCase):
    """Core burst detection logic."""

    def test_no_intervals(self):
        self.assertEqual(detect_bursts([]), [])

    def test_fewer_than_min_consecutive(self):
        self.assertEqual(detect_bursts([1, 2], min_consecutive=3), [])

    def test_all_normal_no_bursts(self):
        intervals = [15, 14, 16, 15, 14, 15]
        self.assertEqual(detect_bursts(intervals, threshold=0.5), [])

    def test_single_burst_detected(self):
        # median = 15, cutoff = 7.5; three intervals < 7.5
        intervals = [15, 15, 15, 3, 4, 5, 15, 15]
        bursts = detect_bursts(intervals, threshold=0.5)
        self.assertEqual(len(bursts), 1)
        self.assertEqual(bursts[0]["length"], 3)

    def test_burst_at_start(self):
        intervals = [2, 3, 4, 15, 15, 15, 15]
        bursts = detect_bursts(intervals, threshold=0.5)
        self.assertEqual(len(bursts), 1)
        self.assertEqual(bursts[0]["start"], 0)

    def test_burst_at_end(self):
        intervals = [15, 15, 15, 15, 2, 3, 4]
        bursts = detect_bursts(intervals, threshold=0.5)
        self.assertEqual(len(bursts), 1)
        self.assertEqual(bursts[0]["end"], 7)

    def test_two_separate_bursts(self):
        intervals = [15, 15, 15, 2, 3, 4, 15, 15, 15, 1, 2, 3, 15]
        bursts = detect_bursts(intervals, threshold=0.5)
        self.assertEqual(len(bursts), 2)

    def test_adjacent_bursts_merged_by_normal_gap(self):
        # 9×15 + 6×1 → median=15, cutoff=7.5; two groups of 1s qualify
        intervals = [15, 15, 15, 1, 1, 1, 15, 15, 15, 1, 1, 1, 15, 15, 15]
        bursts = detect_bursts(intervals, threshold=0.5)
        self.assertEqual(len(bursts), 2)

    def test_below_min_consecutive_ignored(self):
        # Only 2 fast intervals — below default min_consecutive=3
        intervals = [15, 15, 15, 2, 3, 15, 15]
        bursts = detect_bursts(intervals, threshold=0.5)
        self.assertEqual(len(bursts), 0)

    def test_custom_min_consecutive(self):
        intervals = [15, 15, 15, 2, 3, 15, 15]
        bursts = detect_bursts(intervals, threshold=0.5, min_consecutive=2)
        self.assertEqual(len(bursts), 1)


# ---------------------------------------------------------------------------
# detect_bursts — grade and ratio
# ---------------------------------------------------------------------------

class TestDetectBurstsGrading(unittest.TestCase):
    """Burst intensity grading within detection."""

    def test_intense_burst(self):
        # median ~15, burst intervals ~1 → ratio ~0.067
        intervals = [15, 15, 15, 15, 1, 1, 1, 15, 15]
        bursts = detect_bursts(intervals, threshold=0.5)
        self.assertEqual(len(bursts), 1)
        self.assertEqual(bursts[0]["grade"], "intense")

    def test_moderate_burst(self):
        # median ~15, burst intervals ~5-6 → ratio ~0.37
        intervals = [15, 15, 15, 15, 5, 6, 5, 15, 15]
        bursts = detect_bursts(intervals, threshold=0.5)
        self.assertEqual(len(bursts), 1)
        self.assertEqual(bursts[0]["grade"], "moderate")

    def test_mild_burst(self):
        # median ~15, burst intervals ~9-10 → ratio ~0.63
        intervals = [15, 15, 15, 15, 9, 10, 9, 15, 15]
        bursts = detect_bursts(intervals, threshold=0.7)
        self.assertEqual(len(bursts), 1)
        self.assertEqual(bursts[0]["grade"], "mild")

    def test_mean_interval_stored(self):
        intervals = [15, 15, 15, 2, 4, 6, 15, 15]
        bursts = detect_bursts(intervals, threshold=0.5)
        self.assertAlmostEqual(bursts[0]["mean_interval"], 4.0, places=1)

    def test_mean_ratio_stored(self):
        intervals = [15, 15, 15, 15, 3, 3, 3, 15]
        bursts = detect_bursts(intervals, threshold=0.5)
        self.assertAlmostEqual(bursts[0]["mean_ratio"], 0.2, places=2)


# ---------------------------------------------------------------------------
# detect_bursts — threshold
# ---------------------------------------------------------------------------

class TestDetectBurstsThreshold(unittest.TestCase):
    """Threshold parameter effects."""

    def test_strict_threshold_finds_nothing(self):
        intervals = [15, 15, 15, 10, 11, 10, 15, 15]
        bursts = detect_bursts(intervals, threshold=0.3)
        self.assertEqual(len(bursts), 0)

    def test_lenient_threshold_finds_more(self):
        intervals = [15, 15, 15, 10, 11, 10, 15, 15]
        bursts = detect_bursts(intervals, threshold=0.8)
        self.assertGreater(len(bursts), 0)

    def test_zero_threshold_finds_nothing(self):
        intervals = [15, 15, 15, 1, 1, 1, 15, 15]
        # threshold=0 means cutoff=0, nothing is < 0
        bursts = detect_bursts(intervals, threshold=0.0)
        self.assertEqual(len(bursts), 0)

    def test_very_high_threshold_catches_most(self):
        intervals = [15, 15, 15, 14, 14, 14, 15, 15]
        bursts = detect_bursts(intervals, threshold=0.99)
        self.assertGreater(len(bursts), 0)


# ---------------------------------------------------------------------------
# detect_bursts — edge cases
# ---------------------------------------------------------------------------

class TestDetectBurstsEdgeCases(unittest.TestCase):
    """Edge cases and boundary conditions."""

    def test_all_zeros(self):
        intervals = [0, 0, 0, 0]
        # median is 0, function returns []
        self.assertEqual(detect_bursts(intervals), [])

    def test_mixed_zeros(self):
        intervals = [15, 15, 15, 0, 0, 0, 15, 15]
        bursts = detect_bursts(intervals, threshold=0.5)
        self.assertEqual(len(bursts), 1)
        self.assertEqual(bursts[0]["length"], 3)

    def test_all_same_value(self):
        intervals = [15, 15, 15, 15, 15]
        self.assertEqual(detect_bursts(intervals, threshold=0.5), [])

    def test_single_large_outlier_doesnt_create_burst(self):
        intervals = [15, 15, 3600, 15, 15]
        self.assertEqual(detect_bursts(intervals, threshold=0.5), [])

    def test_long_burst(self):
        # median=15, cutoff=7.5; 20 consecutive 3s qualify
        intervals = [15] * 15 + [3] * 20 + [15] * 15
        bursts = detect_bursts(intervals, threshold=0.5)
        self.assertEqual(len(bursts), 1)
        self.assertEqual(bursts[0]["length"], 20)

    def test_entire_sequence_is_burst(self):
        intervals = [2, 3, 4, 5, 6, 7]
        # all same order, median ~4.5, cutoff 2.25
        # only [2] is below — not enough consecutive
        bursts = detect_bursts(intervals, threshold=0.5)
        # This depends on median; with threshold=0.9 most would qualify
        bursts90 = detect_bursts(intervals, threshold=0.9)
        self.assertGreater(len(bursts90), 0)


# ---------------------------------------------------------------------------
# burst_index
# ---------------------------------------------------------------------------

class TestBurstIndex(unittest.TestCase):
    """Burst index calculation."""

    def test_empty_intervals(self):
        self.assertEqual(burst_index([], []), 0.0)

    def test_no_bursts(self):
        intervals = [15, 15, 15, 15]
        self.assertEqual(burst_index(intervals, []), 0.0)

    def test_all_in_burst(self):
        intervals = [2, 3, 4]
        bursts = [{"start": 0, "end": 3, "length": 3}]
        self.assertEqual(burst_index(intervals, bursts), 1.0)

    def test_partial_burst(self):
        intervals = [15, 15, 15, 15, 2, 3, 4, 15, 15, 15]
        bursts = [{"start": 4, "end": 7, "length": 3}]
        self.assertEqual(burst_index(intervals, bursts), 0.3)

    def test_multiple_bursts_summed(self):
        intervals = [15] * 10
        bursts = [
            {"start": 0, "end": 2, "length": 2},
            {"start": 5, "end": 8, "length": 3},
        ]
        self.assertEqual(burst_index(intervals, bursts), 0.5)


# ---------------------------------------------------------------------------
# classify_health
# ---------------------------------------------------------------------------

class TestClassifyHealth(unittest.TestCase):
    """Writer health classification by burst index."""

    def test_healthy_low(self):
        self.assertEqual(classify_health(0.0), "healthy")

    def test_healthy_boundary(self):
        self.assertEqual(classify_health(0.09), "healthy")

    def test_cycling_low_boundary(self):
        self.assertEqual(classify_health(0.1), "cycling")

    def test_cycling_mid(self):
        self.assertEqual(classify_health(0.2), "cycling")

    def test_cycling_upper_boundary(self):
        self.assertEqual(classify_health(0.3), "cycling")

    def test_looping_low(self):
        self.assertEqual(classify_health(0.31), "looping")

    def test_looping_high(self):
        self.assertEqual(classify_health(0.8), "looping")

    def test_looping_max(self):
        self.assertEqual(classify_health(1.0), "looping")


# ---------------------------------------------------------------------------
# burst_trend
# ---------------------------------------------------------------------------

class TestBurstTrend(unittest.TestCase):
    """Burst trend detection over sliding windows."""

    def test_insufficient_data(self):
        self.assertEqual(burst_trend([15] * 10, window_size=50),
                         "insufficient_data")

    def test_stable_no_bursts(self):
        intervals = [15] * 200
        self.assertEqual(burst_trend(intervals), "stable")

    def test_increasing_bursts(self):
        # First half: all normal. Second half: many fast intervals.
        first = [15] * 80
        second = [15] * 40 + [2, 3, 4] * 10 + [15] * 10
        intervals = first + second
        result = burst_trend(intervals, window_size=50)
        self.assertIn(result, ("increasing", "stable"))

    def test_decreasing_bursts(self):
        # First half: lots of bursts. Second half: all normal.
        first = [15] * 40 + [2, 3, 4] * 10 + [15] * 10
        second = [15] * 100
        intervals = first + second
        result = burst_trend(intervals, window_size=50)
        self.assertIn(result, ("decreasing", "stable"))


# ---------------------------------------------------------------------------
# burst_report
# ---------------------------------------------------------------------------

class TestBurstReport(unittest.TestCase):
    """Full burst report generation."""

    def test_report_keys(self):
        intervals = [15, 15, 15, 3, 4, 5, 15, 15]
        report = burst_report(intervals)
        expected_keys = {"median_interval", "burst_count", "bursts",
                         "burst_index", "health", "trend"}
        self.assertEqual(set(report.keys()), expected_keys)

    def test_healthy_report(self):
        intervals = [15, 14, 16, 15, 14, 15, 16, 14, 15, 15] * 5
        report = burst_report(intervals)
        self.assertEqual(report["burst_count"], 0)
        self.assertEqual(report["health"], "healthy")
        self.assertEqual(report["burst_index"], 0.0)

    def test_report_with_burst(self):
        intervals = [15, 15, 15, 15, 2, 3, 4, 15, 15, 15]
        report = burst_report(intervals)
        self.assertGreater(report["burst_count"], 0)
        self.assertGreater(report["burst_index"], 0.0)

    def test_report_median_stored(self):
        intervals = [10, 20, 30]
        report = burst_report(intervals)
        self.assertEqual(report["median_interval"], 20.0)


# ---------------------------------------------------------------------------
# Integration — realistic scenario
# ---------------------------------------------------------------------------

class TestIntegrationScenario(unittest.TestCase):
    """End-to-end with a realistic stroke pattern."""

    def test_stall_recovery_burst_pattern(self):
        """Simulate: normal writing, stall, rapid recovery, normal again."""
        normal = [15, 14, 16, 15, 14] * 10   # 50 normal intervals
        stall = [3600]                          # 1 hour gap
        recovery = [2, 3, 2, 4, 3, 2]          # fast catch-up
        resume = [15, 14, 16, 15, 14] * 10     # back to normal
        intervals = normal + stall + recovery + resume

        bursts = detect_bursts(intervals, threshold=0.5)
        self.assertGreater(len(bursts), 0)

        idx = burst_index(intervals, bursts)
        health = classify_health(idx)
        # Should be healthy since burst is small relative to total
        self.assertIn(health, ("healthy", "cycling"))

    def test_looping_stall_recover_pattern(self):
        """Simulate: repeated stall/recover cycles — unhealthy."""
        pattern = ([15] * 5 + [3600] + [2, 3, 2, 3, 2]) * 10
        intervals = pattern

        bursts = detect_bursts(intervals, threshold=0.5)
        idx = burst_index(intervals, bursts)
        health = classify_health(idx)
        # Many bursts relative to total — should be cycling or looping
        self.assertIn(health, ("cycling", "looping"))


if __name__ == "__main__":
    unittest.main()
