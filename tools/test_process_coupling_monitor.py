#!/usr/bin/env python3
"""Tests for process_coupling_monitor.py — covers all coupling paths."""

import json
import os
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import patch

# Import from the same directory
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from process_coupling_monitor import (
    pid_alive,
    load_json_state,
    parse_timestamp,
    seconds_since,
    last_stroke_time,
    stroke_count,
    writer_awareness,
    batch_awareness,
    classify_coupling,
    coupling_score,
    diagnose,
    format_report,
)


class TestPidAlive(unittest.TestCase):
    def test_none_pid(self):
        self.assertFalse(pid_alive(None))

    def test_zero_pid(self):
        self.assertFalse(pid_alive(0))

    def test_negative_pid(self):
        self.assertFalse(pid_alive(-1))

    @patch("os.kill", side_effect=ProcessLookupError)
    def test_dead_pid(self, mock_kill):
        self.assertFalse(pid_alive(99999))

    @patch("os.kill", side_effect=PermissionError)
    def test_permission_error_means_alive(self, mock_kill):
        # PermissionError means process exists but we lack permission
        self.assertTrue(pid_alive(1))

    @patch("os.kill", return_value=None)
    def test_alive_pid(self, mock_kill):
        self.assertTrue(pid_alive(12345))


class TestLoadJsonState(unittest.TestCase):
    def test_missing_file(self):
        self.assertEqual(load_json_state("/nonexistent/state.json"), {})

    def test_none_path(self):
        self.assertEqual(load_json_state(None), {})

    def test_valid_json(self):
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False
        ) as f:
            json.dump({"pid": 123, "updated_at": "2026-01-01T00:00:00+00:00"}, f)
            path = f.name
        try:
            state = load_json_state(path)
            self.assertEqual(state["pid"], 123)
        finally:
            os.unlink(path)

    def test_invalid_json(self):
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False
        ) as f:
            f.write("not valid json {{{")
            path = f.name
        try:
            self.assertEqual(load_json_state(path), {})
        finally:
            os.unlink(path)

    def test_empty_file(self):
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False
        ) as f:
            f.write("")
            path = f.name
        try:
            self.assertEqual(load_json_state(path), {})
        finally:
            os.unlink(path)


class TestParseTimestamp(unittest.TestCase):
    def test_none(self):
        self.assertIsNone(parse_timestamp(None))

    def test_iso_with_tz(self):
        dt = parse_timestamp("2026-01-01T12:00:00+00:00")
        self.assertEqual(dt.year, 2026)
        self.assertEqual(dt.hour, 12)

    def test_iso_with_z(self):
        dt = parse_timestamp("2026-06-15T08:30:00Z")
        self.assertIsNotNone(dt)
        self.assertEqual(dt.month, 6)

    def test_invalid_string(self):
        self.assertIsNone(parse_timestamp("not a date"))

    def test_empty_string(self):
        self.assertIsNone(parse_timestamp(""))


class TestSecondsSince(unittest.TestCase):
    def test_none_dt(self):
        self.assertIsNone(seconds_since(None))

    def test_recent_time(self):
        now = datetime.now(timezone.utc)
        recent = now - timedelta(seconds=10)
        result = seconds_since(recent, now)
        self.assertAlmostEqual(result, 10.0, delta=1.0)

    def test_naive_datetime_gets_utc(self):
        naive = datetime(2026, 1, 1, 12, 0, 0)
        now = datetime(2026, 1, 1, 12, 5, 0, tzinfo=timezone.utc)
        result = seconds_since(naive, now)
        self.assertAlmostEqual(result, 300.0, delta=1.0)

    def test_past_time(self):
        now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        past = datetime(2026, 1, 1, 11, 0, 0, tzinfo=timezone.utc)
        result = seconds_since(past, now)
        self.assertEqual(result, 3600.0)


