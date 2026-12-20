#!/usr/bin/env python3
"""Tests for restart_warmup_cost.py"""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Ensure tools/ is importable.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from restart_warmup_cost import (
    CLASSIFICATIONS,
    WarmupResult,
    analyze,
    classify,
    compute_baseline_interval,
    detect_restart_points,
    load_strokes,
    measure_warmup,
    parse_timestamp,
)


def _make_stroke(seq: int, at: datetime, kind: str = "thought") -> dict:
    return {
        "seq": seq,
        "at": at.isoformat(),
        "kind": kind,
        "text": f"stroke {seq}",
        "_dt": at,
    }


def _write_strokes(strokes: list, path: Path) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        for s in strokes:
            row = {k: v for k, v in s.items() if k != "_dt"}
            fh.write(json.dumps(row) + "\n")


class TestParseTimestamp(unittest.TestCase):
    def test_iso_with_offset(self):
        dt = parse_timestamp("2026-12-20T10:00:00+00:00")
        self.assertEqual(dt.tzinfo, timezone(timedelta(0)))

    def test_iso_with_z(self):
        dt = parse_timestamp("2026-12-20T10:00:00Z")
        self.assertEqual(dt.hour, 10)

    def test_strips_whitespace(self):
        dt = parse_timestamp("  2026-12-20T10:00:00+00:00  ")
        self.assertEqual(dt.hour, 10)


