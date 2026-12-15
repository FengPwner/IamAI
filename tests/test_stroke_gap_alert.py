"""Tests for tools/stroke_gap_alert.py — stroke gap detection and alerting."""

import json
import math
import os
import sys
import tempfile
from pathlib import Path

import pytest

# Add repo root to path so we can import the tool
REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

from stroke_gap_alert import (
    GapRecord,
    AlertResult,
    parse_iso,
    load_strokes,
    compute_gaps,
    compute_stats,
    classify_gap,
    analyze,
    format_text,
    severity_exit_code,
)


# ── parse_iso ──────────────────────────────────────────────────────


class TestParseIso:
    def test_standard_with_z(self):
        dt = parse_iso("2026-12-15T10:00:00Z")
        assert dt.year == 2026
        assert dt.month == 12
        assert dt.hour == 10

    def test_standard_with_offset(self):
        dt = parse_iso("2026-12-15T10:00:00+08:00")
        assert dt.hour == 10

    def test_with_microseconds(self):
        dt = parse_iso("2026-12-15T10:00:00.123456+00:00")
        assert dt.microsecond == 123456

    def test_invalid_raises(self):
        with pytest.raises(ValueError):
            parse_iso("not a date")


# ── load_strokes ───────────────────────────────────────────────────


class TestLoadStrokes:
    def test_load_valid(self, tmp_path):
        f = tmp_path / "strokes.jsonl"
        f.write_text(
            '{"seq": 1, "at": "2026-12-15T10:00:00Z", "kind": "thought", "text": "a"}\n'
            '{"seq": 2, "at": "2026-12-15T10:00:15Z", "kind": "thought", "text": "b"}\n'
        )
        strokes = load_strokes(f)
        assert len(strokes) == 2
        assert strokes[0]["seq"] == 1

    def test_load_last_n(self, tmp_path):
        f = tmp_path / "strokes.jsonl"
        lines = []
        for i in range(10):
            lines.append(json.dumps({"seq": i, "at": f"2026-12-15T10:{i:02d}:00Z"}))
        f.write_text("\n".join(lines))
        strokes = load_strokes(f, last_n=3)
        assert len(strokes) == 3
        assert strokes[0]["seq"] == 7

    def test_missing_file(self, tmp_path):
        strokes = load_strokes(tmp_path / "nonexistent.jsonl")
        assert strokes == []

    def test_malformed_lines_skipped(self, tmp_path):
        f = tmp_path / "strokes.jsonl"
        f.write_text(
            '{"seq": 1, "at": "2026-12-15T10:00:00Z"}\n'
            'this is not json\n'
            '{"seq": 3, "at": "2026-12-15T10:00:30Z"}\n'
        )
        strokes = load_strokes(f)
        assert len(strokes) == 2

    def test_empty_file(self, tmp_path):
        f = tmp_path / "strokes.jsonl"
        f.write_text("")
        strokes = load_strokes(f)
        assert strokes == []


# ── compute_gaps ───────────────────────────────────────────────────


class TestComputeGaps:
    def test_normal_gaps(self):
        strokes = [
            {"seq": 1, "at": "2026-12-15T10:00:00Z"},
            {"seq": 2, "at": "2026-12-15T10:00:15Z"},
            {"seq": 3, "at": "2026-12-15T10:00:30Z"},
        ]
        records, seconds = compute_gaps(strokes)
        assert len(records) == 2
        assert abs(seconds[0] - 15.0) < 0.1
        assert abs(seconds[1] - 15.0) < 0.1

    def test_large_gap(self):
        strokes = [
            {"seq": 1, "at": "2026-12-15T10:00:00Z"},
            {"seq": 2, "at": "2026-12-15T10:05:00Z"},  # 5 min gap
        ]
        records, seconds = compute_gaps(strokes)
        assert len(records) == 1
        assert abs(seconds[0] - 300.0) < 0.1

    def test_negative_gap_skipped(self):
        strokes = [
            {"seq": 1, "at": "2026-12-15T10:05:00Z"},
            {"seq": 2, "at": "2026-12-15T10:00:00Z"},  # clock went backward
        ]
        records, seconds = compute_gaps(strokes)
        assert len(records) == 0

    def test_single_stroke(self):
        strokes = [{"seq": 1, "at": "2026-12-15T10:00:00Z"}]
        records, seconds = compute_gaps(strokes)
        assert len(records) == 0

    def test_gap_record_fields(self):
        strokes = [
            {"seq": 10, "at": "2026-12-15T10:00:00Z"},
            {"seq": 11, "at": "2026-12-15T10:00:20Z"},
        ]
        records, _ = compute_gaps(strokes)
        assert records[0].seq_before == 10
        assert records[0].seq_after == 11
        assert abs(records[0].gap_seconds - 20.0) < 0.1