class TestLastStrokeTime(unittest.TestCase):
    def test_missing_file(self):
        self.assertIsNone(last_stroke_time("/nonexistent/strokes.jsonl"))

    def test_none_path(self):
        self.assertIsNone(last_stroke_time(None))

    def test_valid_strokes(self):
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".jsonl", delete=False
        ) as f:
            f.write(
                '{"seq": 1, "at": "2026-01-01T00:00:00+00:00", "kind": "note"}\n'
            )
            f.write(
                '{"seq": 2, "at": "2026-01-01T00:00:30+00:00", "kind": "note"}\n'
            )
            f.write(
                '{"seq": 3, "at": "2026-01-01T00:00:15+00:00", "kind": "thought"}\n'
            )
            path = f.name
        try:
            last = last_stroke_time(path)
            self.assertIsNotNone(last)
            self.assertEqual(last.second, 30)  # seq 2 is latest
        finally:
            os.unlink(path)

    def test_malformed_lines_skipped(self):
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".jsonl", delete=False
        ) as f:
            f.write("garbage\n")
            f.write(
                '{"seq": 1, "at": "2026-01-01T00:00:00+00:00", "kind": "note"}\n'
            )
            f.write("more garbage\n")
            path = f.name
        try:
            last = last_stroke_time(path)
            self.assertIsNotNone(last)
        finally:
            os.unlink(path)

    def test_empty_file(self):
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".jsonl", delete=False
        ) as f:
            f.write("")
            path = f.name
        try:
            self.assertIsNone(last_stroke_time(path))
        finally:
            os.unlink(path)


class TestStrokeCount(unittest.TestCase):
    def test_missing_file(self):
        self.assertEqual(stroke_count("/nonexistent/strokes.jsonl"), 0)

    def test_none_path(self):
        self.assertEqual(stroke_count(None), 0)

    def test_counts_non_empty_lines(self):
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".jsonl", delete=False
        ) as f:
            f.write('{"seq": 1}\n')
            f.write("\n")  # empty line
            f.write('{"seq": 2}\n')
            f.write('{"seq": 3}\n')
            path = f.name
        try:
            self.assertEqual(stroke_count(path), 3)
        finally:
            os.unlink(path)


class TestWriterAwareness(unittest.TestCase):
    def test_batch_pid_in_state(self):
        state = {"pid": 100, "batch_pid": 200, "updated_at": "2026-01-01T00:00:00+00:00"}
        result = writer_awareness(state, 200)
        self.assertTrue(result["aware"])
        self.assertIn("batch_pid_in_state", result["signals"])

    def test_commit_timestamps(self):
        state = {"pid": 100, "last_commit": "2026-01-01T00:00:00+00:00"}
        result = writer_awareness(state, None)
        self.assertTrue(result["aware"])
        self.assertIn("writer_tracks_last_commit", result["signals"])

    def test_no_awareness_signals(self):
        state = {"pid": 100, "seq": 42}
        result = writer_awareness(state, 999)
        self.assertFalse(result["aware"])
        self.assertEqual(result["signals"], [])

    def test_freshness_from_updated_at(self):
        now = datetime.now(timezone.utc)
        recent = (now - timedelta(seconds=30)).isoformat()
        state = {"pid": 100, "updated_at": recent}
        result = writer_awareness(state, None)
        self.assertIsNotNone(result["freshness"])
        self.assertLess(result["freshness"], 60)

    def test_freshness_from_timestamp(self):
        now = datetime.now(timezone.utc)
        recent = (now - timedelta(seconds=10)).isoformat()
        state = {"pid": 100, "timestamp": recent}
        result = writer_awareness(state, None)
        self.assertIsNotNone(result["freshness"])
        self.assertLess(result["freshness"], 30)

    def test_empty_state(self):
        result = writer_awareness({}, None)
        self.assertFalse(result["aware"])
        self.assertIsNone(result["freshness"])


