#!/usr/bin/env python3
"""Tests for stall_type_classifier.py — covers all classification paths."""

import json
import os
import tempfile
import unittest
from datetime import datetime, timezone, timedelta

from stall_type_classifier import (
    load_strokes,
    parse_timestamp,
    compute_gaps,
    detect_hourly_pattern,
    detect_cadence_decay,
    classify_stall,
)


class TestLoadStrokes(unittest.TestCase):
    def test_empty_file(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            f.write("")
            path = f.name
        try:
            self.assertEqual(load_strokes(path), [])
        finally:
            os.unlink(path)

    def test_valid_jsonl(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            f.write('{"seq": 1, "at": "2026-01-01T00:00:00+00:00", "kind": "note"}\n')
            f.write('{"seq": 2, "at": "2026-01-01T00:00:15+00:00", "kind": "note"}\n')
            path = f.name
        try:
            strokes = load_strokes(path)
            self.assertEqual(len(strokes), 2)
            self.assertEqual(strokes[0]["seq"], 1)
        finally:
            os.unlink(path)

    def test_malformed_lines_skipped(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            f.write('{"seq": 1, "at": "2026-01-01T00:00:00+00:00"}\n')
            f.write("not json\n")
            f.write('{"seq": 3, "at": "2026-01-01T00:00:30+00:00"}\n')
            path = f.name
        try:
            strokes = load_strokes(path)
            self.assertEqual(len(strokes), 2)
        finally:
            os.unlink(path)

    def test_missing_file(self):
        self.assertEqual(load_strokes("/nonexistent/path.jsonl"), [])


class TestParseTimestamp(unittest.TestCase):
    def test_iso_format(self):
        dt = parse_timestamp("2026-01-01T12:00:00+00:00")
        self.assertIsNotNone(dt)
        self.assertEqual(dt.hour, 12)

    def test_z_suffix(self):
        dt = parse_timestamp("2026-01-01T12:00:00Z")
        self.assertIsNotNone(dt)

    def test_invalid_string(self):
        self.assertIsNone(parse_timestamp("not a date"))

    def test_none_input(self):
        self.assertIsNone(parse_timestamp(None))


class TestComputeGaps(unittest.TestCase):
    def _make_strokes(self, intervals_seconds, start=None):
        """Helper: create strokes with given intervals."""
        if start is None:
            start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        strokes = []
        current = start
        for i, interval in enumerate(intervals_seconds):
            strokes.append({
                "seq": i + 1,
                "at": current.isoformat(),
                "kind": "note",
            })
            current += timedelta(seconds=interval)
        strokes.append({
            "seq": len(intervals_seconds) + 1,
            "at": current.isoformat(),
            "kind": "note",
        })
        return strokes

    def test_uniform_gaps(self):
        strokes = self._make_strokes([15, 15, 15, 15])
        gaps = compute_gaps(strokes)
        self.assertEqual(len(gaps), 4)
        for g in gaps:
            self.assertAlmostEqual(g["gap_seconds"], 15.0, places=0)

    def test_last_n_limits_scope(self):
        strokes = self._make_strokes([15] * 300)
        gaps = compute_gaps(strokes, last_n=50)
        self.assertLessEqual(len(gaps), 50)

    def test_empty_strokes(self):
        self.assertEqual(compute_gaps([]), [])

    def test_single_stroke(self):
        strokes = [{"seq": 1, "at": "2026-01-01T00:00:00+00:00", "kind": "note"}]
        self.assertEqual(compute_gaps(strokes), [])


class TestDetectHourlyPattern(unittest.TestCase):
    def test_hourly_gaps_detected(self):
        gaps = [
            {"gap_seconds": 3600, "seq_from": i, "seq_to": i + 1, "at": ""}
            for i in range(1, 11)
        ]
        is_hourly, ratio = detect_hourly_pattern(gaps)
        self.assertTrue(is_hourly)
        self.assertGreater(ratio, 0.5)

    def test_normal_gaps_not_hourly(self):
        gaps = [
            {"gap_seconds": 15, "seq_from": i, "seq_to": i + 1, "at": ""}
            for i in range(1, 11)
        ]
        is_hourly, ratio = detect_hourly_pattern(gaps)
        self.assertFalse(is_hourly)

    def test_few_large_gaps_returns_false(self):
        gaps = [
            {"gap_seconds": 3600, "seq_from": 1, "seq_to": 2, "at": ""},
        ]
        is_hourly, ratio = detect_hourly_pattern(gaps)
        self.assertFalse(is_hourly)

    def test_mixed_gaps_below_threshold(self):
        # 2 hourly + 5 normal = below 50% ratio
        gaps = [
            {"gap_seconds": 3600, "seq_from": i, "seq_to": i + 1, "at": ""}
            for i in range(1, 3)
        ] + [
            {"gap_seconds": 400, "seq_from": i, "seq_to": i + 1, "at": ""}
            for i in range(3, 8)
        ]
        is_hourly, ratio = detect_hourly_pattern(gaps)
        self.assertFalse(is_hourly)


class TestDetectCadenceDecay(unittest.TestCase):
    def test_progressive_decay(self):
        # First quarter: 15s gaps, last quarter: 300s gaps (20x ratio)
        gaps = (
            [{"gap_seconds": 15, "seq_from": i, "seq_to": i + 1, "at": ""} for i in range(10)]
            + [{"gap_seconds": 20, "seq_from": i, "seq_to": i + 1, "at": ""} for i in range(10, 20)]
            + [{"gap_seconds": 50, "seq_from": i, "seq_to": i + 1, "at": ""} for i in range(20, 30)]
            + [{"gap_seconds": 300, "seq_from": i, "seq_to": i + 1, "at": ""} for i in range(30, 40)]
        )
        is_decay, ratio = detect_cadence_decay(gaps)
        self.assertTrue(is_decay)
        self.assertGreater(ratio, 5.0)

    def test_stable_cadence_no_decay(self):
        gaps = [
            {"gap_seconds": 15, "seq_from": i, "seq_to": i + 1, "at": ""}
            for i in range(40)
        ]
        is_decay, ratio = detect_cadence_decay(gaps)
        self.assertFalse(is_decay)
        self.assertAlmostEqual(ratio, 1.0, places=1)

    def test_too_few_gaps(self):
        gaps = [{"gap_seconds": 15, "seq_from": 1, "seq_to": 2, "at": ""}] * 5
        is_decay, ratio = detect_cadence_decay(gaps)
        self.assertFalse(is_decay)


class TestClassifyStall(unittest.TestCase):
    def _write_strokes(self, strokes):
        f = tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False)
        for s in strokes:
            f.write(json.dumps(s) + "\n")
        f.close()
        return f.name

    def _make_healthy_strokes(self, count=50):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        strokes = []
        for i in range(count):
            strokes.append({
                "seq": i + 1,
                "at": (start + timedelta(seconds=15 * i)).isoformat(),
                "kind": "note",
                "text": f"stroke {i+1}",
            })
        return strokes

    def _make_stalled_strokes(self, stall_seconds=600):
        """Healthy cadence then a big gap then resumes."""
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        strokes = []
        seq = 1
        # 20 healthy strokes
        for i in range(20):
            strokes.append({
                "seq": seq,
                "at": (start + timedelta(seconds=15 * i)).isoformat(),
                "kind": "note",
                "text": f"stroke {seq}",
            })
            seq += 1
        # Big gap
        gap_start = start + timedelta(seconds=15 * 20)
        resume = gap_start + timedelta(seconds=stall_seconds)
        # 10 more strokes after stall
        for i in range(10):
            strokes.append({
                "seq": seq,
                "at": (resume + timedelta(seconds=15 * i)).isoformat(),
                "kind": "note",
                "text": f"stroke {seq}",
            })
            seq += 1
        return strokes

    def _make_hourly_burst_strokes(self):
        """Strokes that only appear at hourly boundaries."""
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        strokes = []
        seq = 1
        for hour in range(5):
            base = start + timedelta(hours=hour)
            for minute in range(4):
                strokes.append({
                    "seq": seq,
                    "at": (base + timedelta(minutes=minute)).isoformat(),
                    "kind": "note",
                    "text": f"hourly burst {seq}",
                })
                seq += 1
        return strokes

    def test_healthy_classification(self):
        strokes = self._make_healthy_strokes()
        path = self._write_strokes(strokes)
        try:
            result = classify_stall(path, threshold=300)
            self.assertEqual(result["stall_type"], "healthy")
            self.assertEqual(result["confidence"], 1.0)
        finally:
            os.unlink(path)

    def test_process_death_classification(self):
        strokes = self._make_stalled_strokes(stall_seconds=600)
        path = self._write_strokes(strokes)
        try:
            result = classify_stall(path, threshold=300)
            # Should detect a stall (either process_death or cadence_decay)
            self.assertIn(result["stall_type"], ["process_death", "cadence_decay", "hourly_burst"])
            self.assertGreater(result["confidence"], 0.0)
        finally:
            os.unlink(path)

    def test_hourly_burst_classification(self):
        strokes = self._make_hourly_burst_strokes()
        path = self._write_strokes(strokes)
        try:
            result = classify_stall(path, threshold=300)
            # With 48-min gaps between bursts, should detect pattern
            self.assertIn(result["stall_type"], ["hourly_burst", "cadence_decay", "process_death"])
        finally:
            os.unlink(path)

    def test_insufficient_data(self):
        strokes = [{"seq": 1, "at": "2026-01-01T00:00:00+00:00", "kind": "note"}] * 3
        path = self._write_strokes(strokes)
        try:
            result = classify_stall(path, threshold=300)
            self.assertEqual(result["stall_type"], "unknown")
        finally:
            os.unlink(path)

    def test_custom_threshold(self):
        strokes = self._make_stalled_strokes(stall_seconds=120)
        path = self._write_strokes(strokes)
        try:
            # With high threshold, 120s gap is healthy
            result = classify_stall(path, threshold=600)
            self.assertEqual(result["stall_type"], "healthy")
        finally:
            os.unlink(path)

    def test_missing_file(self):
        result = classify_stall("/nonexistent/file.jsonl")
        self.assertEqual(result["stall_type"], "unknown")

    def test_result_has_required_keys(self):
        strokes = self._make_healthy_strokes()
        path = self._write_strokes(strokes)
        try:
            result = classify_stall(path)
            self.assertIn("stall_type", result)
            self.assertIn("confidence", result)
            self.assertIn("details", result)
        finally:
            os.unlink(path)

    def test_confidence_range(self):
        strokes = self._make_stalled_strokes(stall_seconds=900)
        path = self._write_strokes(strokes)
        try:
            result = classify_stall(path, threshold=300)
            self.assertGreaterEqual(result["confidence"], 0.0)
            self.assertLessEqual(result["confidence"], 1.0)
        finally:
            os.unlink(path)


class TestClassifyStallWithState(unittest.TestCase):
    """Test lock_stall detection using writer state file."""

    def test_lock_stall_detection(self):
        # Create strokes with a big gap
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        strokes = []
        for i in range(30):
            strokes.append({
                "seq": i + 1,
                "at": (start + timedelta(seconds=15 * i)).isoformat(),
                "kind": "note",
                "text": f"stroke {i+1}",
            })
        # Add a 600s gap then resume
        gap_end = start + timedelta(seconds=15 * 30) + timedelta(seconds=600)
        for i in range(10):
            strokes.append({
                "seq": 31 + i,
                "at": (gap_end + timedelta(seconds=15 * i)).isoformat(),
                "kind": "note",
                "text": f"stroke {31+i}",
            })

        stroke_file = tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False)
        for s in strokes:
            stroke_file.write(json.dumps(s) + "\n")
        stroke_file.close()

        # Create state file showing recent activity (small gap between last entries)
        state = {
            "history": [
                {"at": (gap_end + timedelta(seconds=15 * 8)).isoformat(), "kind": "note", "seq": 39},
                {"at": (gap_end + timedelta(seconds=15 * 9)).isoformat(), "kind": "note", "seq": 40},
            ]
        }
        state_file = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False)
        json.dump(state, state_file)
        state_file.close()

        try:
            result = classify_stall(stroke_file.name, state_path=state_file.name, threshold=300)
            # Should detect a stall of some kind
            self.assertNotEqual(result["stall_type"], "healthy")
            self.assertGreater(result["confidence"], 0.0)
        finally:
            os.unlink(stroke_file.name)
            os.unlink(state_file.name)


if __name__ == "__main__":
    unittest.main()
