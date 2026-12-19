"""Tests for settling_period — 28 tests covering cadence stabilisation measurement.

Covers: interval computation, variance-based settling detection, severity
classification, edge cases (empty/short logs), wall-clock conversion,
heuristic restart detection, JSON output, CLI exit codes.

Written by QwenGo during caretaker visit 904, 2026-12-19.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone, timedelta
from pathlib import Path

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import settling_period as sp


# ── fixtures ──────────────────────────────────────────────────────────────


def _stroke(seq: int, at: datetime, kind: str = "thought") -> dict:
    return {"seq": seq, "at": at.isoformat(), "kind": kind, "text": f"stroke {seq}"}


def _write_strokes(tmp_path: Path, strokes: list[dict]) -> Path:
    p = tmp_path / "strokes.jsonl"
    with open(p, "w") as f:
        for s in strokes:
            f.write(json.dumps(s) + "\n")
    return p


@pytest.fixture
def clean_cadence_strokes():
    """10 strokes at exactly 15-second intervals — instant settling."""
    base = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)
    return [_stroke(i, base + timedelta(seconds=15 * i)) for i in range(10)]


@pytest.fixture
def settling_strokes():
    """Strokes that start erratic then stabilise after 6 intervals."""
    base = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)
    gaps = [45, 5, 60, 3, 30, 2, 15, 15, 15, 15, 14, 16, 15]
    strokes = [_stroke(0, base)]
    t = base
    for i, g in enumerate(gaps):
        t = t + timedelta(seconds=g)
        strokes.append(_stroke(i + 1, t))
    return strokes


@pytest.fixture
def erratic_strokes():
    """All intervals wildly different — never settles."""
    base = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)
    gaps = [100, 5, 200, 3, 500, 1, 60, 300, 10, 400, 2, 150]
    strokes = [_stroke(0, base)]
    t = base
    for i, g in enumerate(gaps):
        t = t + timedelta(seconds=g)
        strokes.append(_stroke(i + 1, t))
    return strokes


# ── compute_intervals ────────────────────────────────────────────────────


class TestComputeIntervals:
    def test_empty(self):
        assert sp.compute_intervals([]) == []

    def test_single_stroke(self):
        s = [_stroke(0, datetime(2026, 1, 1, tzinfo=timezone.utc))]
        assert sp.compute_intervals(s) == []

    def test_uniform_15s(self, clean_cadence_strokes):
        intervals = sp.compute_intervals(clean_cadence_strokes)
        assert len(intervals) == 9
        assert all(v == 15.0 for v in intervals)

    def test_variable_gaps(self, settling_strokes):
        intervals = sp.compute_intervals(settling_strokes)
        assert len(intervals) == 13
        assert intervals[0] == 45.0
        assert intervals[1] == 5.0

    def test_malformed_timestamp_skipped(self):
        strokes = [
            {"seq": 0, "at": "not-a-date", "kind": "thought"},
            {"seq": 1, "at": "2026-01-01T00:00:15+00:00", "kind": "thought"},
            {"seq": 2, "at": "2026-01-01T00:00:30+00:00", "kind": "thought"},
        ]
        intervals = sp.compute_intervals(strokes)
        # only the gap between seq 1 and 2 is computable
        assert len(intervals) == 1
        assert intervals[0] == 15.0


# ── find_settling_point ──────────────────────────────────────────────────


class TestFindSettlingPoint:
    def test_uniform_intervals(self):
        intervals = [15.0] * 10
        idx = sp.find_settling_point(intervals, window=5, threshold=1.0)
        assert idx == 5  # first window of 5 all have 0 variance

    def test_never_settles(self, erratic_strokes):
        intervals = sp.compute_intervals(erratic_strokes)
        idx = sp.find_settling_point(intervals, window=5, threshold=10.0)
        assert idx is None

    def test_eventually_settles(self, settling_strokes):
        intervals = sp.compute_intervals(settling_strokes)
        idx = sp.find_settling_point(intervals, window=5, threshold=10.0)
        assert idx is not None
        assert idx >= 5  # at least 5 intervals needed

    def test_too_few_intervals(self):
        assert sp.find_settling_point([15.0, 15.0], window=5) is None

    def test_empty_intervals(self):
        assert sp.find_settling_point([], window=5) is None

    def test_window_1(self):
        # variance of a single element is 0
        idx = sp.find_settling_point([100, 5, 200], window=1, threshold=0.1)
        assert idx == 1

    def test_threshold_boundary(self):
        # sample variance of [15, 15, 15, 15, 16] = 0.2
        intervals = [15, 15, 15, 15, 16]
        # threshold 0.2 should NOT settle (0.2 < 0.2 is False)
        idx = sp.find_settling_point(intervals, window=5, threshold=0.2)
        assert idx is None
        # threshold 0.25 should settle (0.2 < 0.25)
        idx = sp.find_settling_point(intervals, window=5, threshold=0.25)
        assert idx == 5


# ── classify ─────────────────────────────────────────────────────────────


class TestClassify:
    def test_fast(self):
        assert sp.classify(0) == "FAST"
        assert sp.classify(15) == "FAST"
        assert sp.classify(30) == "FAST"

    def test_normal(self):
        assert sp.classify(31) == "NORMAL"
        assert sp.classify(120) == "NORMAL"

    def test_slow(self):
        assert sp.classify(121) == "SLOW"
        assert sp.classify(300) == "SLOW"

    def test_struggling(self):
        assert sp.classify(301) == "STRUGGLING"
        assert sp.classify(9999) == "STRUGGLING"

    def test_unsettled(self):
        assert sp.classify(None) == "UNSETTLED"


# ── settling_seconds_from_intervals ──────────────────────────────────────


class TestSettlingSeconds:
    def test_none(self):
        assert sp.settling_seconds_from_intervals([15, 15], None) is None

    def test_zero(self):
        assert sp.settling_seconds_from_intervals([15, 15], 0) == 0.0

    def test_sum(self):
        intervals = [15, 15, 15, 20, 10]
        assert sp.settling_seconds_from_intervals(intervals, 3) == 45.0

    def test_full_list(self):
        intervals = [10, 20, 30]
        assert sp.settling_seconds_from_intervals(intervals, 3) == 60.0


# ── _guess_last_restart ──────────────────────────────────────────────────


class TestGuessLastRestart:
    def test_big_gap_detected(self):
        base = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)
        strokes = [
            _stroke(0, base),
            _stroke(1, base + timedelta(seconds=15)),
            _stroke(2, base + timedelta(seconds=30)),
            # big gap: 5 minutes
            _stroke(3, base + timedelta(seconds=330)),
            _stroke(4, base + timedelta(seconds=345)),
            _stroke(5, base + timedelta(seconds=360)),
        ]
        result = sp._guess_last_restart(strokes, gap_threshold=60)
        assert result == base + timedelta(seconds=330)

    def test_no_big_gap_uses_first(self):
        base = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)
        strokes = [
            _stroke(0, base),
            _stroke(1, base + timedelta(seconds=15)),
            _stroke(2, base + timedelta(seconds=30)),
        ]
        result = sp._guess_last_restart(strokes, gap_threshold=60)
        assert result == base

    def test_empty_strokes(self):
        result = sp._guess_last_restart([])
        assert isinstance(result, datetime)

    def test_multiple_gaps_picks_last(self):
        base = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)
        strokes = [
            _stroke(0, base),
            # first big gap
            _stroke(1, base + timedelta(seconds=300)),
            _stroke(2, base + timedelta(seconds=315)),
            # second big gap
            _stroke(3, base + timedelta(seconds=900)),
            _stroke(4, base + timedelta(seconds=915)),
        ]
        result = sp._guess_last_restart(strokes, gap_threshold=60)
        assert result == base + timedelta(seconds=900)


# ── measure (integration) ────────────────────────────────────────────────


class TestMeasure:
    def test_clean_cadence(self, tmp_path, clean_cadence_strokes):
        p = _write_strokes(tmp_path, clean_cadence_strokes)
        since = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)
        # default window=5 → 5 intervals × 15s = 75s → NORMAL
        result = sp.measure(since=since, strokes_path=p)
        assert result["severity"] == "NORMAL"
        assert result["total_strokes"] == 10
        assert result["settling_seconds"] == 75.0

    def test_clean_cadence_small_window_is_fast(self, tmp_path, clean_cadence_strokes):
        """With window=2, 2 intervals × 15s = 30s → FAST."""
        p = _write_strokes(tmp_path, clean_cadence_strokes)
        since = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)
        result = sp.measure(since=since, strokes_path=p, window=2)
        assert result["severity"] == "FAST"
        assert result["settling_seconds"] == 30.0

    def test_erratic(self, tmp_path, erratic_strokes):
        p = _write_strokes(tmp_path, erratic_strokes)
        since = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)
        result = sp.measure(since=since, strokes_path=p, threshold=10.0)
        assert result["severity"] == "UNSETTLED"

    def test_settling_eventually(self, tmp_path, settling_strokes):
        p = _write_strokes(tmp_path, settling_strokes)
        since = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)
        result = sp.measure(since=since, strokes_path=p, threshold=10.0)
        assert result["severity"] in ("FAST", "NORMAL", "SLOW", "STRUGGLING")
        assert result["settling_index"] is not None

    def test_no_strokes_file(self, tmp_path):
        p = tmp_path / "nonexistent.jsonl"
        result = sp.measure(strokes_path=p)
        assert result["severity"] == "UNSETTLED"
        assert result["total_strokes"] == 0


# ── CLI ──────────────────────────────────────────────────────────────────


class TestCLI:
    def test_json_output(self, tmp_path, clean_cadence_strokes, capsys):
        p = _write_strokes(tmp_path, clean_cadence_strokes)
        rc = sp.main([
            "--json",
            "--strokes", str(p),
            "--since", "2026-12-19T10:00:00+00:00",
        ])
        assert rc == 0
        out = capsys.readouterr().out
        data = json.loads(out)
        assert "severity" in data
        # 5 intervals × 15s = 75s → NORMAL
        assert data["severity"] == "NORMAL"

    def test_human_output(self, tmp_path, clean_cadence_strokes, capsys):
        p = _write_strokes(tmp_path, clean_cadence_strokes)
        rc = sp.main([
            "--strokes", str(p),
            "--since", "2026-12-19T10:00:00+00:00",
        ])
        assert rc == 0
        out = capsys.readouterr().out
        assert "NORMAL" in out

    def test_exit_code_unsettled(self, tmp_path, erratic_strokes):
        p = _write_strokes(tmp_path, erratic_strokes)
        rc = sp.main([
            "--strokes", str(p),
            "--since", "2026-12-19T10:00:00+00:00",
        ])
        assert rc == 2
