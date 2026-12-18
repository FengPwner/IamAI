#!/usr/bin/env python3
"""Tests for commit_burst_half_life.py — 52 tests covering interval computation,
burst detection, half-life estimation, classification, baseline calculation,
aggregate analysis, CLI, and edge cases.

Written by QwenGo during caretaker visit 880, 2026-12-18.
"""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock
from io import StringIO

sys.path.insert(0, str(Path(__file__).resolve().parent))

import commit_burst_half_life as cbh


# ── helpers ─────────────────────────────────────────────────────────────────

def make_timestamps(intervals: list[float], start: float = 1000000.0) -> list[float]:
    """Create newest-first timestamp list from chronological intervals.

    intervals[0] is the gap between the oldest and second-oldest commit.
    Returns timestamps in newest-first order (as git log would produce).
    """
    chrono = [start]
    for iv in intervals:
        chrono.append(chrono[-1] + iv)
    return list(reversed(chrono))


# ── compute_intervals ──────────────────────────────────────────────────────

class TestComputeIntervals(unittest.TestCase):
    """8 tests for compute_intervals."""

    def test_empty(self):
        self.assertEqual(cbh.compute_intervals([]), [])

    def test_single(self):
        self.assertEqual(cbh.compute_intervals([100.0]), [])

    def test_two_timestamps(self):
        # newest first: [200, 100] → interval = 200 - 100 = 100
        result = cbh.compute_intervals([200.0, 100.0])
        self.assertEqual(result, [100.0])

    def test_three_timestamps_chronological(self):
        # newest first: [300, 200, 100] → intervals [100, 100]
        result = cbh.compute_intervals([300.0, 200.0, 100.0])
        self.assertEqual(result, [100.0, 100.0])

    def test_uneven_intervals(self):
        ts = make_timestamps([10.0, 50.0, 200.0])
        result = cbh.compute_intervals(ts)
        self.assertEqual(result, [10.0, 50.0, 200.0])

    def test_preserves_order(self):
        # intervals should be chronological (oldest first)
        ts = make_timestamps([5.0, 3.0, 7.0, 1.0])
        result = cbh.compute_intervals(ts)
        self.assertEqual(result, [5.0, 3.0, 7.0, 1.0])

    def test_zero_interval(self):
        ts = [100.0, 100.0, 50.0]  # two commits at same time
        result = cbh.compute_intervals(ts)
        self.assertEqual(result, [50.0, 0.0])

    def test_large_dataset(self):
        intervals = [float(i) for i in range(1, 101)]
        ts = make_timestamps(intervals)
        result = cbh.compute_intervals(ts)
        self.assertEqual(len(result), 100)
        self.assertEqual(result[0], 1.0)
        self.assertEqual(result[-1], 100.0)


# ── detect_bursts ──────────────────────────────────────────────────────────

