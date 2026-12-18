#!/usr/bin/env python3
"""Tests for stall_forecaster.py — 45 tests covering all signals, forecast logic, and edge cases."""

import json
import math
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

# ensure tools/ is on the path
sys.path.insert(0, str(Path(__file__).resolve().parent))

import stall_forecaster as sf


def make_stroke(seq: int, at: str, kind: str = "thought", text: str = "test") -> dict:
    """Helper to build a stroke dict."""
    return {"seq": seq, "at": at, "kind": kind, "text": text}


def make_strokes(n: int, start: str, interval_s: float, jitter_fn=None) -> list[dict]:
    """Generate n strokes with a given base interval.

    jitter_fn(i) returns a float to add to the interval for stroke i.
    """
    dt = datetime.fromisoformat(start)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    strokes = []
    for i in range(n):
        strokes.append(make_stroke(i + 1, dt.isoformat()))
        delta = interval_s
        if jitter_fn:
            delta += jitter_fn(i)
        dt = dt + timedelta(seconds=max(0, delta))
    return strokes


def write_jsonl(strokes: list[dict]) -> str:
    """Write strokes to a temp JSONL file and return the path."""
    fd, path = tempfile.mkstemp(suffix=".jsonl")
    with os.fdopen(fd, "w") as f:
        for s in strokes:
            f.write(json.dumps(s) + "\n")
    return path


class TestParseIso(unittest.TestCase):
    def test_standard_iso(self):
        dt = sf.parse_iso("2026-12-18T03:15:47+00:00")
        self.assertEqual(dt.year, 2026)
        self.assertEqual(dt.month, 12)
        self.assertEqual(dt.hour, 3)

    def test_z_suffix(self):
        dt = sf.parse_iso("2026-12-18T03:15:47Z")
        self.assertEqual(dt.tzinfo, timezone.utc)

    def test_no_timezone(self):
        dt = sf.parse_iso("2026-12-18T03:15:47")
        self.assertIsNotNone(dt)

    def test_with_microseconds(self):
        dt = sf.parse_iso("2026-12-18T03:15:47.123456+00:00")
        self.assertEqual(dt.microsecond, 123456)

    def test_invalid_raises(self):
        with self.assertRaises(ValueError):
            sf.parse_iso("not-a-date")


class TestLoadStrokes(unittest.TestCase):
    def test_load_basic(self):
        strokes = make_strokes(10, "2026-01-01T00:00:00+00:00", 15)
        path = write_jsonl(strokes)
        try:
            loaded = sf.load_strokes(path)
            self.assertEqual(len(loaded), 10)
        finally:
            os.unlink(path)

    def test_tail_truncates(self):
        strokes = make_strokes(50, "2026-01-01T00:00:00+00:00", 15)
        path = write_jsonl(strokes)
        try:
            loaded = sf.load_strokes(path, tail=20)
            self.assertEqual(len(loaded), 20)
            # should be the last 20
            self.assertEqual(loaded[0]["seq"], 31)
        finally:
            os.unlink(path)

    def test_missing_file_returns_empty(self):
        self.assertEqual(sf.load_strokes("/nonexistent/path.jsonl"), [])

    def test_malformed_lines_skipped(self):
        fd, path = tempfile.mkstemp(suffix=".jsonl")
        with os.fdopen(fd, "w") as f:
            f.write('{"seq":1,"at":"2026-01-01T00:00:00+00:00","kind":"thought","text":"ok"}\n')
            f.write("this is not json\n")
            f.write('{"seq":2,"at":"2026-01-01T00:00:15+00:00","kind":"thought","text":"ok"}\n')
        try:
            loaded = sf.load_strokes(path)
            self.assertEqual(len(loaded), 2)
        finally:
            os.unlink(path)


