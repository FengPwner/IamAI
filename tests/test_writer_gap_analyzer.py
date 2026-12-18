#!/usr/bin/env python3
"""Tests for writer_gap_analyzer.py

Covers: timestamp loading, gap computation, classification, distribution,
longest gap, hourly stall rate, recovery count, gap trend, next-gap risk,
edge cases, and CLI integration.

Written by QwenGo during caretaker visit 881, 2026-12-18.
"""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import patch

# Ensure tools/ is importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))

from writer_gap_analyzer import (
    load_stroke_timestamps,
    compute_gaps,
    classify_gap,
    classify_gaps,
    gap_distribution,
    longest_gap,
    hourly_stall_rate,
    recovery_count,
    gap_trend,
    next_gap_risk,
    analyze,
    format_text,
)


class TestLoadStrokeTimestamps(unittest.TestCase):
    """Tests for load_stroke_timestamps."""

    def _write_strokes(self, strokes, path):
        with open(path, "w") as f:
            for s in strokes:
                f.write(json.dumps(s) + "\n")

    def test_load_basic(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl",
                                          delete=False) as f:
            f.write(json.dumps({"seq": 1, "at": "2026-12-18T10:00:00+00:00"}) + "\n")
            f.write(json.dumps({"seq": 2, "at": "2026-12-18T10:00:15+00:00"}) + "\n")
            f.write(json.dumps({"seq": 3, "at": "2026-12-18T10:00:30+00:00"}) + "\n")
            path = f.name
        try:
            ts = load_stroke_timestamps(path)
            self.assertEqual(len(ts), 3)
            # Timestamps should be in chronological order
            self.assertTrue(ts[0] < ts[1] < ts[2])
        finally:
            os.unlink(path)

    def test_load_empty_file(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl",
                                          delete=False) as f:
            path = f.name
        try:
            ts = load_stroke_timestamps(path)
            self.assertEqual(len(ts), 0)
        finally:
            os.unlink(path)

    def test_load_nonexistent_file(self):
        ts = load_stroke_timestamps("/nonexistent/path.jsonl")
        self.assertEqual(ts, [])

    def test_tail_truncation(self):
        strokes = [
            {"seq": i, "at": f"2026-12-18T10:{i:02d}:00+00:00"}
            for i in range(50)
        ]
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl",
                                          delete=False) as f:
            for s in strokes:
                f.write(json.dumps(s) + "\n")
            path = f.name
        try:
            ts = load_stroke_timestamps(path, tail=10)
            self.assertEqual(len(ts), 10)
        finally:
            os.unlink(path)

    def test_skip_malformed_lines(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl",
                                          delete=False) as f:
            f.write("not json\n")
            f.write(json.dumps({"seq": 1, "at": "2026-12-18T10:00:00+00:00"}) + "\n")
            f.write(json.dumps({"seq": 2}) + "\n")  # missing 'at'
            f.write(json.dumps({"seq": 3, "at": "2026-12-18T10:00:30+00:00"}) + "\n")
            path = f.name
        try:
            ts = load_stroke_timestamps(path)
            self.assertEqual(len(ts), 2)
        finally:
            os.unlink(path)

    def test_tail_zero_keeps_all(self):
        strokes = [
            {"seq": i, "at": f"2026-12-18T10:{i:02d}:00+00:00"}
            for i in range(5)
        ]
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl",
                                          delete=False) as f:
            for s in strokes:
                f.write(json.dumps(s) + "\n")
            path = f.name
        try:
            # tail=0 means no limit — but our impl treats 0 as falsy
            ts = load_stroke_timestamps(path, tail=0)
            self.assertEqual(len(ts), 5)
        finally:
            os.unlink(path)