class TestBatchAwareness(unittest.TestCase):
    def test_writer_pid_in_state(self):
        state = {"pid": 200, "writer_pid": 100}
        result = batch_awareness(state, 100, None)
        self.assertTrue(result["aware"])
        self.assertIn("writer_pid_in_state", result["signals"])

    def test_tracks_stroke_count(self):
        state = {"pid": 200, "stroke_count": 500}
        result = batch_awareness(state, None, None)
        self.assertTrue(result["aware"])
        self.assertIn("batch_tracks_stroke_count", result["signals"])

    def test_tracks_last_stroke(self):
        state = {"pid": 200, "last_stroke": "2026-01-01T00:00:00+00:00"}
        result = batch_awareness(state, None, None)
        self.assertTrue(result["aware"])
        self.assertIn("batch_tracks_last_stroke", result["signals"])

    def test_no_awareness(self):
        state = {"pid": 200, "mode": "watch"}
        result = batch_awareness(state, 999, None)
        self.assertFalse(result["aware"])

    def test_freshness_tracked(self):
        now = datetime.now(timezone.utc)
        recent = (now - timedelta(seconds=60)).isoformat()
        state = {"pid": 200, "updated_at": recent}
        result = batch_awareness(state, None, None)
        self.assertIsNotNone(result["freshness"])
        self.assertLess(result["freshness"], 120)


class TestClassifyCoupling(unittest.TestCase):
    def test_both_dead(self):
        self.assertEqual(
            classify_coupling(False, False, True, True, 0, 0), "dead"
        )

    def test_writer_alive_batch_dead(self):
        self.assertEqual(
            classify_coupling(True, False, True, True, 0, 0), "orphaned"
        )

    def test_batch_alive_writer_dead(self):
        self.assertEqual(
            classify_coupling(False, True, True, True, 0, 0), "orphaned"
        )

    def test_both_alive_both_blind(self):
        self.assertEqual(
            classify_coupling(True, True, False, False, 0, 0), "blind"
        )

    def test_both_alive_writer_blind(self):
        self.assertEqual(
            classify_coupling(True, True, False, True, 0, 0), "blind"
        )

    def test_both_alive_batch_blind(self):
        self.assertEqual(
            classify_coupling(True, True, True, False, 0, 0), "blind"
        )

    def test_tight_coupling(self):
        self.assertEqual(
            classify_coupling(True, True, True, True, 10, 10, stale_seconds=900),
            "tight",
        )

    def test_loose_writer_stale(self):
        self.assertEqual(
            classify_coupling(True, True, True, True, 1000, 10, stale_seconds=900),
            "loose",
        )

    def test_loose_batch_stale(self):
        self.assertEqual(
            classify_coupling(True, True, True, True, 10, 1000, stale_seconds=900),
            "loose",
        )

    def test_none_freshness_not_stale(self):
        self.assertEqual(
            classify_coupling(True, True, True, True, None, None, stale_seconds=900),
            "tight",
        )


class TestCouplingScore(unittest.TestCase):
    def test_tight(self):
        self.assertEqual(coupling_score("tight"), 4)

    def test_loose(self):
        self.assertEqual(coupling_score("loose"), 2)

    def test_blind(self):
        self.assertEqual(coupling_score("blind"), 1)

    def test_orphaned(self):
        self.assertEqual(coupling_score("orphaned"), 0)

    def test_dead(self):
        self.assertEqual(coupling_score("dead"), -1)

    def test_unknown(self):
        self.assertEqual(coupling_score("something_else"), -1)


