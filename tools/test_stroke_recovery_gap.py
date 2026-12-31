#!/usr/bin/env python3
"""Tests for stroke_recovery_gap.py — gap detection and classification."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

# Allow importing from tools/
sys.path.insert(0, os.path.dirname(__file__))

from stroke_recovery_gap import (
    classify,
    find_gaps,
    fmt_duration,
    load_strokes,
    parse_ts,
    summarize,
    BLIP_CEILING,
    SHORT_CEILING,
    MEDIUM_CEILING,
    LONG_CEILING,
)


class TestClassify(unittest.TestCase):
    """Gap duration classification."""

    def test_blip(self):
        self.assertEqual(classify(0), "blip")
        self.assertEqual(classify(30), "blip")
        self.assertEqual(classify(59), "blip")

    def test_short(self):
        self.assertEqual(classify(60), "short")
        self.assertEqual(classify(300), "short")
        self.assertEqual(classify(599), "short")

    def test_medium(self):
        self.assertEqual(classify(600), "medium")
        self.assertEqual(classify(1800), "medium")
        self.assertEqual(classify(3599), "medium")

    def test_long(self):
        self.assertEqual(classify(3600), "long")
        self.assertEqual(classify(7200), "long")
        self.assertEqual(classify(21599), "long")

    def test_extended(self):
        self.assertEqual(classify(21600), "extended")
        self.assertEqual(classify(86400), "extended")


class TestFmtDuration(unittest.TestCase):
    """Human-readable duration formatting."""

    def test_seconds(self):
        self.assertEqual(fmt_duration(0), "0s")
        self.assertEqual(fmt_duration(45), "45s")

    def test_minutes(self):
        self.assertEqual(fmt_duration(60), "1m00s")
        self.assertEqual(fmt_duration(90), "1m30s")
        self.assertEqual(fmt_duration(599), "9m59s")

    def test_hours(self):
        self.assertEqual(fmt_duration(3600), "1h00m")
        self.assertEqual(fmt_duration(5400), "1h30m")
        self.assertEqual(fmt_duration(86400), "24h00m")


class TestParseTs(unittest.TestCase):
    """ISO 8601 timestamp parsing."""

    def test_with_z(self):
        dt = parse_ts("2026-12-31T10:00:00Z")
        self.assertEqual(dt.year, 2026)
        self.assertEqual(dt.hour, 10)

    def test_with_offset(self):
        dt = parse_ts("2026-12-31T10:00:00+00:00")
        self.assertEqual(dt.hour, 10)


class TestLoadStrokes(unittest.TestCase):
    """JSONL loading with tail support."""

    def _write_strokes(self, strokes: list[dict]) -> str:
        fd, path = tempfile.mkstemp(suffix=".jsonl")
        with os.fdopen(fd, "w") as f:
            for s in strokes:
                f.write(json.dumps(s) + "\n")
        return path

    def test_load_all(self):
        path = self._write_strokes([
            {"seq": 1, "at": "2026-01-01T00:00:00Z", "kind": "thought", "text": "a"},
            {"seq": 2, "at": "2026-01-01T00:00:15Z", "kind": "thought", "text": "b"},
        ])
        try:
            result = load_strokes(path=__import__("pathlib").Path(path))
            self.assertEqual(len(result), 2)
        finally:
            os.unlink(path)

    def test_tail(self):
        path = self._write_strokes([
            {"seq": i, "at": f"2026-01-01T00:{i:02d}:00Z", "kind": "thought", "text": f"s{i}"}
            for i in range(10)
        ])
        try:
            result = load_strokes(path=__import__("pathlib").Path(path), tail=3)
            self.assertEqual(len(result), 3)
            self.assertEqual(result[0]["seq"], 7)
        finally:
            os.unlink(path)

    def test_missing_file(self):
        result = load_strokes(path=__import__("pathlib").Path("/tmp/nonexistent_xyz.jsonl"))
        self.assertEqual(result, [])

    def test_malformed_lines_skipped(self):
        fd, path = tempfile.mkstemp(suffix=".jsonl")
        with os.fdopen(fd, "w") as f:
            f.write('{"seq": 1, "at": "2026-01-01T00:00:00Z", "kind": "thought", "text": "ok"}\n')
            f.write("NOT JSON\n")
            f.write('{"seq": 2, "at": "2026-01-01T00:00:15Z", "kind": "thought", "text": "ok2"}\n')
        try:
            result = load_strokes(path=__import__("pathlib").Path(path))
            self.assertEqual(len(result), 2)
        finally:
            os.unlink(path)


class TestFindGaps(unittest.TestCase):
    """Gap detection between consecutive strokes."""

    def _strokes(self, times: list[str]) -> list[dict]:
        return [
            {"seq": i + 1, "at": t, "kind": "thought", "text": f"stroke {i}"}
            for i, t in enumerate(times)
        ]

    def test_no_gaps(self):
        strokes = self._strokes([
            "2026-01-01T00:00:00Z",
            "2026-01-01T00:00:15Z",
            "2026-01-01T00:00:30Z",
        ])
        gaps = find_gaps(strokes, min_gap=60)
        self.assertEqual(len(gaps), 0)

    def test_one_short_gap(self):
        strokes = self._strokes([
            "2026-01-01T00:00:00Z",
            "2026-01-01T00:05:00Z",  # 5 min gap
        ])
        gaps = find_gaps(strokes, min_gap=60)
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]["label"], "short")
        self.assertAlmostEqual(gaps[0]["seconds"], 300, delta=1)

    def test_medium_gap(self):
        strokes = self._strokes([
            "2026-01-01T00:00:00Z",
            "2026-01-01T00:30:00Z",  # 30 min gap
        ])
        gaps = find_gaps(strokes, min_gap=60)
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]["label"], "medium")

    def test_long_gap(self):
        strokes = self._strokes([
            "2026-01-01T00:00:00Z",
            "2026-01-01T03:00:00Z",  # 3 hour gap
        ])
        gaps = find_gaps(strokes, min_gap=60)
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]["label"], "long")

    def test_extended_gap(self):
        strokes = self._strokes([
            "2026-01-01T00:00:00Z",
            "2026-01-02T00:00:00Z",  # 24 hour gap
        ])
        gaps = find_gaps(strokes, min_gap=60)
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]["label"], "extended")

    def test_multiple_gaps(self):
        strokes = self._strokes([
            "2026-01-01T00:00:00Z",
            "2026-01-01T00:00:15Z",   # 15s — blip, below threshold
            "2026-01-01T00:05:15Z",   # 5 min — short
            "2026-01-01T00:05:30Z",   # 15s — blip
            "2026-01-01T01:05:30Z",   # 1 hour — long
        ])
        gaps = find_gaps(strokes, min_gap=60)
        self.assertEqual(len(gaps), 2)
        self.assertEqual(gaps[0]["label"], "short")
        self.assertEqual(gaps[1]["label"], "long")

    def test_min_gap_filter(self):
        strokes = self._strokes([
            "2026-01-01T00:00:00Z",
            "2026-01-01T00:02:00Z",  # 2 min — short
        ])
        gaps_high = find_gaps(strokes, min_gap=300)  # 5 min threshold
        self.assertEqual(len(gaps_high), 0)
        gaps_low = find_gaps(strokes, min_gap=60)
        self.assertEqual(len(gaps_low), 1)

    def test_empty_strokes(self):
        self.assertEqual(find_gaps([], min_gap=60), [])

    def test_single_stroke(self):
        strokes = self._strokes(["2026-01-01T00:00:00Z"])
        self.assertEqual(find_gaps(strokes, min_gap=60), [])


class TestSummarize(unittest.TestCase):
    """Summary statistics from gap lists."""

    def test_empty(self):
        s = summarize([])
        self.assertEqual(s["count"], 0)
        self.assertEqual(s["total_lost_seconds"], 0)
        self.assertEqual(s["worst_gap_human"], "none")

    def test_summary(self):
        gaps = [
            {"label": "short", "seconds": 120},
            {"label": "long", "seconds": 7200},
            {"label": "short", "seconds": 300},
        ]
        s = summarize(gaps)
        self.assertEqual(s["count"], 3)
        self.assertAlmostEqual(s["total_lost_seconds"], 7620, delta=0.1)
        self.assertAlmostEqual(s["worst_gap_seconds"], 7200, delta=0.1)
        self.assertEqual(s["by_label"]["short"], 2)
        self.assertEqual(s["by_label"]["long"], 1)


if __name__ == "__main__":
    unittest.main()