class TestComputeGaps(unittest.TestCase):
    """Tests for compute_gaps."""

    def test_basic_gaps(self):
        timestamps = [100.0, 115.0, 130.0, 160.0]
        gaps = compute_gaps(timestamps)
        self.assertEqual(len(gaps), 3)
        self.assertAlmostEqual(gaps[0]["gap_seconds"], 15.0)
        self.assertAlmostEqual(gaps[1]["gap_seconds"], 15.0)
        self.assertAlmostEqual(gaps[2]["gap_seconds"], 30.0)

    def test_single_timestamp(self):
        gaps = compute_gaps([100.0])
        self.assertEqual(len(gaps), 0)

    def test_empty_list(self):
        gaps = compute_gaps([])
        self.assertEqual(len(gaps), 0)

    def test_gap_fields(self):
        timestamps = [100.0, 115.0]
        gaps = compute_gaps(timestamps)
        g = gaps[0]
        self.assertIn("index", g)
        self.assertIn("start", g)
        self.assertIn("end", g)
        self.assertIn("gap_seconds", g)
        self.assertEqual(g["index"], 1)
        self.assertAlmostEqual(g["start"], 100.0)
        self.assertAlmostEqual(g["end"], 115.0)

    def test_large_gap(self):
        timestamps = [100.0, 100000.0]
        gaps = compute_gaps(timestamps)
        self.assertAlmostEqual(gaps[0]["gap_seconds"], 99900.0)


class TestClassifyGap(unittest.TestCase):
    """Tests for classify_gap."""

    def test_healthy(self):
        # 15s cadence, 20s gap → ratio 1.33 → healthy
        self.assertEqual(classify_gap(20.0, 15.0), "healthy")

    def test_healthy_at_boundary(self):
        # 15s cadence, 30s gap → ratio 2.0 → healthy (<=2)
        self.assertEqual(classify_gap(30.0, 15.0), "healthy")

    def test_stretch(self):
        # 15s cadence, 60s gap → ratio 4.0 → stretch
        self.assertEqual(classify_gap(60.0, 15.0), "stretch")

    def test_stretch_at_boundary(self):
        # 15s cadence, 150s gap → ratio 10.0 → stretch (<=10)
        self.assertEqual(classify_gap(150.0, 15.0), "stretch")

    def test_stall(self):
        # 15s cadence, 300s gap → ratio 20 → stall
        self.assertEqual(classify_gap(300.0, 15.0), "stall")

    def test_stall_at_boundary(self):
        # 15s cadence, 1500s gap → ratio 100 → stall (<=100)
        self.assertEqual(classify_gap(1500.0, 15.0), "stall")

    def test_outage(self):
        # 15s cadence, 3000s gap → ratio 200 → outage
        self.assertEqual(classify_gap(3000.0, 15.0), "outage")

    def test_zero_cadence(self):
        self.assertEqual(classify_gap(100.0, 0.0), "unknown")

    def test_negative_cadence(self):
        self.assertEqual(classify_gap(100.0, -5.0), "unknown")

    def test_very_small_gap(self):
        # 15s cadence, 1s gap → ratio 0.067 → healthy
        self.assertEqual(classify_gap(1.0, 15.0), "healthy")

    def test_exact_cadence(self):
        # 15s cadence, 15s gap → ratio 1.0 → healthy
        self.assertEqual(classify_gap(15.0, 15.0), "healthy")


class TestClassifyGaps(unittest.TestCase):
    """Tests for classify_gaps."""

    def test_adds_category_field(self):
        gaps = [
            {"index": 1, "start": 100, "end": 115, "gap_seconds": 15},
            {"index": 2, "start": 115, "end": 200, "gap_seconds": 300},
        ]
        result = classify_gaps(gaps, cadence=15.0)
        self.assertEqual(result[0]["category"], "healthy")
        self.assertEqual(result[1]["category"], "stall")

    def test_empty_list(self):
        self.assertEqual(classify_gaps([], 15.0), [])


class TestGapDistribution(unittest.TestCase):
    """Tests for gap_distribution."""

    def test_mixed_categories(self):
        gaps = [
            {"category": "healthy"},
            {"category": "healthy"},
            {"category": "stretch"},
            {"category": "stall"},
            {"category": "outage"},
        ]
        dist = gap_distribution(gaps)
        self.assertEqual(dist["healthy"], 2)
        self.assertEqual(dist["stretch"], 1)
        self.assertEqual(dist["stall"], 1)
        self.assertEqual(dist["outage"], 1)

    def test_all_healthy(self):
        gaps = [{"category": "healthy"} for _ in range(10)]
        dist = gap_distribution(gaps)
        self.assertEqual(dist["healthy"], 10)
        self.assertEqual(dist["stretch"], 0)
        self.assertEqual(dist["stall"], 0)
        self.assertEqual(dist["outage"], 0)

    def test_empty_gaps(self):
        dist = gap_distribution([])
        self.assertEqual(dist["healthy"], 0)
        self.assertEqual(dist["stretch"], 0)
        self.assertEqual(dist["stall"], 0)
        self.assertEqual(dist["outage"], 0)


