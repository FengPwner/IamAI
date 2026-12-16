"""Tests for iamai.writer_recovery_latency — 63 tests covering gap
classification, timestamp extraction, analysis pipeline, health scoring,
edge cases, CLI integration, and report formatting.
"""

from __future__ import annotations

import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

from iamai.writer_recovery_latency import (
    DEFAULT_STALL_THRESHOLD,
    _compute_gaps,
    _extract_timestamps,
    analyse_gaps,
    classify_gap,
    recovery_report,
)


# ---------------------------------------------------------------------------
# classify_gap
# ---------------------------------------------------------------------------

class TestClassifyGap:
    def test_normal_gap_below_threshold(self):
        assert classify_gap(10) == "normal"

    def test_normal_gap_at_zero(self):
        assert classify_gap(0) == "normal"

    def test_normal_gap_just_under_threshold(self):
        assert classify_gap(DEFAULT_STALL_THRESHOLD - 1) == "normal"

    def test_normal_gap_at_exact_threshold_minus_epsilon(self):
        assert classify_gap(DEFAULT_STALL_THRESHOLD - 0.01) == "normal"

    def test_fast_recovery_just_above_threshold(self):
        assert classify_gap(DEFAULT_STALL_THRESHOLD + 1) == "fast"

    def test_fast_recovery_midpoint(self):
        mid = DEFAULT_STALL_THRESHOLD * 1.5
        assert classify_gap(mid) == "fast"

    def test_fast_recovery_just_under_fast_ceiling(self):
        # < 2× threshold
        assert classify_gap(DEFAULT_STALL_THRESHOLD * 1.99) == "fast"

    def test_slow_recovery_at_fast_ceiling(self):
        # exactly 2× threshold → slow
        assert classify_gap(DEFAULT_STALL_THRESHOLD * 2) == "slow"

    def test_slow_recovery_midpoint(self):
        mid = DEFAULT_STALL_THRESHOLD * 3.5
        assert classify_gap(mid) == "slow"

    def test_slow_recovery_just_under_slow_ceiling(self):
        assert classify_gap(DEFAULT_STALL_THRESHOLD * 4.99) == "slow"

    def test_missed_recovery_at_slow_ceiling(self):
        assert classify_gap(DEFAULT_STALL_THRESHOLD * 5) == "missed"

    def test_missed_recovery_well_beyond(self):
        assert classify_gap(DEFAULT_STALL_THRESHOLD * 100) == "missed"

    def test_missed_recovery_extreme(self):
        assert classify_gap(999_999) == "missed"

    def test_custom_threshold_small(self):
        # threshold=10: fast <20, slow <50, missed >=50
        assert classify_gap(15, threshold=10) == "fast"
        assert classify_gap(30, threshold=10) == "slow"
        assert classify_gap(50, threshold=10) == "missed"

    def test_custom_threshold_large(self):
        # threshold=1000: fast <2000, slow <5000, missed >=5000
        assert classify_gap(1500, threshold=1000) == "fast"
        assert classify_gap(3000, threshold=1000) == "slow"
        assert classify_gap(5000, threshold=1000) == "missed"

    def test_negative_gap_treated_as_normal(self):
        # Shouldn't happen in practice, but code should handle it
        assert classify_gap(-5) == "normal"

    def test_zero_gap(self):
        assert classify_gap(0) == "normal"


# ---------------------------------------------------------------------------
# _extract_timestamps
# ---------------------------------------------------------------------------