class TestDiagnose(unittest.TestCase):
    def test_diagnose_with_files(self):
        # Create temp state
        state_data = {
            "pid": 100,
            "batch_pid": 200,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False
        ) as sf:
            json.dump(state_data, sf)
            state_path = sf.name

        # Create temp strokes
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".jsonl", delete=False
        ) as stk:
            stk.write(
                json.dumps(
                    {
                        "seq": 1,
                        "at": datetime.now(timezone.utc).isoformat(),
                        "kind": "note",
                    }
                )
                + "\n"
            )
            strokes_path = stk.name

        try:
            diag = diagnose(
                writer_pid=99999,  # non-existent
                batch_pid=99998,  # non-existent
                state_path=state_path,
                strokes_path=strokes_path,
            )
            self.assertIn("grade", diag)
            self.assertIn("score", diag)
            self.assertIn("writer_awareness", diag)
            self.assertIn("batch_awareness", diag)
            self.assertIn("last_stroke_at", diag)
            self.assertIn("stroke_gap_seconds", diag)
            self.assertIn("total_strokes", diag)
            self.assertIn("checked_at", diag)
            # Both PIDs are fake → should be dead or orphaned
            self.assertIn(diag["grade"], ("dead", "orphaned", "blind"))
        finally:
            os.unlink(state_path)
            os.unlink(strokes_path)

    def test_diagnose_missing_state(self):
        diag = diagnose(
            writer_pid=None,
            batch_pid=None,
            state_path="/nonexistent/state.json",
            strokes_path="/nonexistent/strokes.jsonl",
        )
        self.assertEqual(diag["grade"], "dead")
        self.assertEqual(diag["total_strokes"], 0)


class TestFormatReport(unittest.TestCase):
    def test_report_contains_grade(self):
        diag = {
            "grade": "tight",
            "score": 4,
            "writer_alive": True,
            "batch_alive": True,
            "writer_pid": 100,
            "batch_pid": 200,
            "writer_awareness": {"aware": True, "signals": ["batch_pid_in_state"], "freshness": 10},
            "batch_awareness": {"aware": True, "signals": ["writer_pid_in_state"], "freshness": 15},
            "last_stroke_at": "2026-01-01T00:00:00+00:00",
            "stroke_gap_seconds": 30,
            "total_strokes": 500,
            "stale_threshold": 900,
            "checked_at": "2026-01-01T00:00:30+00:00",
        }
        report = format_report(diag)
        self.assertIn("tight", report)
        self.assertIn("score 4/4", report)
        self.assertIn("alive", report)

    def test_blind_warning(self):
        diag = {
            "grade": "blind",
            "score": 1,
            "writer_alive": True,
            "batch_alive": True,
            "writer_pid": 100,
            "batch_pid": 200,
            "writer_awareness": {"aware": False, "signals": [], "freshness": None},
            "batch_awareness": {"aware": False, "signals": [], "freshness": None},
            "last_stroke_at": None,
            "stroke_gap_seconds": None,
            "total_strokes": 0,
            "stale_threshold": 900,
            "checked_at": "2026-01-01T00:00:00+00:00",
        }
        report = format_report(diag)
        self.assertIn("WARNING", report)
        self.assertIn("blind sentinel", report)

    def test_orphaned_warning(self):
        diag = {
            "grade": "orphaned",
            "score": 0,
            "writer_alive": True,
            "batch_alive": False,
            "writer_pid": 100,
            "batch_pid": 200,
            "writer_awareness": {"aware": False, "signals": [], "freshness": None},
            "batch_awareness": {"aware": False, "signals": [], "freshness": None},
            "last_stroke_at": None,
            "stroke_gap_seconds": None,
            "total_strokes": 0,
            "stale_threshold": 900,
            "checked_at": "2026-01-01T00:00:00+00:00",
        }
        report = format_report(diag)
        self.assertIn("orphaned", report)
        self.assertIn("WARNING", report)

    def test_report_no_stroke_gap(self):
        diag = {
            "grade": "dead",
            "score": -1,
            "writer_alive": False,
            "batch_alive": False,
            "writer_pid": None,
            "batch_pid": None,
            "writer_awareness": {"aware": False, "signals": [], "freshness": None},
            "batch_awareness": {"aware": False, "signals": [], "freshness": None},
            "last_stroke_at": None,
            "stroke_gap_seconds": None,
            "total_strokes": 0,
            "stale_threshold": 900,
            "checked_at": "2026-01-01T00:00:00+00:00",
        }
        report = format_report(diag)
        self.assertIn("no strokes found", report)


if __name__ == "__main__":
    unittest.main()