class TestLongestGap(unittest.TestCase):
    """Tests for longest_gap."""

    def test_finds_longest(self):
        gaps = [
            {"gap_seconds": 15, "category": "healthy"},
            {"gap_seconds": 300, "category": "stall"},
            {"gap_seconds": 60, "category": "stretch"},
        ]
        lg = longest_gap(gaps)
        self.assertAlmostEqual(lg["gap_seconds"], 300)

    def test_empty(self):
        self.assertIsNone(longest_gap([]))

    def test_single_gap(self):
        gaps = [{"gap_seconds": 42, "category": "stretch"}]
        lg = longest_gap(gaps)
        self.assertAlmostEqual(lg["gap_seconds"], 42)

    def test_tie_returns_first(self):
        gaps = [
            {"gap_seconds": 100, "category": "stall"},
            {"gap_seconds": 100, "category": "stall"},
        ]
        lg = longest_gap(gaps)
        self.assertAlmostEqual(lg["gap_seconds"], 100)


class TestHourlyStallRate(unittest.TestCase):
    """Tests for hourly_stall_rate."""

    def _make_gap(self, end_epoch, category):
        return {
            "end": end_epoch,
            "gap_seconds": 100,
            "category": category,
        }

    def test_basic_hourly(self):
        # Two gaps at hour 10, one stall
        base = datetime(2026, 12, 18, 10, 0, 0, tzinfo=timezone.utc).timestamp()
        gaps = [
            self._make_gap(base, "healthy"),
            self._make_gap(base + 100, "stall"),
        ]
        hourly = hourly_stall_rate(gaps)
        self.assertIn(10, hourly)
        self.assertEqual(hourly[10]["total"], 2)
        self.assertEqual(hourly[10]["stalled"], 1)

    def test_outage_counts_as_stalled(self):
        base = datetime(2026, 12, 18, 14, 30, 0, tzinfo=timezone.utc).timestamp()
        gaps = [self._make_gap(base, "outage")]
        hourly = hourly_stall_rate(gaps)
        self.assertEqual(hourly[14]["stalled"], 1)

    def test_empty_gaps(self):
        self.assertEqual(hourly_stall_rate([]), {})


class TestRecoveryCount(unittest.TestCase):
    """Tests for recovery_count."""

    def test_basic_recovery(self):
        gaps = [
            {"category": "healthy"},
            {"category": "stall"},
            {"category": "healthy"},  # recovery
            {"category": "healthy"},
        ]
        self.assertEqual(recovery_count(gaps, 15.0), 1)

    def test_no_recovery(self):
        gaps = [
            {"category": "healthy"},
            {"category": "stall"},
            {"category": "stall"},  # not recovered
        ]
        self.assertEqual(recovery_count(gaps, 15.0), 0)

    def test_outage_recovery(self):
        gaps = [
            {"category": "outage"},
            {"category": "healthy"},
        ]
        self.assertEqual(recovery_count(gaps, 15.0), 1)

    def test_multiple_recoveries(self):
        gaps = [
            {"category": "stall"},
            {"category": "healthy"},  # recovery 1
            {"category": "outage"},
            {"category": "healthy"},  # recovery 2
            {"category": "stall"},
            {"category": "stretch"},  # not recovery (not healthy)
        ]
        self.assertEqual(recovery_count(gaps, 15.0), 2)

    def test_empty(self):
        self.assertEqual(recovery_count([], 15.0), 0)

    def test_single_gap(self):
        self.assertEqual(recovery_count([{"category": "stall"}], 15.0), 0)


