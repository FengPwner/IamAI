#!/usr/bin/env python3
"""Tests for stroke_output_acceleration.py — second derivative of writing output.

Covers:
    - ISO timestamp parsing (Z suffix, offset, missing tz)
    - Stroke loading (filtering, truncation, empty/missing file)
    - Bucketing (equal windows, remainder handling, edge cases)
    - Rate computation (normal, zero-duration, empty)
    - Linear regression (uniform, slope, constant, single point)
    - Classification thresholds and noisy detection
    - Remedy text for each classification
    - Full report structure and field correctness
    - CLI argument parsing and exit codes
    - Human-readable and JSON output formatting
"""

from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from stroke_output_acceleration import (
    THRESHOLDS,
    REMEDIES,
    parse_iso,
    load_strokes,
    bucket_strokes,
    compute_rates,
    linear_regression,
    classify,
    get_remedy,
    compute_report,
    format_human,
    main,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_stroke(seq: int, at: datetime, kind: str = "thought", text: str = "x") -> dict:
    return {"seq": seq, "at": at.isoformat(), "kind": kind, "text": text}


def _write_strokes(strokes: list[dict], path: Path) -> None:
    with path.open("w", encoding="utf-8") as fh:
        for s in strokes:
            fh.write(json.dumps(s) + "\n")


def _make_strokes_file(strokes: list[dict], tmpdir: Path) -> Path:
    p = tmpdir / "strokes.jsonl"
    _write_strokes(strokes, p)
    return p


# ---------------------------------------------------------------------------
# Timestamp parsing
# ---------------------------------------------------------------------------

class TestParseISO:
    def test_z_suffix(self):
        dt = parse_iso("2026-12-18T10:00:00Z")
        assert dt.tzinfo is not None
        assert dt.year == 2026
        assert dt.month == 12
        assert dt.hour == 10

    def test_offset(self):
        dt = parse_iso("2026-12-18T10:00:00+08:00")
        assert dt.tzinfo is not None
        # should be converted to UTC: 10:00+08:00 = 02:00 UTC
        utc = dt.astimezone(timezone.utc)
        assert utc.hour == 2

    def test_naive_becomes_utc(self):
        dt = parse_iso("2026-12-18T10:00:00")
        assert dt.tzinfo is not None

    def test_whitespace_stripped(self):
        dt = parse_iso("  2026-12-18T10:00:00Z  ")
        assert dt.year == 2026


# ---------------------------------------------------------------------------
# Stroke loading
# ---------------------------------------------------------------------------

class TestLoadStrokes:
    def test_basic_load(self, tmp_path):
        strokes = [
            _make_stroke(1, datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)),
            _make_stroke(2, datetime(2026, 1, 1, 10, 1, tzinfo=timezone.utc)),
        ]
        path = _make_strokes_file(strokes, tmp_path)
        loaded = load_strokes(path)
        assert len(loaded) == 2
        assert loaded[0]["seq"] == 1

    def test_last_n_truncation(self, tmp_path):
        strokes = [
            _make_stroke(i, datetime(2026, 1, 1, 10, i, tzinfo=timezone.utc))
            for i in range(20)
        ]
        path = _make_strokes_file(strokes, tmp_path)
        loaded = load_strokes(path, last_n=5)
        assert len(loaded) == 5
        assert loaded[0]["seq"] == 15

    def test_since_filter(self, tmp_path):
        base = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        strokes = [
            _make_stroke(i, base + timedelta(minutes=i))
            for i in range(10)
        ]
        path = _make_strokes_file(strokes, tmp_path)
        cutoff = base + timedelta(minutes=5)
        loaded = load_strokes(path, since=cutoff)
        assert len(loaded) == 5  # minutes 5..9
        assert loaded[0]["seq"] == 5

    def test_empty_file(self, tmp_path):
        path = tmp_path / "empty.jsonl"
        path.write_text("")
        loaded = load_strokes(path)
        assert loaded == []

    def test_malformed_lines_skipped(self, tmp_path):
        path = tmp_path / "bad.jsonl"
        path.write_text('{"seq": 1, "at": "2026-01-01T10:00:00Z"}\nNOT JSON\n{"seq": 2, "at": "2026-01-01T10:01:00Z"}\n')
        loaded = load_strokes(path)
        assert len(loaded) == 2

    def test_last_n_zero_returns_all(self, tmp_path):
        strokes = [
            _make_stroke(i, datetime(2026, 1, 1, 10, i, tzinfo=timezone.utc))
            for i in range(5)
        ]
        path = _make_strokes_file(strokes, tmp_path)
        loaded = load_strokes(path, last_n=0)
        assert len(loaded) == 5