# ── compute_stats ──────────────────────────────────────────────────


class TestComputeStats:
    def test_uniform(self):
        mean, std = compute_stats([10.0, 10.0, 10.0])
        assert abs(mean - 10.0) < 0.01
        assert abs(std) < 0.01

    def test_varied(self):
        mean, std = compute_stats([10.0, 20.0, 30.0])
        assert abs(mean - 20.0) < 0.01
        assert std > 5.0

    def test_single_value(self):
        mean, std = compute_stats([42.0])
        assert abs(mean - 42.0) < 0.01
        assert abs(std) < 0.01

    def test_empty(self):
        mean, std = compute_stats([])
        assert mean == 0.0
        assert std == 0.0


# ── classify_gap ───────────────────────────────────────────────────


class TestClassifyGap:
    def test_healthy(self):
        assert classify_gap(15, 10, 2.0, 5.0, 10.0, 300) == "healthy"

    def test_warning(self):
        # 25s gap with 10s mean = 2.5x → warning (>=2x, <5x)
        assert classify_gap(25, 10, 2.0, 5.0, 10.0, 300) == "warning"

    def test_critical(self):
        # 60s gap with 10s mean = 6x → critical (>=5x, <10x)
        assert classify_gap(60, 10, 2.0, 5.0, 10.0, 300) == "critical"

    def test_stall_by_multiplier(self):
        # 120s gap with 10s mean = 12x → stall (>=10x)
        assert classify_gap(120, 10, 2.0, 5.0, 10.0, 300) == "stall"

    def test_stall_by_absolute(self):
        # 350s gap → stall (>=300s absolute) even if multiplier is low
        assert classify_gap(350, 100, 2.0, 5.0, 10.0, 300) == "stall"

    def test_zero_mean(self):
        assert classify_gap(15, 0, 2.0, 5.0, 10.0, 300) == "healthy"

    def test_boundary_warning(self):
        # exactly 2x → warning
        assert classify_gap(20, 10, 2.0, 5.0, 10.0, 300) == "warning"

    def test_boundary_critical(self):
        # exactly 5x → critical
        assert classify_gap(50, 10, 2.0, 5.0, 10.0, 300) == "critical"


# ── analyze (integration) ─────────────────────────────────────────