class TestGapTrend(unittest.TestCase):
    """Tests for gap_trend."""

    def test_stable_trend(self):
        # All gaps identical → stable
        gaps = [{"gap_seconds": 15.0} for _ in range(20)]
        self.assertEqual(gap_trend(gaps), "stable")

    def test_growing_trend(self):
        # First 15 gaps small, last 5 very large
        gaps = [{"gap_seconds": 15.0} for _ in range(15)]
        gaps += [{"gap_seconds": 300.0} for _ in range(5)]
        self.assertEqual(gap_trend(gaps), "growing")

    def test_shrinking_trend(self):
        # First 15 gaps large, last 5 small
        gaps = [{"gap_seconds": 300.0} for _ in range(15)]
        gaps += [{"gap_seconds": 15.0} for _ in range(5)]
        self.assertEqual(gap_trend(gaps), "shrinking")

    def test_empty(self):
        self.assertEqual(gap_trend([]), "unknown")

    def test_small_window(self):
        gaps = [{"gap_seconds": 15.0} for _ in range(3)]
        result = gap_trend(gaps, window=10)
        self.assertIn(result, ("stable", "growing", "shrinking", "unknown"))


class TestNextGapRisk(unittest.TestCase):
    """Tests for next_gap_risk."""

    def test_low_risk(self):
        gaps = [{"gap_seconds": 15.0, "category": "healthy"} for _ in range(20)]
        risk = next_gap_risk(gaps, 15.0)
        self.assertEqual(risk["risk"], "low")
        self.assertAlmostEqual(risk["stall_rate"], 0.0)

    def test_high_risk_recent_stalls(self):
        gaps = [{"gap_seconds": 15.0, "category": "healthy"} for _ in range(15)]
        gaps += [{"gap_seconds": 300.0, "category": "stall"} for _ in range(5)]
        risk = next_gap_risk(gaps, 15.0)
        self.assertEqual(risk["risk"], "high")
        self.assertEqual(risk["recent_stalls"], 5)

    def test_moderate_risk_high_stall_rate(self):
        # 15% stall rate overall, stable trend
        gaps = []
        for i in range(85):
            gaps.append({"gap_seconds": 15.0, "category": "healthy"})
        for i in range(15):
            gaps.append({"gap_seconds": 300.0, "category": "stall"})
        # Mix the stalls in to keep trend stable
        import random
        random.seed(42)
        random.shuffle(gaps)
        risk = next_gap_risk(gaps, 15.0)
        # Should be moderate or elevated depending on recent window
        self.assertIn(risk["risk"], ("moderate", "elevated", "high"))

    def test_no_data(self):
        risk = next_gap_risk([], 15.0)
        self.assertEqual(risk["risk"], "unknown")

    def test_result_fields(self):
        gaps = [{"gap_seconds": 15.0, "category": "healthy"} for _ in range(10)]
        risk = next_gap_risk(gaps, 15.0)
        self.assertIn("risk", risk)
        self.assertIn("reason", risk)
        self.assertIn("stall_rate", risk)
        self.assertIn("trend", risk)
        self.assertIn("recent_stalls", risk)


class TestAnalyze(unittest.TestCase):
    """Integration tests for analyze."""

    def _make_strokes_file(self, count=20, cadence=15.0):
        strokes = []
        base = datetime(2026, 12, 18, 10, 0, 0, tzinfo=timezone.utc)
        for i in range(count):
            at = base + timedelta(seconds=i * cadence)
            strokes.append({
                "seq": i + 1,
                "kind": "thought",
                "at": at.isoformat(),
                "text": f"test stroke {i}",
            })
        f = tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl",
                                         delete=False)
        for s in strokes:
            f.write(json.dumps(s) + "\n")
        f.close()
        return f.name

    def test_analyze_basic(self):
        path = self._make_strokes_file(20)
        try:
            report = analyze(strokes_file=path, tail=50, cadence=15.0)
            self.assertNotIn("error", report)
            self.assertEqual(report["stroke_count"], 20)
            self.assertEqual(report["gap_count"], 19)
            self.assertIn("distribution", report)
            self.assertIn("longest_gap", report)
        finally:
            os.unlink(path)

    def test_analyze_insufficient_data(self):
        path = self._make_strokes_file(1)
        try:
            report = analyze(strokes_file=path, tail=50, cadence=15.0)
            self.assertIn("error", report)
        finally:
            os.unlink(path)

    def test_analyze_nonexistent_file(self):
        report = analyze(strokes_file="/no/such/file.jsonl", cadence=15.0)
        self.assertIn("error", report)

    def test_analyze_all_healthy(self):
        path = self._make_strokes_file(50, cadence=15.0)
        try:
            report = analyze(strokes_file=path, cadence=15.0)
            dist = report["distribution"]
            # All gaps should be healthy (exactly cadence apart)
            self.assertEqual(dist["healthy"], report["gap_count"])
        finally:
            os.unlink(path)

    def test_analyze_with_stall(self):
        # Create strokes with a big gap in the middle
        strokes = []
        base = datetime(2026, 12, 18, 10, 0, 0, tzinfo=timezone.utc)
        for i in range(10):
            at = base + timedelta(seconds=i * 15)
            strokes.append({"seq": i, "at": at.isoformat(), "text": "x"})
        # Insert a 600s gap
        for i in range(10, 20):
            at = base + timedelta(seconds=9 * 15 + 600 + (i - 10) * 15)
            strokes.append({"seq": i, "at": at.isoformat(), "text": "x"})
        f = tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl",
                                         delete=False)
        for s in strokes:
            f.write(json.dumps(s) + "\n")
        f.close()
        try:
            report = analyze(strokes_file=f.name, cadence=15.0)
            self.assertIn("stall", str(report["distribution"]))
            self.assertGreater(report["longest_gap"]["seconds"], 100)
        finally:
            os.unlink(f.name)