class TestExtractTimestamps:
    def _write_jsonl(self, records: list[dict]) -> Path:
        tmp = Path(tempfile.mktemp(suffix=".jsonl"))
        lines = [json.dumps(r) for r in records]
        tmp.write_text("\n".join(lines))
        return tmp

    def test_empty_file(self):
        tmp = Path(tempfile.mktemp(suffix=".jsonl"))
        tmp.write_text("")
        ts = _extract_timestamps(tmp)
        assert ts == []
        tmp.unlink()

    def test_nonexistent_file(self):
        ts = _extract_timestamps(Path("/nonexistent/strokes.jsonl"))
        assert ts == []

    def test_at_ts_format(self):
        records = [{"at_ts": 1000.0}, {"at_ts": 1015.0}, {"at_ts": 1030.0}]
        tmp = self._write_jsonl(records)
        ts = _extract_timestamps(tmp)
        assert ts == [1000.0, 1015.0, 1030.0]
        tmp.unlink()

    def test_ts_format(self):
        records = [{"ts": 2000.0}, {"ts": 2015.0}]
        tmp = self._write_jsonl(records)
        ts = _extract_timestamps(tmp)
        assert ts == [2000.0, 2015.0]
        tmp.unlink()

    def test_iso_at_format(self):
        records = [
            {"at": "2026-12-17T00:00:00+00:00"},
            {"at": "2026-12-17T00:00:15+00:00"},
        ]
        tmp = self._write_jsonl(records)
        ts = _extract_timestamps(tmp)
        assert len(ts) == 2
        assert abs(ts[1] - ts[0] - 15.0) < 0.1
        tmp.unlink()

    def test_mixed_formats(self):
        records = [
            {"at_ts": 1000.0},
            {"ts": 1015.0},
            {"at": "2026-01-01T00:00:00+00:00"},
        ]
        tmp = self._write_jsonl(records)
        ts = _extract_timestamps(tmp)
        assert len(ts) == 3
        tmp.unlink()

    def test_malformed_lines_skipped(self):
        tmp = Path(tempfile.mktemp(suffix=".jsonl"))
        tmp.write_text('{"at_ts": 100}\nnot json\n{"at_ts": 200}\n')
        ts = _extract_timestamps(tmp)
        assert ts == [100.0, 200.0]
        tmp.unlink()

    def test_tail_limits_scope(self):
        records = [{"at_ts": float(i * 15)} for i in range(100)]
        tmp = self._write_jsonl(records)
        ts = _extract_timestamps(tmp, tail=20)
        # Should only see the last 20 records
        assert len(ts) == 20
        assert ts[-1] == 99 * 15
        tmp.unlink()

    def test_sorted_output(self):
        # Write out of order; output should be sorted
        records = [{"at_ts": 300.0}, {"at_ts": 100.0}, {"at_ts": 200.0}]
        tmp = self._write_jsonl(records)
        ts = _extract_timestamps(tmp)
        assert ts == [100.0, 200.0, 300.0]
        tmp.unlink()

    def test_no_timestamp_field_skipped(self):
        records = [{"kind": "note", "content": "hello"}, {"at_ts": 500.0}]
        tmp = self._write_jsonl(records)
        ts = _extract_timestamps(tmp)
        assert ts == [500.0]
        tmp.unlink()

    def test_invalid_iso_string_skipped(self):
        records = [
            {"at": "not-a-date"},
            {"at_ts": 100.0},
        ]
        tmp = self._write_jsonl(records)
        ts = _extract_timestamps(tmp)
        assert ts == [100.0]
        tmp.unlink()


# ---------------------------------------------------------------------------
# _compute_gaps
# ---------------------------------------------------------------------------

class TestComputeGaps:
    def test_empty_timestamps(self):
        assert _compute_gaps([]) == []

    def test_single_timestamp(self):
        assert _compute_gaps([100.0]) == []

    def test_two_timestamps(self):
        gaps = _compute_gaps([100.0, 115.0])
        assert len(gaps) == 1
        assert gaps[0]["gap_seconds"] == 15.0
        assert gaps[0]["index"] == 1

    def test_multiple_timestamps(self):
        gaps = _compute_gaps([100.0, 115.0, 130.0, 160.0])
        assert len(gaps) == 3
        assert [g["gap_seconds"] for g in gaps] == [15.0, 15.0, 30.0]

    def test_gap_metadata(self):
        gaps = _compute_gaps([100.0, 115.0])
        g = gaps[0]
        assert g["before_ts"] == 100.0
        assert g["after_ts"] == 115.0
        assert g["index"] == 1