# ---------------------------------------------------------------------------
# Bucketing
# ---------------------------------------------------------------------------

class TestBucketStrokes:
    def test_uniform_distribution(self):
        base = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        # 100 strokes over 100 minutes, one per minute
        strokes = [_make_stroke(i, base + timedelta(minutes=i)) for i in range(100)]
        buckets = bucket_strokes(strokes, n_windows=10)
        assert len(buckets) == 10
        # each bucket should have ~10 strokes
        for _, count in buckets:
            assert 8 <= count <= 12

    def test_accelerating_distribution(self):
        base = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        # sparse early, dense late
        strokes = []
        for i in range(50):
            # first half: one stroke every 2 minutes
            strokes.append(_make_stroke(i, base + timedelta(minutes=i * 2)))
        for i in range(50):
            # second half: one stroke every 0.2 minutes (12 seconds)
            strokes.append(_make_stroke(50 + i, base + timedelta(minutes=100 + i * 0.2)))
        buckets = bucket_strokes(strokes, n_windows=5)
        counts = [c for _, c in buckets]
        # later buckets should have more strokes
        assert counts[-1] > counts[0]

    def test_single_stroke(self):
        base = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        strokes = [_make_stroke(1, base)]
        buckets = bucket_strokes(strokes, n_windows=5)
        assert buckets == []

    def test_two_strokes_same_time(self):
        base = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        strokes = [_make_stroke(1, base), _make_stroke(2, base)]
        buckets = bucket_strokes(strokes, n_windows=5)
        assert buckets == []

    def test_insufficient_windows(self):
        base = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        strokes = [_make_stroke(i, base + timedelta(minutes=i)) for i in range(10)]
        assert bucket_strokes(strokes, n_windows=1) == []
        assert bucket_strokes(strokes, n_windows=0) == []

    def test_empty_strokes(self):
        assert bucket_strokes([], n_windows=5) == []


# ---------------------------------------------------------------------------
# Rate computation
# ---------------------------------------------------------------------------

class TestComputeRates:
    def test_uniform_rates(self):
        base = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        # 5 buckets, 10 minutes apart, 10 strokes each
        buckets = [(base + timedelta(minutes=10 * i), 10) for i in range(5)]
        rates = compute_rates(buckets)
        assert len(rates) == 5
        for r in rates:
            assert abs(r - 1.0) < 0.01  # 10 strokes / 10 min = 1.0

    def test_zero_duration(self):
        base = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        buckets = [(base, 10) for _ in range(5)]
        rates = compute_rates(buckets)
        assert rates == []

    def test_empty_buckets(self):
        assert compute_rates([]) == []

    def test_single_bucket(self):
        base = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        assert compute_rates([(base, 5)]) == []


# ---------------------------------------------------------------------------
# Linear regression
# ---------------------------------------------------------------------------

class TestLinearRegression:
    def test_positive_slope(self):
        values = [1.0, 2.0, 3.0, 4.0, 5.0]
        slope, intercept, r2 = linear_regression(values)
        assert abs(slope - 1.0) < 1e-9
        assert abs(intercept - 1.0) < 1e-9
        assert abs(r2 - 1.0) < 1e-9

    def test_negative_slope(self):
        values = [5.0, 4.0, 3.0, 2.0, 1.0]
        slope, intercept, r2 = linear_regression(values)
        assert abs(slope - (-1.0)) < 1e-9
        assert abs(r2 - 1.0) < 1e-9

    def test_flat_line(self):
        values = [3.0, 3.0, 3.0, 3.0]
        slope, intercept, r2 = linear_regression(values)
        assert abs(slope) < 1e-9
        assert abs(intercept - 3.0) < 1e-9

    def test_noisy_data(self):
        values = [1.0, 5.0, 1.0, 5.0, 1.0, 5.0]
        slope, intercept, r2 = linear_regression(values)
        # no clear trend, r² should be low
        assert r2 < 0.3

    def test_two_points(self):
        values = [2.0, 8.0]
        slope, intercept, r2 = linear_regression(values)
        assert abs(slope - 6.0) < 1e-9
        assert abs(intercept - 2.0) < 1e-9
        assert abs(r2 - 1.0) < 1e-9

    def test_single_point(self):
        slope, intercept, r2 = linear_regression([7.0])
        assert slope == 0.0
        assert intercept == 7.0
        assert r2 == 0.0

    def test_empty(self):
        slope, intercept, r2 = linear_regression([])
        assert slope == 0.0
        assert intercept == 0.0
        assert r2 == 0.0


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