class TestExtractIntervals(unittest.TestCase):
    def test_basic_intervals(self):
        strokes = make_strokes(5, "2026-01-01T00:00:00+00:00", 15)
        intervals = sf.extract_intervals(strokes)
        self.assertEqual(len(intervals), 4)
        for iv in intervals:
            self.assertAlmostEqual(iv, 15.0, places=1)

    def test_single_stroke(self):
        strokes = make_strokes(1, "2026-01-01T00:00:00+00:00", 15)
        self.assertEqual(sf.extract_intervals(strokes), [])

    def test_empty(self):
        self.assertEqual(sf.extract_intervals([]), [])

    def test_variable_intervals(self):
        strokes = make_strokes(4, "2026-01-01T00:00:00+00:00", 10,
                               jitter_fn=lambda i: i * 5)
        intervals = sf.extract_intervals(strokes)
        # intervals should be: 10, 15, 20
        self.assertAlmostEqual(intervals[0], 10.0, places=1)
        self.assertAlmostEqual(intervals[1], 15.0, places=1)
        self.assertAlmostEqual(intervals[2], 20.0, places=1)


class TestJitterSignal(unittest.TestCase):
    def test_perfect_cadence_zero_jitter(self):
        intervals = [15.0] * 20
        self.assertAlmostEqual(sf.compute_jitter_signal(intervals, 15), 0.0)

    def test_high_jitter(self):
        intervals = [5, 25, 3, 40, 2, 50, 1, 60, 10, 30]
        result = sf.compute_jitter_signal(intervals, 15)
        self.assertGreater(result, 0.5)

    def test_too_few_intervals(self):
        self.assertEqual(sf.compute_jitter_signal([15.0], 15), 0.0)
        self.assertEqual(sf.compute_jitter_signal([], 15), 0.0)

    def test_clipped_at_one(self):
        # extremely erratic intervals
        intervals = [1, 1000, 1, 1000, 1, 1000, 1, 1000, 1, 1000]
        result = sf.compute_jitter_signal(intervals, 15)
        self.assertLessEqual(result, 1.0)


class TestGapTrendSignal(unittest.TestCase):
    def test_stable_intervals(self):
        intervals = [15.0] * 20
        result = sf.compute_gap_trend_signal(intervals, 15)
        self.assertAlmostEqual(result, 0.0, places=2)

    def test_growing_intervals(self):
        # first half: 15s, second half: 30s
        intervals = [15.0] * 10 + [30.0] * 10
        result = sf.compute_gap_trend_signal(intervals, 15)
        self.assertGreater(result, 0.5)

    def test_shrinking_intervals(self):
        # first half: 30s, second half: 15s
        intervals = [30.0] * 10 + [15.0] * 10
        result = sf.compute_gap_trend_signal(intervals, 15)
        self.assertEqual(result, 0.0)

    def test_too_few(self):
        self.assertEqual(sf.compute_gap_trend_signal([15, 15], 15), 0.0)


class TestSilenceSignal(unittest.TestCase):
    def test_no_silence(self):
        intervals = [15.0] * 20
        result = sf.compute_silence_signal(intervals, 15)
        self.assertAlmostEqual(result, 0.0)

    def test_extreme_silence(self):
        intervals = [15.0] * 19 + [1500.0]  # 100x cadence
        result = sf.compute_silence_signal(intervals, 15)
        self.assertAlmostEqual(result, 1.0)

    def test_moderate_gap(self):
        intervals = [15.0] * 19 + [150.0]  # 10x cadence
        result = sf.compute_silence_signal(intervals, 15)
        self.assertAlmostEqual(result, 1.0)  # 10x → 1.0

    def test_small_gap(self):
        intervals = [15.0] * 19 + [30.0]  # 2x cadence
        result = sf.compute_silence_signal(intervals, 15)
        self.assertGreater(result, 0.0)
        self.assertLess(result, 0.5)

    def test_empty_intervals(self):
        self.assertEqual(sf.compute_silence_signal([], 15), 0.0)


class TestThroughputSignal(unittest.TestCase):
    def test_on_time(self):
        intervals = [15.0] * 40
        result = sf.compute_throughput_signal(intervals, 15)
        self.assertAlmostEqual(result, 0.0)

    def test_slow_recent(self):
        # first 30: 15s, last 10: 75s (5x slower)
        intervals = [15.0] * 30 + [75.0] * 10
        result = sf.compute_throughput_signal(intervals, 15)
        self.assertAlmostEqual(result, 1.0)

    def test_moderate_slowdown(self):
        # first 30: 15s, last 10: 45s (3x slower)
        intervals = [15.0] * 30 + [45.0] * 10
        result = sf.compute_throughput_signal(intervals, 15)
        self.assertGreater(result, 0.3)
        self.assertLess(result, 0.7)

    def test_too_few(self):
        self.assertEqual(sf.compute_throughput_signal([15, 15], 15), 0.0)