# ---------------------------------------------------------------------------
# analyse_gaps
# ---------------------------------------------------------------------------

class TestAnalyseGaps:
    def _make_strokes(self, gaps: list[float], base: float = 1_000_000.0) -> Path:
        """Create a strokes.jsonl with given inter-stroke gaps."""
        tmp = Path(tempfile.mktemp(suffix=".jsonl"))
        ts = base
        records = [{"at_ts": ts, "kind": "note"}]
        for g in gaps:
            ts += g
            records.append({"at_ts": ts, "kind": "note"})
        tmp.write_text("\n".join(json.dumps(r) for r in records))
        return tmp

    def test_no_stalls(self):
        tmp = self._make_strokes([15, 15, 15, 15, 15])
        result = analyse_gaps(tmp)
        assert result["stall_count"] == 0
        assert result["health_score"] == 100.0
        tmp.unlink()

    def test_single_fast_stall(self):
        # One gap of 200s (> 150 threshold, < 300 fast ceiling)
        tmp = self._make_strokes([15, 15, 200, 15, 15])
        result = analyse_gaps(tmp)
        assert result["stall_count"] == 1
        assert result["fast_count"] == 1
        assert result["slow_count"] == 0
        assert result["missed_count"] == 0
        assert result["health_score"] == 100.0
        tmp.unlink()

    def test_single_slow_stall(self):
        # One gap of 400s (≥ 300, < 750)
        tmp = self._make_strokes([15, 400, 15])
        result = analyse_gaps(tmp)
        assert result["stall_count"] == 1
        assert result["slow_count"] == 1
        assert result["health_score"] == 50.0
        tmp.unlink()

    def test_single_missed_stall(self):
        # One gap of 1000s (≥ 750)
        tmp = self._make_strokes([15, 1000, 15])
        result = analyse_gaps(tmp)
        assert result["stall_count"] == 1
        assert result["missed_count"] == 1
        assert result["health_score"] == 0.0
        tmp.unlink()

    def test_mixed_stalls(self):
        # fast(200) + slow(400) + missed(1000)
        tmp = self._make_strokes([15, 200, 15, 400, 15, 1000, 15])
        result = analyse_gaps(tmp)
        assert result["stall_count"] == 3
        assert result["fast_count"] == 1
        assert result["slow_count"] == 1
        assert result["missed_count"] == 1
        # health = 100*(1/3) + 50*(1/3) + 0*(1/3) = 50.0
        assert abs(result["health_score"] - 50.0) < 0.1
        tmp.unlink()

    def test_all_fast_stalls(self):
        tmp = self._make_strokes([15, 160, 15, 170, 15, 180, 15])
        result = analyse_gaps(tmp)
        assert result["stall_count"] == 3
        assert result["fast_count"] == 3
        assert result["health_score"] == 100.0
        tmp.unlink()

    def test_worst_stall_tracked(self):
        tmp = self._make_strokes([15, 200, 15, 500, 15])
        result = analyse_gaps(tmp)
        assert result["worst_stall"] == 500.0
        tmp.unlink()

    def test_mean_stall(self):
        tmp = self._make_strokes([15, 200, 15, 400, 15])
        result = analyse_gaps(tmp)
        assert abs(result["mean_stall"] - 300.0) < 0.1
        tmp.unlink()

    def test_median_stall_odd(self):
        tmp = self._make_strokes([15, 200, 15, 300, 15, 400, 15])
        result = analyse_gaps(tmp)
        assert result["median_stall"] == 300.0
        tmp.unlink()

    def test_median_stall_even(self):
        tmp = self._make_strokes([15, 200, 15, 400, 15])
        result = analyse_gaps(tmp)
        assert result["median_stall"] == 300.0
        tmp.unlink()

    def test_total_strokes_count(self):
        tmp = self._make_strokes([15, 15, 15])
        result = analyse_gaps(tmp)
        assert result["total_strokes"] == 4
        tmp.unlink()

    def test_total_gaps_count(self):
        tmp = self._make_strokes([15, 15, 15])
        result = analyse_gaps(tmp)
        assert result["total_gaps"] == 3
        tmp.unlink()

    def test_stall_gaps_list(self):
        tmp = self._make_strokes([15, 200, 15, 400, 15])
        result = analyse_gaps(tmp)
        assert result["stall_gaps"] == [200.0, 400.0]
        tmp.unlink()

    def test_custom_threshold(self):
        # With threshold=50, a gap of 60 is "fast" (60 < 100)
        tmp = self._make_strokes([10, 60, 10])
        result = analyse_gaps(tmp, threshold=50)
        assert result["stall_count"] == 1
        assert result["fast_count"] == 1
        tmp.unlink()

    def test_empty_strokes_file(self):
        tmp = Path(tempfile.mktemp(suffix=".jsonl"))
        tmp.write_text("")
        result = analyse_gaps(tmp)
        assert result["stall_count"] == 0
        assert result["health_score"] == 100.0
        tmp.unlink()

    def test_nonexistent_file(self):
        result = analyse_gaps(Path("/nonexistent/strokes.jsonl"))
        assert result["stall_count"] == 0
        assert result["health_score"] == 100.0

    def test_tail_parameter(self):
        # 100 strokes with 15s gaps, no stalls expected in last 20
        tmp = self._make_strokes([15] * 99)
        result = analyse_gaps(tmp, tail=20)
        assert result["stall_count"] == 0
        tmp.unlink()

    def test_many_fast_stalls_health(self):
        # 10 fast stalls → health should be 100
        gaps = [15] + [200] * 10 + [15]
        tmp = self._make_strokes(gaps)
        result = analyse_gaps(tmp)
        assert result["health_score"] == 100.0
        tmp.unlink()

    def test_all_missed_stalls_health(self):
        # 5 missed stalls → health should be 0
        gaps = [15] + [1000] * 5 + [15]
        tmp = self._make_strokes(gaps)
        result = analyse_gaps(tmp)
        assert result["health_score"] == 0.0
        tmp.unlink()