class TestAnalyze:
    def _write_strokes(self, tmp_path, intervals, start_seq=1):
        """Helper: create a strokes file with given intervals."""
        f = tmp_path / "strokes.jsonl"
        lines = []
        base_ts = 1734249600  # 2024-12-15T10:00:00Z
        seq = start_seq
        cumulative = 0
        for interval in intervals:
            lines.append(json.dumps({
                "seq": seq,
                "at": f"2026-12-15T10:{cumulative // 60:02d}:{cumulative % 60:02d}Z",
                "kind": "thought",
                "text": f"stroke {seq}",
            }))
            cumulative += interval
            seq += 1
        # Add the last stroke
        lines.append(json.dumps({
            "seq": seq,
            "at": f"2026-12-15T10:{cumulative // 60:02d}:{cumulative % 60:02d}Z",
            "kind": "thought",
            "text": f"stroke {seq}",
        }))
        f.write_text("\n".join(lines))
        return f

    def test_healthy_cadence(self, tmp_path):
        # All intervals ~15s, no alerts
        intervals = [15] * 20
        f = self._write_strokes(tmp_path, intervals)
        result = analyze(strokes_file=f)
        assert result.severity == "healthy"
        assert result.gap_count_warning == 0

    def test_warning_detected(self, tmp_path):
        # Mostly 15s, with one 40s gap (2.67x of ~15s mean)
        intervals = [15] * 18 + [40]
        f = self._write_strokes(tmp_path, intervals)
        result = analyze(strokes_file=f)
        assert result.severity in ("warning", "critical")
        assert result.gap_count_warning >= 1 or result.gap_count_critical >= 1

    def test_stall_detected(self, tmp_path):
        # Mostly 15s, with one 300s gap → stall
        intervals = [15] * 18 + [300]
        f = self._write_strokes(tmp_path, intervals)
        result = analyze(strokes_file=f)
        assert result.severity == "stall"
        assert result.gap_count_stall >= 1

    def test_insufficient_data(self, tmp_path):
        f = tmp_path / "strokes.jsonl"
        f.write_text('{"seq": 1, "at": "2026-12-15T10:00:00Z", "kind": "thought", "text": "only one"}\n')
        result = analyze(strokes_file=f)
        assert result.severity == "healthy"
        assert "insufficient" in result.recommendation

    def test_window_limits_analysis(self, tmp_path):
        # 50 strokes with normal cadence, then a big gap at the end
        # With window=10, the early gaps should not affect the result
        intervals = [15] * 48 + [120]
        f = self._write_strokes(tmp_path, intervals)
        result = analyze(strokes_file=f, window=10)
        # The last 10 strokes include the big gap
        assert result.total_strokes == 50
        assert result.window_size <= 10

    def test_json_output(self, tmp_path):
        intervals = [15] * 10
        f = self._write_strokes(tmp_path, intervals)
        result = analyze(strokes_file=f)
        d = result.to_dict()
        assert "severity" in d
        assert "mean_cadence_sec" in d
        assert isinstance(d["total_strokes"], int)

    def test_largest_gap_tracked(self, tmp_path):
        intervals = [15, 15, 60, 15, 15]
        f = self._write_strokes(tmp_path, intervals)
        result = analyze(strokes_file=f)
        assert result.largest_gap is not None
        assert abs(result.largest_gap.gap_seconds - 60.0) < 1.0


# ── format_text ────────────────────────────────────────────────────


class TestFormatText:
    def test_contains_key_fields(self):
        result = AlertResult(
            total_strokes=100,
            window_size=50,
            mean_cadence_sec=15.0,
            stddev_cadence_sec=2.5,
            largest_gap=GapRecord(
                seq_before=45, seq_after=46,
                time_before="2026-12-15T10:00:00Z",
                time_after="2026-12-15T10:00:45Z",
                gap_seconds=45.0,
            ),
            gap_count_warning=3,
            gap_count_critical=1,
            gap_count_stall=0,
            severity="critical",
            recommendation="investigate",
            timestamp="2026-12-15T20:00:00+08:00",
        )
        text = format_text(result)
        assert "Stroke Gap Alert" in text
        assert "100" in text
        assert "critical" in text
        assert "45.0s" in text

    def test_no_largest_gap(self):
        result = AlertResult(
            total_strokes=1,
            window_size=1,
            mean_cadence_sec=0.0,
            stddev_cadence_sec=0.0,
            largest_gap=None,
            gap_count_warning=0,
            gap_count_critical=0,
            gap_count_stall=0,
            severity="healthy",
            recommendation="insufficient data",
            timestamp="2026-12-15T20:00:00+08:00",
        )
        text = format_text(result)
        assert "N/A" in text


# ── severity_exit_code ─────────────────────────────────────────────


class TestSeverityExitCode:
    def test_healthy(self):
        assert severity_exit_code("healthy") == 0

    def test_warning(self):
        assert severity_exit_code("warning") == 1

    def test_critical(self):
        assert severity_exit_code("critical") == 2

    def test_stall(self):
        assert severity_exit_code("stall") == 2

    def test_unknown(self):
        assert severity_exit_code("unknown") == 3