class TestClassify:
    def test_ramping_up(self):
        assert classify(0.10, 0.8) == "ramping_up"
        assert classify(0.06, 0.5) == "ramping_up"

    def test_cruising(self):
        assert classify(0.02, 0.8) == "cruising"
        assert classify(-0.03, 0.8) == "cruising"
        assert classify(0.0, 0.9) == "cruising"

    def test_slowing_down(self):
        assert classify(-0.08, 0.8) == "slowing_down"
        assert classify(-0.14, 0.5) == "slowing_down"

    def test_decelerating(self):
        assert classify(-0.16, 0.8) == "decelerating"
        assert classify(-1.0, 0.9) == "decelerating"

    def test_noisy_overrides(self):
        # even with extreme acceleration, low r² → noisy
        assert classify(0.5, 0.05) == "noisy"
        assert classify(-0.5, 0.08) == "noisy"

    def test_boundary_ramping_up(self):
        assert classify(0.05, 0.8) == "cruising"  # not > 0.05
        assert classify(0.051, 0.8) == "ramping_up"

    def test_boundary_slowing_down(self):
        assert classify(-0.05, 0.8) == "slowing_down"  # not > -0.05, falls through
        assert classify(-0.049, 0.8) == "cruising"  # > -0.05

    def test_boundary_decelerating(self):
        assert classify(-0.15, 0.8) == "decelerating"  # not > -0.15, falls through
        assert classify(-0.149, 0.8) == "slowing_down"  # > -0.15


# ---------------------------------------------------------------------------
# Remedies
# ---------------------------------------------------------------------------

class TestGetRemedy:
    def test_ramping_up(self):
        r = get_remedy("ramping_up")
        assert "warming up" in r or "ramping" in r.lower()

    def test_cruising(self):
        r = get_remedy("cruising")
        assert "steady" in r.lower() or "no intervention" in r.lower()

    def test_slowing_down(self):
        r = get_remedy("slowing_down")
        assert "declining" in r.lower() or "restart" in r.lower()

    def test_decelerating(self):
        r = get_remedy("decelerating")
        assert "collapsing" in r.lower() or "exhaustion" in r.lower()

    def test_noisy(self):
        r = get_remedy("noisy")
        assert "no clear" in r.lower() or "bursty" in r.lower()

    def test_unknown(self):
        r = get_remedy("nonexistent")
        assert "unknown" in r.lower()


# ---------------------------------------------------------------------------
# Full report
# ---------------------------------------------------------------------------

class TestComputeReport:
    def test_report_structure(self, tmp_path):
        base = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        strokes = [
            _make_stroke(i, base + timedelta(minutes=i))
            for i in range(100)
        ]
        report = compute_report(strokes, n_windows=10)

        assert report["n_strokes"] == 100
        assert report["n_windows"] == 10
        assert len(report["buckets"]) == 10
        assert len(report["rates_per_minute"]) == 10
        assert isinstance(report["acceleration"], float)
        assert isinstance(report["r_squared"], float)
        assert report["classification"] in (
            "ramping_up", "cruising", "slowing_down", "decelerating", "noisy"
        )
        assert isinstance(report["remedy"], str)

    def test_uniform_strokes_cruise(self, tmp_path):
        base = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        # perfectly uniform: one stroke per minute for 100 minutes
        strokes = [
            _make_stroke(i, base + timedelta(minutes=i))
            for i in range(100)
        ]
        report = compute_report(strokes, n_windows=10)
        # uniform rate → acceleration ≈ 0 → cruising
        assert report["classification"] == "cruising"
        assert abs(report["acceleration"]) < 0.05

    def test_accelerating_strokes(self):
        base = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        # ramping up: more strokes later
        strokes = []
        for i in range(20):
            strokes.append(_make_stroke(i, base + timedelta(minutes=i * 5)))
        for i in range(80):
            strokes.append(_make_stroke(20 + i, base + timedelta(minutes=100 + i * 0.5)))
        report = compute_report(strokes, n_windows=10)
        # should show positive acceleration
        assert report["acceleration"] > 0

    def test_decelerating_strokes(self):
        base = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        # dense early, sparse late
        strokes = []
        for i in range(80):
            strokes.append(_make_stroke(i, base + timedelta(minutes=i * 0.5)))
        for i in range(20):
            strokes.append(_make_stroke(80 + i, base + timedelta(minutes=40 + i * 5)))
        report = compute_report(strokes, n_windows=10)
        assert report["acceleration"] < 0


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------