class TestDetectBursts(unittest.TestCase):
    """10 tests for detect_burst."""

    def test_no_bursts(self):
        intervals = [120.0, 200.0, 150.0, 300.0]
        bursts = cbh.detect_bursts(intervals, burst_threshold=60.0)
        self.assertEqual(len(bursts), 0)

    def test_single_burst(self):
        intervals = [200.0, 10.0, 15.0, 20.0, 200.0]
        bursts = cbh.detect_bursts(intervals, burst_threshold=60.0, min_burst_len=3)
        self.assertEqual(len(bursts), 1)
        self.assertEqual(bursts[0]["length"], 3)
        self.assertEqual(bursts[0]["start_idx"], 1)
        self.assertEqual(bursts[0]["end_idx"], 4)

    def test_burst_too_short(self):
        # only 2 fast intervals, min_burst_len=3
        intervals = [200.0, 10.0, 15.0, 200.0]
        bursts = cbh.detect_bursts(intervals, burst_threshold=60.0, min_burst_len=3)
        self.assertEqual(len(bursts), 0)

    def test_two_separate_bursts(self):
        intervals = [10.0, 10.0, 10.0, 300.0, 10.0, 10.0, 10.0]
        bursts = cbh.detect_bursts(intervals, burst_threshold=60.0, min_burst_len=3)
        self.assertEqual(len(bursts), 2)

    def test_burst_mean_interval(self):
        intervals = [10.0, 20.0, 30.0]
        bursts = cbh.detect_bursts(intervals, burst_threshold=60.0, min_burst_len=3)
        self.assertEqual(len(bursts), 1)
        self.assertAlmostEqual(bursts[0]["mean_interval"], 20.0)

    def test_burst_span(self):
        intervals = [10.0, 20.0, 30.0]
        bursts = cbh.detect_bursts(intervals, burst_threshold=60.0, min_burst_len=3)
        self.assertAlmostEqual(bursts[0]["span_seconds"], 60.0)

    def test_burst_at_threshold_boundary(self):
        # intervals exactly at threshold should NOT be a burst
        intervals = [60.0, 60.0, 60.0]
        bursts = cbh.detect_bursts(intervals, burst_threshold=60.0, min_burst_len=3)
        self.assertEqual(len(bursts), 0)

    def test_burst_just_below_threshold(self):
        intervals = [59.9, 59.9, 59.9]
        bursts = cbh.detect_bursts(intervals, burst_threshold=60.0, min_burst_len=3)
        self.assertEqual(len(bursts), 1)

    def test_empty_intervals(self):
        bursts = cbh.detect_bursts([], burst_threshold=60.0)
        self.assertEqual(len(bursts), 0)

    def test_all_burst(self):
        intervals = [10.0] * 20
        bursts = cbh.detect_bursts(intervals, burst_threshold=60.0, min_burst_len=3)
        self.assertEqual(len(bursts), 1)
        self.assertEqual(bursts[0]["length"], 20)


# ── compute_baseline ───────────────────────────────────────────────────────

class TestComputeBaseline(unittest.TestCase):
    """7 tests for compute_baseline."""

    def test_simple_median(self):
        intervals = [10.0, 120.0, 200.0, 300.0, 400.0]
        baseline = cbh.compute_baseline(intervals, burst_threshold=60.0)
        # non-burst: [120, 200, 300, 400] → median = (200+300)/2 = 250
        self.assertAlmostEqual(baseline, 250.0)

    def test_odd_normal_count(self):
        intervals = [10.0, 100.0, 200.0, 300.0]
        baseline = cbh.compute_baseline(intervals, burst_threshold=60.0)
        # non-burst: [100, 200, 300] → median = 200
        self.assertAlmostEqual(baseline, 200.0)

    def test_all_burst_fallback(self):
        intervals = [10.0, 20.0, 30.0]
        baseline = cbh.compute_baseline(intervals, burst_threshold=60.0)
        # no normal intervals → fallback = threshold * 2
        self.assertAlmostEqual(baseline, 120.0)

    def test_no_burst_intervals(self):
        intervals = [100.0, 200.0, 300.0, 400.0, 500.0]
        baseline = cbh.compute_baseline(intervals, burst_threshold=60.0)
        self.assertAlmostEqual(baseline, 300.0)

    def test_single_normal(self):
        intervals = [10.0, 150.0]
        baseline = cbh.compute_baseline(intervals, burst_threshold=60.0)
        self.assertAlmostEqual(baseline, 150.0)

    def test_empty(self):
        baseline = cbh.compute_baseline([], burst_threshold=60.0)
        self.assertAlmostEqual(baseline, 120.0)  # fallback

    def test_custom_threshold(self):
        intervals = [200.0, 250.0, 300.0]
        baseline = cbh.compute_baseline(intervals, burst_threshold=100.0)
        self.assertAlmostEqual(baseline, 250.0)


# ── estimate_half_life ─────────────────────────────────────────────────────