class TestForecast(unittest.TestCase):
    def test_healthy_writer(self):
        strokes = make_strokes(50, "2026-01-01T00:00:00+00:00", 15)
        result = sf.forecast(strokes, cadence=15)
        self.assertEqual(result["risk_level"], "green")
        self.assertLessEqual(result["risk_score"], 30)

    def test_insufficient_data(self):
        strokes = make_strokes(3, "2026-01-01T00:00:00+00:00", 15)
        result = sf.forecast(strokes)
        self.assertIn("error", result)
        self.assertEqual(result["error"], "insufficient_data")

    def test_empty_strokes(self):
        result = sf.forecast([])
        self.assertIn("error", result)

    def test_stalling_writer(self):
        # intervals growing dramatically
        strokes = make_strokes(
            30, "2026-01-01T00:00:00+00:00", 15,
            jitter_fn=lambda i: i * 10
        )
        result = sf.forecast(strokes, cadence=15)
        self.assertIn(result["risk_level"], ("orange", "red"))
        self.assertGreater(result["risk_score"], 50)

    def test_result_structure(self):
        strokes = make_strokes(20, "2026-01-01T00:00:00+00:00", 15)
        result = sf.forecast(strokes, cadence=15)
        self.assertIn("risk_score", result)
        self.assertIn("risk_level", result)
        self.assertIn("signals", result)
        self.assertIn("weights", result)
        self.assertIn("stats", result)
        self.assertIn("jitter", result["signals"])
        self.assertIn("gap_trend", result["signals"])
        self.assertIn("silence", result["signals"])
        self.assertIn("throughput", result["signals"])

    def test_weights_sum_to_one(self):
        strokes = make_strokes(20, "2026-01-01T00:00:00+00:00", 15)
        result = sf.forecast(strokes, cadence=15)
        total = sum(result["weights"].values())
        self.assertAlmostEqual(total, 1.0)

    def test_risk_score_range(self):
        strokes = make_strokes(50, "2026-01-01T00:00:00+00:00", 15,
                               jitter_fn=lambda i: i * 2)
        result = sf.forecast(strokes, cadence=15)
        self.assertGreaterEqual(result["risk_score"], 0)
        self.assertLessEqual(result["risk_score"], 100)


class TestForecastFromRealFile(unittest.TestCase):
    def test_from_jsonl(self):
        strokes = make_strokes(30, "2026-01-01T00:00:00+00:00", 15)
        path = write_jsonl(strokes)
        try:
            loaded = sf.load_strokes(path)
            result = sf.forecast(loaded, cadence=15)
            self.assertEqual(result["risk_level"], "green")
        finally:
            os.unlink(path)


class TestFormatReport(unittest.TestCase):
    def test_healthy_report(self):
        strokes = make_strokes(20, "2026-01-01T00:00:00+00:00", 15)
        result = sf.forecast(strokes, cadence=15)
        report = sf.format_report(result)
        self.assertIn("Stall Forecast", report)
        self.assertIn("GREEN", report)

    def test_error_report(self):
        result = {"error": "insufficient_data", "stroke_count": 2, "min_required": 5}
        report = sf.format_report(result)
        self.assertIn("insufficient_data", report)


class TestRiskLevels(unittest.TestCase):
    def test_green_boundary(self):
        self.assertEqual(sf.RISK_LEVELS[0], (30, "green", "writer is healthy, cadence is stable"))

    def test_yellow_boundary(self):
        self.assertEqual(sf.RISK_LEVELS[1][1], "yellow")

    def test_orange_boundary(self):
        self.assertEqual(sf.RISK_LEVELS[2][1], "orange")

    def test_red_boundary(self):
        self.assertEqual(sf.RISK_LEVELS[3][1], "red")
        self.assertEqual(sf.RISK_LEVELS[3][0], 100)


if __name__ == "__main__":
    unittest.main()