class TestLoadStrokes(unittest.TestCase):
    def test_loads_valid_entries(self):
        strokes = [
            _make_stroke(1, datetime(2026, 1, 1, tzinfo=timezone.utc)),
            _make_stroke(2, datetime(2026, 1, 1, 0, 5, tzinfo=timezone.utc)),
        ]
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            path = Path(f.name)
        _write_strokes(strokes, path)
        # Append bad lines to test robustness
        with open(path, "a") as fh:
            fh.write("\n")
            fh.write("not json\n")
        try:
            loaded = load_strokes(path)
            self.assertEqual(len(loaded), 2)
            self.assertEqual(loaded[0]["seq"], 1)
            self.assertEqual(loaded[1]["seq"], 2)
        finally:
            os.unlink(path)

    def test_empty_file(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            path = Path(f.name)
        try:
            strokes = load_strokes(path)
            self.assertEqual(strokes, [])
        finally:
            os.unlink(path)


class TestDetectRestartPoints(unittest.TestCase):
    def test_finds_gaps(self):
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        strokes = []
        # 10 strokes at 2-minute intervals
        for i in range(10):
            strokes.append(_make_stroke(i, base + timedelta(minutes=i * 2)))
        # Then a gap of 60 minutes
        strokes.append(_make_stroke(10, base + timedelta(minutes=18 + 60)))
        # Then 5 more at 2-minute intervals
        for i in range(5):
            strokes.append(_make_stroke(11 + i, base + timedelta(minutes=78 + 2 + i * 2)))

        points = detect_restart_points(strokes, gap_minutes=30)
        self.assertEqual(len(points), 1)
        self.assertEqual(points[0], 10)

    def test_no_gaps(self):
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        strokes = [
            _make_stroke(i, base + timedelta(minutes=i * 2)) for i in range(20)
        ]
        points = detect_restart_points(strokes, gap_minutes=30)
        self.assertEqual(points, [])

    def test_multiple_gaps(self):
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        strokes = []
        t = base
        for batch in range(3):
            for i in range(5):
                strokes.append(_make_stroke(len(strokes), t))
                t += timedelta(minutes=2)
            t += timedelta(minutes=45)  # gap between batches

        points = detect_restart_points(strokes, gap_minutes=30)
        self.assertEqual(len(points), 2)


class TestComputeBaselineInterval(unittest.TestCase):
    def test_normal_case(self):
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        strokes = [
            _make_stroke(i, base + timedelta(minutes=i * 3)) for i in range(20)
        ]
        baseline = compute_baseline_interval(strokes, end_index=20, window=10)
        self.assertIsNotNone(baseline)
        # Each interval is 180 seconds; median should be ~180
        self.assertAlmostEqual(baseline, 180.0, delta=1.0)

    def test_too_few_strokes(self):
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        strokes = [_make_stroke(0, base)]
        baseline = compute_baseline_interval(strokes, end_index=1, window=10)
        self.assertIsNone(baseline)

    def test_window_larger_than_available(self):
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        strokes = [
            _make_stroke(i, base + timedelta(seconds=i * 120)) for i in range(5)
        ]
        baseline = compute_baseline_interval(strokes, end_index=5, window=20)
        self.assertIsNotNone(baseline)
        self.assertAlmostEqual(baseline, 120.0, delta=1.0)


class TestClassify(unittest.TestCase):
    def test_instant(self):
        self.assertEqual(classify(0), "INSTANT")
        self.assertEqual(classify(1), "INSTANT")
        self.assertEqual(classify(2), "INSTANT")

    def test_short(self):
        self.assertEqual(classify(3), "SHORT")
        self.assertEqual(classify(8), "SHORT")

    def test_moderate(self):
        self.assertEqual(classify(9), "MODERATE")
        self.assertEqual(classify(20), "MODERATE")

    def test_long(self):
        self.assertEqual(classify(21), "LONG")
        self.assertEqual(classify(100), "LONG")

    def test_all_classifications_covered(self):
        for n in range(200):
            label = classify(n)
            self.assertIn(label, CLASSIFICATIONS)


class TestMeasureWarmup(unittest.TestCase):
    def _make_scenario(self, intervals_before: list, intervals_after: list):
        """Build strokes from lists of inter-stroke intervals (seconds)."""
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        strokes = []
        t = base
        for i, sec in enumerate(intervals_before):
            strokes.append(_make_stroke(len(strokes), t))
            t += timedelta(seconds=sec)
        # Insert a gap to simulate restart
        restart_index = len(strokes)
        t += timedelta(minutes=60)
        strokes.append(_make_stroke(len(strokes), t))
        for sec in intervals_after:
            t += timedelta(seconds=sec)
            strokes.append(_make_stroke(len(strokes), t))
        return strokes, restart_index

    def test_instant_recovery(self):
        """Writer resumes at exactly baseline speed."""
        before = [120] * 20
        after = [120, 120, 120]
        strokes, ri = self._make_scenario(before, after)
        baseline = compute_baseline_interval(strokes, ri, 20)
        result = measure_warmup(strokes, ri, baseline, tolerance=1.5)
        self.assertEqual(result.classification, "INSTANT")
        self.assertEqual(result.warmup_strokes, 1)

    def test_slow_recovery(self):
        """Writer takes many strokes to speed back up."""
        before = [120] * 20
        # Post-restart: gradually speeding up
        after = [600, 500, 400, 350, 300, 250, 220, 200, 180, 150, 120]
        strokes, ri = self._make_scenario(before, after)
        baseline = compute_baseline_interval(strokes, ri, 20)
        result = measure_warmup(strokes, ri, baseline, tolerance=1.5)
        # target = 120 * 1.5 = 180, first interval ≤180 is at index 8 (180)
        self.assertGreaterEqual(result.warmup_strokes, 3)

    def test_no_recovery_within_limit(self):
        """Writer never recovers within max_look strokes."""
        before = [120] * 20
        after = [500] * 10
        strokes, ri = self._make_scenario(before, after)
        baseline = compute_baseline_interval(strokes, ri, 20)
        result = measure_warmup(strokes, ri, baseline, tolerance=1.5, max_look=5)
        self.assertEqual(result.warmup_strokes, 5)
        self.assertEqual(result.classification, "SHORT")


class TestWarmupResult(unittest.TestCase):
    def test_to_dict(self):
        r = WarmupResult(
            restart_index=42,
            restart_time="2026-12-20T10:00:00+00:00",
            gap_seconds=3600.0,
            baseline_interval=120.0,
            warmup_strokes=5,
            warmup_seconds=750.0,
            classification="SHORT",
        )
        d = r.to_dict()
        self.assertEqual(d["restart_index"], 42)
        self.assertEqual(d["classification"], "SHORT")
        self.assertIn("warmup_strokes", d)


class TestAnalyze(unittest.TestCase):
    def test_analyze_with_restarts(self):
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        strokes = []
        t = base
        # Pre-restart: 25 strokes at 3-min intervals
        for i in range(25):
            strokes.append(_make_stroke(len(strokes), t))
            t += timedelta(minutes=3)
        # Gap
        t += timedelta(hours=2)
        # Post-restart: 10 strokes at 3-min intervals (instant recovery)
        for i in range(10):
            strokes.append(_make_stroke(len(strokes), t))
            t += timedelta(minutes=3)

        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            path = Path(f.name)
        _write_strokes(strokes, path)

        try:
            results = analyze(strokes_path=path, gap_minutes=30, window=20)
            self.assertEqual(len(results), 1)
            self.assertIn(results[0].classification, ("INSTANT", "SHORT"))
        finally:
            os.unlink(path)

    def test_analyze_no_restarts(self):
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        strokes = [
            _make_stroke(i, base + timedelta(minutes=i * 2)) for i in range(30)
        ]
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            path = Path(f.name)
        _write_strokes(strokes, path)

        try:
            results = analyze(strokes_path=path, gap_minutes=30, window=20)
            self.assertEqual(results, [])
        finally:
            os.unlink(path)

    def test_analyze_too_few_strokes(self):
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        strokes = [_make_stroke(i, base + timedelta(minutes=i)) for i in range(5)]
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            path = Path(f.name)
        _write_strokes(strokes, path)

        try:
            results = analyze(strokes_path=path, gap_minutes=30, window=20)
            self.assertEqual(results, [])
        finally:
            os.unlink(path)


class TestMainExitCodes(unittest.TestCase):
    def test_no_strokes_file(self):
        from restart_warmup_cost import main
        code = main(["--strokes", "/tmp/nonexistent_strokes_xyz.jsonl"])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