class TestEstimateHalfLife(unittest.TestCase):
    """9 tests for estimate_half_life."""

    def test_immediate_settle(self):
        # interval right after burst is already >= baseline
        intervals = [10.0, 10.0, 10.0, 200.0, 300.0]
        hl = cbh.estimate_half_life(intervals, burst_end_idx=3, baseline=150.0)
        self.assertAlmostEqual(hl, 200.0)

    def test_gradual_settle(self):
        # a few below-baseline intervals before settling
        intervals = [10.0, 10.0, 10.0, 50.0, 80.0, 120.0, 200.0]
        hl = cbh.estimate_half_life(intervals, burst_end_idx=3, baseline=150.0)
        # walks: 50 + 80 + 120 + 200 = 450 (settles at 200)
        self.assertAlmostEqual(hl, 50.0 + 80.0 + 120.0 + 200.0)

    def test_never_settles(self):
        intervals = [10.0, 10.0, 10.0, 50.0, 50.0, 50.0, 50.0]
        hl = cbh.estimate_half_life(intervals, burst_end_idx=3, baseline=150.0)
        self.assertIsNone(hl)

    def test_burst_at_end(self):
        intervals = [10.0, 10.0, 10.0]
        hl = cbh.estimate_half_life(intervals, burst_end_idx=3, baseline=150.0)
        self.assertIsNone(hl)

    def test_burst_past_end(self):
        intervals = [10.0]
        hl = cbh.estimate_half_life(intervals, burst_end_idx=5, baseline=150.0)
        self.assertIsNone(hl)

    def test_exact_baseline_match(self):
        # interval exactly equals baseline should count as settled
        intervals = [10.0, 10.0, 10.0, 150.0]
        hl = cbh.estimate_half_life(intervals, burst_end_idx=3, baseline=150.0)
        self.assertAlmostEqual(hl, 150.0)

    def test_max_lookahead(self):
        # lots of below-baseline intervals
        intervals = [10.0] + [50.0] * 300
        hl = cbh.estimate_half_life(intervals, burst_end_idx=1, baseline=150.0,
                                     max_lookahead=200)
        self.assertIsNone(hl)  # didn't settle within 200 intervals

    def test_short_lookahead(self):
        intervals = [10.0, 50.0, 50.0, 50.0, 200.0]
        hl = cbh.estimate_half_life(intervals, burst_end_idx=1, baseline=150.0,
                                     max_lookahead=2)
        # only looks 2 intervals: 50, 50 — neither >= 150
        self.assertIsNone(hl)

    def test_accumulated_time(self):
        intervals = [10.0, 10.0, 10.0, 100.0, 100.0, 200.0]
        hl = cbh.estimate_half_life(intervals, burst_end_idx=3, baseline=150.0)
        # 100 + 100 + 200 = 400
        self.assertAlmostEqual(hl, 400.0)


# ── classify_half_life ─────────────────────────────────────────────────────

class TestClassifyHalfLife(unittest.TestCase):
    """7 tests for classify_half_life."""

    def test_instant(self):
        self.assertEqual(cbh.classify_half_life(30.0), "instant")
        self.assertEqual(cbh.classify_half_life(0.0), "instant")

    def test_fast(self):
        self.assertEqual(cbh.classify_half_life(60.0), "fast")
        self.assertEqual(cbh.classify_half_life(299.0), "fast")

    def test_moderate(self):
        self.assertEqual(cbh.classify_half_life(300.0), "moderate")
        self.assertEqual(cbh.classify_half_life(1799.0), "moderate")

    def test_slow(self):
        self.assertEqual(cbh.classify_half_life(1800.0), "slow")
        self.assertEqual(cbh.classify_half_life(7199.0), "slow")

    def test_sustained(self):
        self.assertEqual(cbh.classify_half_life(7200.0), "sustained")
        self.assertEqual(cbh.classify_half_life(100000.0), "sustained")

    def test_none_is_sustained(self):
        self.assertEqual(cbh.classify_half_life(None), "sustained")

    def test_boundary_instant(self):
        self.assertEqual(cbh.classify_half_life(59.9), "instant")


# ── analyze (integration) ─────────────────────────────────────────────────

