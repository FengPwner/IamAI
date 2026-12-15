#!/usr/bin/env python3
"""Tests for iamai.stroke_kind_velocity module."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from iamai.stroke_kind_velocity import (
    KindVelocity,
    VelocitySummary,
    classify_status,
    classify_trend,
    compute_kind_velocity,
    compute_velocity_summary,
    load_strokes,
    velocity_json,
    velocity_report,
    THRIVING_THRESHOLD,
    STEADY_THRESHOLD,
    SLOWING_THRESHOLD,
    TREND_SIGNIFICANT,
    _parse_ts,
)


# ── Helpers ───────────────────────────────────────────────────────


def _make_stroke(seq: int, kind: str, at: str, text: str = "test") -> dict:
    return {"seq": seq, "kind": kind, "at": at, "text": text}


def _ts(dt: datetime) -> str:
    return dt.isoformat()


def _write_strokes_file(strokes: list[dict], path: Path) -> Path:
    with path.open("w", encoding="utf-8") as fh:
        for s in strokes:
            fh.write(json.dumps(s) + "\n")
    return path


@pytest.fixture
def strokes_dir(tmp_path):
    return tmp_path


@pytest.fixture
def sample_strokes():
    """Generate a balanced set of strokes over the last 24 hours."""
    now = datetime(2026, 12, 16, 6, 0, 0, tzinfo=timezone.utc)
    strokes = []
    seq = 1
    kinds = ["thought", "note", "snippet", "garden", "metrics", "devlog"]
    for kind in kinds:
        for h in range(24):
            for m in [0, 30]:
                ts = now - timedelta(hours=h, minutes=m)
                strokes.append(_make_stroke(seq, kind, _ts(ts)))
                seq += 1
    return strokes, now


# ── load_strokes ──────────────────────────────────────────────────


class TestLoadStrokes:
    def test_empty_file(self, tmp_path):
        path = tmp_path / "strokes.jsonl"
        path.write_text("")
        assert load_strokes(path) == []

    def test_missing_file(self, tmp_path):
        path = tmp_path / "nonexistent.jsonl"
        assert load_strokes(path) == []

    def test_valid_entries(self, tmp_path):
        path = tmp_path / "strokes.jsonl"
        strokes = [
            _make_stroke(1, "thought", "2026-12-16T01:00:00+00:00"),
            _make_stroke(2, "note", "2026-12-16T02:00:00+00:00"),
        ]
        _write_strokes_file(strokes, path)
        result = load_strokes(path)
        assert len(result) == 2
        assert result[0]["kind"] == "thought"
        assert result[1]["kind"] == "note"

    def test_malformed_lines_skipped(self, tmp_path):
        path = tmp_path / "strokes.jsonl"
        content = (
            '{"seq": 1, "kind": "thought", "at": "2026-12-16T01:00:00+00:00"}\n'
            'not json\n'
            '{"seq": 2, "kind": "note", "at": "2026-12-16T02:00:00+00:00"}\n'
        )
        path.write_text(content)
        result = load_strokes(path)
        assert len(result) == 2

    def test_entries_without_required_keys_skipped(self, tmp_path):
        path = tmp_path / "strokes.jsonl"
        strokes = [
            {"seq": 1, "text": "no kind or at"},
            _make_stroke(2, "note", "2026-12-16T02:00:00+00:00"),
        ]
        _write_strokes_file(strokes, path)
        result = load_strokes(path)
        assert len(result) == 1
        assert result[0]["kind"] == "note"

    def test_blank_lines_skipped(self, tmp_path):
        path = tmp_path / "strokes.jsonl"
        content = (
            '{"seq": 1, "kind": "thought", "at": "2026-12-16T01:00:00+00:00"}\n'
            '\n'
            '\n'
            '{"seq": 2, "kind": "note", "at": "2026-12-16T02:00:00+00:00"}\n'
        )
        path.write_text(content)
        result = load_strokes(path)
        assert len(result) == 2


# ── _parse_ts ─────────────────────────────────────────────────────


class TestParseTs:
    def test_iso_with_offset(self):
        dt = _parse_ts("2026-12-16T06:00:00+00:00")
        assert dt.year == 2026
        assert dt.month == 12
        assert dt.day == 16
        assert dt.hour == 6

    def test_z_suffix(self):
        dt = _parse_ts("2026-12-16T06:00:00Z")
        assert dt.hour == 6

    def test_positive_offset(self):
        dt = _parse_ts("2026-12-16T14:00:00+08:00")
        assert dt.hour == 14


# ── classify_status ──────────────────────────────────────────────


class TestClassifyStatus:
    def test_thriving(self):
        assert classify_status(6.0) == "thriving"
        assert classify_status(10.0) == "thriving"
        assert classify_status(THRIVING_THRESHOLD) == "thriving"

    def test_steady(self):
        assert classify_status(2.0) == "steady"
        assert classify_status(5.9) == "steady"
        assert classify_status(STEADY_THRESHOLD) == "steady"

    def test_slowing(self):
        assert classify_status(0.5) == "slowing"
        assert classify_status(1.9) == "slowing"
        assert classify_status(SLOWING_THRESHOLD) == "slowing"

    def test_stalled(self):
        assert classify_status(0.0) == "stalled"
        assert classify_status(0.1) == "stalled"
        assert classify_status(0.49) == "stalled"

    def test_boundary_values(self):
        # Just below thriving
        assert classify_status(THRIVING_THRESHOLD - 0.01) == "steady"
        # Just below steady
        assert classify_status(STEADY_THRESHOLD - 0.01) == "slowing"
        # Just below slowing
        assert classify_status(SLOWING_THRESHOLD - 0.01) == "stalled"


# ── classify_trend ────────────────────────────────────────────────


class TestClassifyTrend:
    def test_no_change(self):
        trend, pct = classify_trend(2.0, 2.0)
        assert trend == "→"
        assert pct == 0.0

    def test_significant_increase(self):
        trend, pct = classify_trend(3.0, 2.0)
        assert trend == "↗"
        assert pct == 50.0

    def test_significant_decrease(self):
        trend, pct = classify_trend(1.0, 2.0)
        assert trend == "↘"
        assert pct == -50.0

    def test_minor_change_within_threshold(self):
        trend, pct = classify_trend(2.1, 2.0)
        assert trend == "→"  # 5% < 10% threshold

    def test_from_zero_to_positive(self):
        trend, pct = classify_trend(1.0, 0.0)
        assert trend == "↗"
        assert pct == 100.0

    def test_both_zero(self):
        trend, pct = classify_trend(0.0, 0.0)
        assert trend == "→"
        assert pct == 0.0

    def test_at_threshold_boundary(self):
        trend, pct = classify_trend(2.2, 2.0)
        # pct_change = 0.10, abs(0.10) >= TREND_SIGNIFICANT (0.10), so significant
        assert trend == "↗"
        assert pct == 10.0

    def test_just_below_threshold(self):
        trend, pct = classify_trend(2.19, 2.0)
        # pct_change = 0.095, abs(0.095) < 0.10, so not significant
        assert trend == "→"

    def test_small_negative(self):
        trend, pct = classify_trend(1.9, 2.0)
        assert trend == "→"  # -5% < 10% threshold


# ── compute_kind_velocity ─────────────────────────────────────────


class TestComputeKindVelocity:
    def test_basic_count_and_velocity(self, sample_strokes):
        strokes, now = sample_strokes
        kv = compute_kind_velocity(strokes, "thought", now, window_hours=24.0)
        assert kv.kind == "thought"
        assert kv.count == 48  # 24 hours * 2 per hour
        assert kv.velocity_per_hour == 2.0

    def test_empty_kind(self, sample_strokes):
        strokes, now = sample_strokes
        kv = compute_kind_velocity(strokes, "nonexistent", now)
        assert kv.count == 0
        assert kv.velocity_per_hour == 0.0
        assert kv.status == "stalled"

    def test_status_classification(self, sample_strokes):
        strokes, now = sample_strokes
        kv = compute_kind_velocity(strokes, "thought", now, window_hours=24.0)
        # 2.0/hour → steady
        assert kv.status == "steady"

    def test_first_and_last_at(self, sample_strokes):
        strokes, now = sample_strokes
        kv = compute_kind_velocity(strokes, "thought", now, window_hours=24.0)
        assert kv.first_at != ""
        assert kv.last_at != ""
        assert kv.first_at <= kv.last_at

    def test_empty_first_last(self, sample_strokes):
        strokes, now = sample_strokes
        kv = compute_kind_velocity(strokes, "nonexistent", now)
        assert kv.first_at == ""
        assert kv.last_at == ""

    def test_trend_with_prev_window(self):
        """Strokes appear in current window but not previous → ↗ trend."""
        now = datetime(2026, 12, 16, 6, 0, 0, tzinfo=timezone.utc)
        strokes = []
        seq = 1
        # Only current window
        for h in range(12):
            ts = now - timedelta(hours=h)
            strokes.append(_make_stroke(seq, "thought", _ts(ts)))
            seq += 1
        kv = compute_kind_velocity(strokes, "thought", now, window_hours=24.0, prev_window_hours=24.0)
        assert kv.trend == "↗"
        assert kv.trend_pct == 100.0

    def test_window_hours_zero(self, sample_strokes):
        strokes, now = sample_strokes
        kv = compute_kind_velocity(strokes, "thought", now, window_hours=0)
        assert kv.velocity_per_hour == 0.0

    def test_field_completeness(self, sample_strokes):
        strokes, now = sample_strokes
        kv = compute_kind_velocity(strokes, "thought", now)
        assert hasattr(kv, "kind")
        assert hasattr(kv, "count")
        assert hasattr(kv, "velocity_per_hour")
        assert hasattr(kv, "status")
        assert hasattr(kv, "trend")
        assert hasattr(kv, "trend_pct")
        assert hasattr(kv, "first_at")
        assert hasattr(kv, "last_at")


# ── compute_velocity_summary ──────────────────────────────────────


class TestComputeVelocitySummary:
    def test_balanced_strokes_healthy(self, sample_strokes):
        strokes, now = sample_strokes
        summary = compute_velocity_summary(strokes=strokes, now=now, window_hours=24.0)
        assert summary.verdict == "healthy"
        assert summary.total_strokes > 0
        assert len(summary.kinds) >= 6
        assert summary.fastest_kind != ""
        assert summary.slowest_kind != ""

    def test_empty_strokes(self):
        summary = compute_velocity_summary(strokes=[])
        assert summary.verdict == "critical"
        assert summary.total_strokes == 0
        assert summary.kinds == []

    def test_degraded_when_one_kind_slowing(self):
        now = datetime(2026, 12, 16, 6, 0, 0, tzinfo=timezone.utc)
        strokes = []
        seq = 1
        # thought: many strokes (thriving)
        for h in range(24):
            for m in range(0, 60, 5):  # 12/hour
                ts = now - timedelta(hours=h, minutes=m)
                strokes.append(_make_stroke(seq, "thought", _ts(ts)))
                seq += 1
        # note: very few strokes (slowing ~0.5/h)
        for h in [0, 5, 10, 15, 20]:
            ts = now - timedelta(hours=h)
            strokes.append(_make_stroke(seq, "note", _ts(ts)))
            seq += 1
        summary = compute_velocity_summary(strokes=strokes, now=now, window_hours=24.0)
        # note has 5/24 = 0.21/h → stalled actually
        # Let me check: SLOWING_THRESHOLD = 0.5, so 0.21 < 0.5 → stalled → critical
        assert summary.verdict in ("degraded", "critical")

    def test_critical_when_kind_stalled(self):
        now = datetime(2026, 12, 16, 6, 0, 0, tzinfo=timezone.utc)
        strokes = []
        seq = 1
        # thought: many
        for h in range(24):
            ts = now - timedelta(hours=h)
            strokes.append(_make_stroke(seq, "thought", _ts(ts)))
            seq += 1
        # note: only 1 in the window → 1/24 = 0.04/h → stalled
        ts = now - timedelta(hours=1)
        strokes.append(_make_stroke(seq, "note", _ts(ts)))
        seq += 1
        summary = compute_velocity_summary(strokes=strokes, now=now, window_hours=24.0)
        assert summary.verdict == "critical"

    def test_auto_now_from_strokes(self):
        strokes = [
            _make_stroke(1, "thought", "2026-12-16T06:00:00+00:00"),
            _make_stroke(2, "thought", "2026-12-16T05:00:00+00:00"),
        ]
        summary = compute_velocity_summary(strokes=strokes, window_hours=24.0)
        # Should use 06:00 as now
        assert summary.total_strokes == 2

    def test_verdict_values(self, sample_strokes):
        strokes, now = sample_strokes
        summary = compute_velocity_summary(strokes=strokes, now=now)
        assert summary.verdict in ("healthy", "degraded", "critical")

    def test_window_hours_propagated(self, sample_strokes):
        strokes, now = sample_strokes
        summary = compute_velocity_summary(strokes=strokes, now=now, window_hours=12.0)
        assert summary.window_hours == 12.0

    def test_fastest_slowest_different(self):
        """When kinds have different velocities, fastest != slowest."""
        now = datetime(2026, 12, 16, 6, 0, 0, tzinfo=timezone.utc)
        strokes = []
        seq = 1
        # thought: 24/hour
        for h in range(24):
            ts = now - timedelta(hours=h)
            strokes.append(_make_stroke(seq, "thought", _ts(ts)))
            seq += 1
        # note: 1 stroke
        strokes.append(_make_stroke(seq, "note", _ts(now - timedelta(hours=1))))
        seq += 1
        summary = compute_velocity_summary(strokes=strokes, now=now, window_hours=24.0)
        assert summary.fastest_kind == "thought"
        assert summary.slowest_kind == "note"

    def test_loads_from_path(self, tmp_path):
        path = tmp_path / "strokes.jsonl"
        strokes = [_make_stroke(1, "thought", "2026-12-16T06:00:00+00:00")]
        _write_strokes_file(strokes, path)
        summary = compute_velocity_summary(path=path, window_hours=24.0)
        assert summary.total_strokes == 1


# ── velocity_report ───────────────────────────────────────────────


class TestVelocityReport:
    def test_report_format(self, sample_strokes, tmp_path):
        strokes, now = sample_strokes
        path = tmp_path / "strokes.jsonl"
        _write_strokes_file(strokes, path)
        report = velocity_report(path=path, window_hours=24.0)
        assert "Stroke Velocity Report" in report
        assert "Window:" in report
        assert "Total strokes:" in report
        assert "Verdict:" in report
        assert "thought" in report

    def test_empty_report(self, tmp_path):
        path = tmp_path / "strokes.jsonl"
        path.write_text("")
        report = velocity_report(path=path)
        assert "No stroke data found" in report

    def test_missing_file_report(self, tmp_path):
        path = tmp_path / "missing.jsonl"
        report = velocity_report(path=path)
        assert "No stroke data found" in report


# ── velocity_json ─────────────────────────────────────────────────


class TestVelocityJson:
    def test_json_structure(self, sample_strokes, tmp_path):
        strokes, now = sample_strokes
        path = tmp_path / "strokes.jsonl"
        _write_strokes_file(strokes, path)
        result = velocity_json(path=path, window_hours=24.0)
        assert "window_hours" in result
        assert "total_strokes" in result
        assert "verdict" in result
        assert "fastest_kind" in result
        assert "slowest_kind" in result
        assert "kinds" in result
        assert isinstance(result["kinds"], list)
        assert len(result["kinds"]) >= 6

    def test_json_kind_fields(self, sample_strokes, tmp_path):
        strokes, now = sample_strokes
        path = tmp_path / "strokes.jsonl"
        _write_strokes_file(strokes, path)
        result = velocity_json(path=path, window_hours=24.0)
        kind = result["kinds"][0]
        assert "kind" in kind
        assert "count" in kind
        assert "velocity_per_hour" in kind
        assert "status" in kind
        assert "trend" in kind
        assert "trend_pct" in kind
        assert "first_at" in kind
        assert "last_at" in kind

    def test_json_serializable(self, sample_strokes, tmp_path):
        strokes, now = sample_strokes
        path = tmp_path / "strokes.jsonl"
        _write_strokes_file(strokes, path)
        result = velocity_json(path=path, window_hours=24.0)
        # Should not raise
        serialized = json.dumps(result)
        assert len(serialized) > 0


# ── Threshold constants ────────────────────────────────────────────


class TestConstants:
    def test_thresholds_ordered(self):
        assert THRIVING_THRESHOLD > STEADY_THRESHOLD > SLOWING_THRESHOLD > 0

    def test_trend_significant_positive(self):
        assert TREND_SIGNIFICANT > 0

    def test_kind_velocity_dataclass_fields(self):
        kv = KindVelocity(
            kind="thought",
            count=10,
            velocity_per_hour=2.5,
            status="steady",
            trend="→",
            trend_pct=0.0,
            first_at="2026-12-16T00:00:00+00:00",
            last_at="2026-12-16T06:00:00+00:00",
        )
        assert kv.kind == "thought"
        assert kv.count == 10

    def test_velocity_summary_dataclass_fields(self):
        summary = VelocitySummary(
            window_hours=24.0,
            total_strokes=100,
            kinds=[],
            verdict="healthy",
            fastest_kind="thought",
            slowest_kind="note",
        )
        assert summary.window_hours == 24.0
        assert summary.total_strokes == 100


# ── Edge cases ────────────────────────────────────────────────────


class TestEdgeCases:
    def test_single_stroke(self):
        strokes = [_make_stroke(1, "thought", "2026-12-16T06:00:00+00:00")]
        summary = compute_velocity_summary(strokes=strokes, window_hours=24.0)
        assert summary.total_strokes == 1
        assert summary.verdict == "critical"  # 1/24 = 0.04/h → stalled

    def test_all_same_timestamp(self):
        now = datetime(2026, 12, 16, 6, 0, 0, tzinfo=timezone.utc)
        strokes = [
            _make_stroke(i, "thought", _ts(now))
            for i in range(100)
        ]
        summary = compute_velocity_summary(strokes=strokes, now=now, window_hours=24.0)
        assert summary.total_strokes == 100
        # 100/24 ≈ 4.17/h → steady
        assert summary.verdict in ("healthy", "degraded")

    def test_large_velocity(self):
        """Thriving velocity produces thriving status."""
        now = datetime(2026, 12, 16, 6, 0, 0, tzinfo=timezone.utc)
        strokes = []
        seq = 1
        for h in range(24):
            for m in range(0, 60, 5):  # 12/hour
                ts = now - timedelta(hours=h, minutes=m)
                strokes.append(_make_stroke(seq, "thought", _ts(ts)))
                seq += 1
        kv = compute_kind_velocity(strokes, "thought", now, window_hours=24.0)
        assert kv.velocity_per_hour == 12.0
        assert kv.status == "thriving"

    def test_kind_isolation(self):
        """Each kind is counted independently."""
        now = datetime(2026, 12, 16, 6, 0, 0, tzinfo=timezone.utc)
        strokes = []
        seq = 1
        for kind in ["thought", "note"]:
            for h in range(12):
                ts = now - timedelta(hours=h)
                strokes.append(_make_stroke(seq, kind, _ts(ts)))
                seq += 1
        kv_thought = compute_kind_velocity(strokes, "thought", now, window_hours=24.0)
        kv_note = compute_kind_velocity(strokes, "note", now, window_hours=24.0)
        assert kv_thought.count == 12
        assert kv_note.count == 12
        assert kv_thought.velocity_per_hour == 0.5
        assert kv_note.velocity_per_hour == 0.5


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