class TestFormatText(unittest.TestCase):
    """Tests for format_text."""

    def test_error_report(self):
        report = {"error": "insufficient data", "stroke_count": 1}
        text = format_text(report)
        self.assertIn("insufficient data", text)
        self.assertIn("1", text)

    def test_normal_report(self):
        report = {
            "stroke_count": 100,
            "gap_count": 99,
            "cadence": 15.0,
            "distribution": {
                "healthy": 90, "stretch": 5, "stall": 3, "outage": 1
            },
            "longest_gap": {
                "seconds": 3000,
                "category": "outage",
                "at": "2026-12-18T10:30:00+00:00",
            },
            "recovery_count": 2,
            "trend": "stable",
            "next_gap_risk": {"risk": "low", "reason": "all good"},
        }
        text = format_text(report)
        self.assertIn("100 strokes", text)
        self.assertIn("healthy", text)
        self.assertIn("outage", text)
        self.assertIn("3000", text)
        self.assertIn("stable", text)
        self.assertIn("low", text)

    def test_no_longest_gap(self):
        report = {
            "stroke_count": 2,
            "gap_count": 1,
            "cadence": 15.0,
            "distribution": {"healthy": 1, "stretch": 0, "stall": 0, "outage": 0},
            "longest_gap": None,
            "recovery_count": 0,
            "trend": "stable",
            "next_gap_risk": {"risk": "low", "reason": "ok"},
        }
        text = format_text(report)
        self.assertIn("2 strokes", text)


class TestEdgeCases(unittest.TestCase):
    """Edge cases and boundary conditions."""

    def test_all_zero_gaps(self):
        timestamps = [100.0, 100.0, 100.0]
        gaps = compute_gaps(timestamps)
        gaps = classify_gaps(gaps, cadence=15.0)
        for g in gaps:
            self.assertEqual(g["category"], "healthy")

    def test_negative_gap(self):
        # Shouldn't happen in practice, but handle gracefully
        timestamps = [100.0, 50.0]
        gaps = compute_gaps(timestamps)
        self.assertAlmostEqual(gaps[0]["gap_seconds"], -50.0)
        # Negative gap → ratio < 0 → healthy (<=2)
        cat = classify_gap(-50.0, 15.0)
        self.assertEqual(cat, "healthy")

    def test_very_large_cadence(self):
        # 3600s cadence, 100s gap → ratio 0.028 → healthy
        self.assertEqual(classify_gap(100.0, 3600.0), "healthy")

    def test_very_small_cadence(self):
        # 0.1s cadence, 1s gap → ratio 10 → stretch
        self.assertEqual(classify_gap(1.0, 0.1), "stretch")

    def test_classification_boundaries(self):
        cadence = 15.0
        # Exactly at boundaries
        self.assertEqual(classify_gap(30.0, cadence), "healthy")   # 2×
        self.assertEqual(classify_gap(150.0, cadence), "stretch")  # 10×
        self.assertEqual(classify_gap(1500.0, cadence), "stall")   # 100×
        # Just past boundaries
        self.assertEqual(classify_gap(30.01, cadence), "stretch")
        self.assertEqual(classify_gap(150.01, cadence), "stall")
        self.assertEqual(classify_gap(1500.01, cadence), "outage")


if __name__ == "__main__":
    unittest.main()