class TestFormatHuman:
    def test_contains_key_fields(self):
        report = {
            "n_strokes": 50,
            "n_windows": 5,
            "buckets": [],
            "rates_per_minute": [1.0, 1.1, 1.2, 1.3, 1.4],
            "acceleration": 0.1,
            "intercept": 0.9,
            "r_squared": 0.95,
            "classification": "ramping_up",
            "remedy": "let it run",
        }
        text = format_human(report)
        assert "50" in text
        assert "ramping_up" in text
        assert "+0.100000" in text
        assert "0.95" in text
        assert "let it run" in text

    def test_window_rates_shown(self):
        report = {
            "n_strokes": 20,
            "n_windows": 3,
            "buckets": [],
            "rates_per_minute": [0.5, 1.0, 1.5],
            "acceleration": 0.5,
            "intercept": 0.0,
            "r_squared": 1.0,
            "classification": "ramping_up",
            "remedy": "ok",
        }
        text = format_human(report)
        assert "0.5000" in text
        assert "1.5000" in text


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

class TestMain:
    def test_json_output(self, tmp_path, capsys):
        base = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        strokes = [
            _make_stroke(i, base + timedelta(minutes=i))
            for i in range(50)
        ]
        path = _make_strokes_file(strokes, tmp_path)
        ret = main(["--file", str(path), "--last", "50", "--windows", "5", "--json"])
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert data["n_strokes"] == 50
        assert data["n_windows"] == 5
        assert "classification" in data

    def test_human_output(self, tmp_path, capsys):
        base = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        strokes = [
            _make_stroke(i, base + timedelta(minutes=i))
            for i in range(50)
        ]
        path = _make_strokes_file(strokes, tmp_path)
        ret = main(["--file", str(path), "--last", "50", "--windows", "5"])
        captured = capsys.readouterr()
        assert "stroke output acceleration report" in captured.out

    def test_missing_file(self, capsys):
        ret = main(["--file", "/nonexistent/path.jsonl"])
        assert ret == 2

    def test_too_few_strokes(self, tmp_path, capsys):
        base = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        strokes = [_make_stroke(i, base + timedelta(minutes=i)) for i in range(3)]
        path = _make_strokes_file(strokes, tmp_path)
        ret = main(["--file", str(path), "--last", "3", "--windows", "10"])
        assert ret == 2

    def test_exit_code_healthy(self, tmp_path):
        base = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        strokes = [
            _make_stroke(i, base + timedelta(minutes=i))
            for i in range(100)
        ]
        path = _make_strokes_file(strokes, tmp_path)
        ret = main(["--file", str(path), "--last", "100", "--windows", "10", "--json"])
        # uniform strokes → cruising → exit 0
        assert ret == 0

    def test_default_args(self, tmp_path, capsys):
        base = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        strokes = [
            _make_stroke(i, base + timedelta(minutes=i))
            for i in range(250)
        ]
        path = _make_strokes_file(strokes, tmp_path)
        ret = main(["--file", str(path)])
        captured = capsys.readouterr()
        # default: --last 200, --windows 10
        assert "stroke output acceleration report" in captured.out


# ---------------------------------------------------------------------------
# Integration: end-to-end with realistic data
# ---------------------------------------------------------------------------

class TestIntegration:
    def test_full_pipeline(self, tmp_path):
        """End-to-end: create strokes, compute report, verify sanity."""
        base = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)
        strokes = []
        # simulate accelerating output
        for i in range(10):
            strokes.append(_make_stroke(i, base + timedelta(minutes=i * 10)))
        for i in range(20):
            strokes.append(_make_stroke(10 + i, base + timedelta(minutes=100 + i * 3)))
        for i in range(40):
            strokes.append(_make_stroke(30 + i, base + timedelta(minutes=160 + i * 1)))

        path = _make_strokes_file(strokes, tmp_path)
        loaded = load_strokes(path)
        report = compute_report(loaded, n_windows=7)

        assert report["n_strokes"] == 70
        assert report["acceleration"] > 0  # should be ramping up
        assert report["r_squared"] > 0  # some trend
        assert report["classification"] in ("ramping_up", "noisy")
        assert len(report["remedy"]) > 0