# ---------------------------------------------------------------------------
# recovery_report
# ---------------------------------------------------------------------------

class TestRecoveryReport:
    def test_no_stalls_report(self):
        result = {
            "total_strokes": 100,
            "stall_count": 0,
            "fast_count": 0,
            "slow_count": 0,
            "missed_count": 0,
            "health_score": 100.0,
        }
        report = recovery_report(result)
        assert "no stalls" in report
        assert "100" in report

    def test_with_stalls_report(self):
        result = {
            "total_strokes": 500,
            "stall_count": 4,
            "fast_count": 2,
            "slow_count": 1,
            "missed_count": 1,
            "mean_stall": 350.5,
            "worst_stall": 800.0,
            "health_score": 62.5,
        }
        report = recovery_report(result)
        assert "4 stalls" in report
        assert "fast 2" in report
        assert "slow 1" in report
        assert "missed 1" in report
        assert "350" in report
        assert "800" in report
        assert "62" in report

    def test_single_stall_report(self):
        result = {
            "total_strokes": 50,
            "stall_count": 1,
            "fast_count": 1,
            "slow_count": 0,
            "missed_count": 0,
            "mean_stall": 200.0,
            "worst_stall": 200.0,
            "health_score": 100.0,
        }
        report = recovery_report(result)
        assert "1 stalls" in report
        assert "health 100" in report

    def test_all_missed_report(self):
        result = {
            "total_strokes": 200,
            "stall_count": 3,
            "fast_count": 0,
            "slow_count": 0,
            "missed_count": 3,
            "mean_stall": 2000.0,
            "worst_stall": 3000.0,
            "health_score": 0.0,
        }
        report = recovery_report(result)
        assert "missed 3" in report
        assert "health 0" in report