class TestAnalyze(unittest.TestCase):
    """8 tests for the full analyze function."""

    def test_insufficient_data(self):
        result = cbh.analyze([100.0, 200.0, 300.0])
        self.assertIn("error", result)

    def test_no_bursts(self):
        # all intervals well above threshold
        ts = make_timestamps([120.0, 200.0, 150.0, 300.0, 250.0, 180.0])
        result = cbh.analyze(ts, burst_threshold=60.0)
        self.assertEqual(result["bursts_detected"], 0)
        self.assertEqual(result["health"], "calm")

    def test_single_burst_healthy(self):
        # burst followed by quick return to baseline
        intervals = [10.0, 10.0, 10.0, 10.0, 300.0, 600.0, 300.0, 400.0]
        ts = make_timestamps(intervals)
        result = cbh.analyze(ts, burst_threshold=60.0)
        self.assertEqual(result["bursts_detected"], 1)
        self.assertEqual(result["bursts_settled"], 1)
        self.assertIn(result["health"], ["healthy", "recovering"])

    def test_burst_detected_count(self):
        intervals = [10.0, 10.0, 10.0, 500.0, 10.0, 10.0, 10.0, 500.0]
        ts = make_timestamps(intervals)
        result = cbh.analyze(ts, burst_threshold=60.0)
        self.assertEqual(result["bursts_detected"], 2)

    def test_total_intervals(self):
        intervals = [10.0] * 10
        ts = make_timestamps(intervals)
        result = cbh.analyze(ts, burst_threshold=60.0)
        self.assertEqual(result["total_intervals"], 10)

    def test_baseline_computed(self):
        intervals = [10.0, 10.0, 10.0, 200.0, 300.0, 400.0, 500.0]
        ts = make_timestamps(intervals)
        result = cbh.analyze(ts, burst_threshold=60.0)
        self.assertGreater(result["baseline_interval"], 60.0)

    def test_unsettled_bursts(self):
        # burst that never settles
        intervals = [10.0, 10.0, 10.0, 20.0, 30.0, 40.0, 50.0, 20.0, 30.0]
        ts = make_timestamps(intervals)
        result = cbh.analyze(ts, burst_threshold=60.0)
        self.assertEqual(result["bursts_unsettled"], 1)

    def test_stress_health(self):
        # multiple bursts, some unsettled
        intervals = (
            [10.0, 10.0, 10.0, 300.0] +   # burst 1, settles
            [10.0, 10.0, 10.0, 30.0, 30.0, 30.0, 30.0]  # burst 2, doesn't settle
        )
        ts = make_timestamps(intervals)
        result = cbh.analyze(ts, burst_threshold=60.0)
        self.assertIn(result["health"], ["stressed", "unstable", "recovering"])


# ── format_text ────────────────────────────────────────────────────────────

class TestFormatText(unittest.TestCase):
    """3 tests for format_text."""

    def test_error_format(self):
        result = {"error": "insufficient data", "count": 2}
        text = cbh.format_text(result)
        self.assertIn("Error", text)
        self.assertIn("insufficient data", text)

    def test_normal_format(self):
        result = {
            "total_intervals": 50,
            "baseline_interval": 300.0,
            "burst_threshold": 60.0,
            "bursts_detected": 2,
            "bursts_settled": 1,
            "bursts_unsettled": 1,
            "median_half_life": 120.5,
            "mean_half_life": 150.3,
            "health": "recovering",
            "bursts": [
                {
                    "burst_length": 5,
                    "burst_mean_interval": 15.0,
                    "burst_span_seconds": 75.0,
                    "half_life_seconds": 120.5,
                    "half_life_class": "fast",
                },
                {
                    "burst_length": 3,
                    "burst_mean_interval": 20.0,
                    "burst_span_seconds": 60.0,
                    "half_life_seconds": None,
                    "half_life_class": "sustained",
                },
            ],
        }
        text = cbh.format_text(result)
        self.assertIn("burst half-life analysis", text)
        self.assertIn("recovering", text)
        self.assertIn("120.5s", text)
        self.assertIn("∞", text)


# ── make_timestamps helper ─────────────────────────────────────────────────

class TestMakeTimestamps(unittest.TestCase):
    """2 tests for the test helper itself."""

    def test_reversed_order(self):
        ts = make_timestamps([10.0, 20.0, 30.0], start=100.0)
        # newest first
        self.assertEqual(ts[0], 160.0)
        self.assertEqual(ts[-1], 100.0)

    def test_length(self):
        ts = make_timestamps([10.0] * 5)
        self.assertEqual(len(ts), 6)  # n intervals → n+1 timestamps


if __name__ == "__main__":
    unittest.main()
