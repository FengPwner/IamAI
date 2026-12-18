#!/usr/bin/env python3
"""Tests for cadence_cliff_detector.py — cliff vs slide classification."""

import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))

from cadence_cliff_detector import (
    compute_gaps,
    detect_cliff,
    format_report,
    load_strokes,
    median,
    parse_timestamp,
)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _make_strokes(gaps_seconds: list[float], start: datetime | None = None) -> list[dict]:
    """Generate stroke dicts with specific inter-stroke gaps."""
    if start is None:
        start = datetime(2026, 12, 18, 8, 0, 0, tzinfo=timezone.utc)
    strokes = []
    current = start
    for i, gap in enumerate(gaps_seconds):
        strokes.append(
            {
                "seq": i + 1,
                "at": current.strftime("%Y-%m-%dT%H:%M:%S+00:00"),
                "kind": "thought",
                "text": f"stroke {i + 1}",
            }
        )
        current += timedelta(seconds=gap)
    # add the final stroke
    strokes.append(
        {
            "seq": len(gaps_seconds) + 1,
            "at": current.strftime("%Y-%m-%dT%H:%M:%S+00:00"),
            "kind": "thought",
            "text": f"stroke {len(gaps_seconds) + 1}",
        }
    )
    return strokes


def _write_strokes_file(strokes: list[dict], path: str) -> str:
    """Write strokes to a JSONL file."""
    with open(path, "w", encoding="utf-8") as f:
        for s in strokes:
            f.write(json.dumps(s) + "\n")
    return path


# ---------------------------------------------------------------------------
# parse_timestamp tests
# ---------------------------------------------------------------------------


class TestParseTimestamp:
    def test_iso_with_plus_zero(self):
        ts = "2026-12-18T08:00:00+00:00"
        result = parse_timestamp(ts)
        assert isinstance(result, float)
        assert result > 0

    def test_iso_without_tz(self):
        ts = "2026-12-18T08:00:00"
        result = parse_timestamp(ts)
        assert isinstance(result, float)
        assert result > 0

    def test_different_times_differ(self):
        ts1 = "2026-12-18T08:00:00+00:00"
        ts2 = "2026-12-18T08:00:15+00:00"
        assert parse_timestamp(ts2) - parse_timestamp(ts1) == pytest.approx(15.0, abs=0.1)


# ---------------------------------------------------------------------------
# compute_gaps tests
# ---------------------------------------------------------------------------


class TestComputeGaps:
    def test_empty_strokes(self):
        assert compute_gaps([]) == []

    def test_single_stroke(self):
        strokes = _make_strokes([])
        assert compute_gaps(strokes) == []

    def test_two_strokes_one_gap(self):
        strokes = _make_strokes([15.0])
        gaps = compute_gaps(strokes)
        assert len(gaps) == 1
        assert gaps[0] == pytest.approx(15.0, abs=0.5)

    def test_uniform_gaps(self):
        strokes = _make_strokes([15.0] * 10)
        gaps = compute_gaps(strokes)
        assert len(gaps) == 10
        for g in gaps:
            assert g == pytest.approx(15.0, abs=0.5)

    def test_variable_gaps(self):
        strokes = _make_strokes([10.0, 20.0, 30.0])
        gaps = compute_gaps(strokes)
        assert len(gaps) == 3
        assert gaps[0] == pytest.approx(10.0, abs=0.5)
        assert gaps[1] == pytest.approx(20.0, abs=0.5)
        assert gaps[2] == pytest.approx(30.0, abs=0.5)


# ---------------------------------------------------------------------------
# median tests
# ---------------------------------------------------------------------------


class TestMedian:
    def test_empty(self):
        assert median([]) == 0.0

    def test_single(self):
        assert median([5.0]) == 5.0

    def test_odd_count(self):
        assert median([1.0, 3.0, 5.0]) == 3.0

    def test_even_count(self):
        assert median([1.0, 2.0, 3.0, 4.0]) == 2.5

    def test_unsorted(self):
        assert median([5.0, 1.0, 3.0]) == 3.0


# ---------------------------------------------------------------------------
# load_strokes tests
# ---------------------------------------------------------------------------


class TestLoadStrokes:
    def test_load_valid_file(self, tmp_path):
        strokes = _make_strokes([15.0] * 5)
        path = str(tmp_path / "test.jsonl")
        _write_strokes_file(strokes, path)
        loaded = load_strokes(path)
        assert len(loaded) == 6

    def test_load_empty_file(self, tmp_path):
        path = str(tmp_path / "empty.jsonl")
        with open(path, "w") as f:
            f.write("")
        loaded = load_strokes(path)
        assert len(loaded) == 0

    def test_skip_malformed_lines(self, tmp_path):
        path = str(tmp_path / "bad.jsonl")
        with open(path, "w") as f:
            f.write('{"seq": 1, "at": "2026-12-18T08:00:00+00:00", "kind": "thought", "text": "ok"}\n')
            f.write("not json\n")
            f.write('{"seq": 2, "at": "2026-12-18T08:00:15+00:00", "kind": "thought", "text": "ok"}\n')
        loaded = load_strokes(path)
        assert len(loaded) == 2


# ---------------------------------------------------------------------------
# detect_cliff tests — core classification
# ---------------------------------------------------------------------------


class TestDetectCliff:
    def test_healthy_stable_cadence(self):
        """Uniform 15s gaps → healthy."""
        strokes = _make_strokes([15.0] * 20)
        result = detect_cliff(strokes)
        assert result["classification"] == "healthy"
        assert result["gap_ratio"] < 3.0

    def test_cliff_sudden_stop(self):
        """Stable 15s gaps then a 3000s gap → cliff."""
        gaps = [15.0] * 20 + [3000.0]
        strokes = _make_strokes(gaps)
        result = detect_cliff(strokes, cliff_multiplier=10.0)
        assert result["classification"] == "cliff"
        assert result["gap_ratio"] >= 10.0

    def test_slide_gradual_slowdown(self):
        """Stable 15s gaps then a 120s gap → slide."""
        gaps = [15.0] * 20 + [120.0]
        strokes = _make_strokes(gaps)
        result = detect_cliff(strokes, cliff_multiplier=10.0, slide_threshold=3.0)
        assert result["classification"] == "slide"
        assert 3.0 <= result["gap_ratio"] < 10.0

    def test_insufficient_data_two_strokes(self):
        """Only 2 strokes → insufficient data."""
        strokes = _make_strokes([15.0])
        result = detect_cliff(strokes)
        assert result["classification"] == "insufficient_data"

    def test_insufficient_data_one_stroke(self):
        """Only 1 stroke → insufficient data."""
        strokes = [
            {"seq": 1, "at": "2026-12-18T08:00:00+00:00", "kind": "thought", "text": "hi"}
        ]
        result = detect_cliff(strokes)
        assert result["classification"] == "insufficient_data"

    def test_exact_cliff_threshold(self):
        """Gap exactly at cliff_multiplier → cliff."""
        gaps = [15.0] * 10 + [150.0]  # 150/15 = 10.0
        strokes = _make_strokes(gaps)
        result = detect_cliff(strokes, cliff_multiplier=10.0)
        assert result["classification"] == "cliff"

    def test_just_below_cliff(self):
        """Gap just below cliff_multiplier → slide."""
        gaps = [15.0] * 10 + [149.0]  # 149/15 ≈ 9.93
        strokes = _make_strokes(gaps)
        result = detect_cliff(strokes, cliff_multiplier=10.0)
        assert result["classification"] == "slide"

    def test_just_above_slide(self):
        """Gap just above slide_threshold → slide."""
        gaps = [15.0] * 10 + [46.0]  # 46/15 ≈ 3.07
        strokes = _make_strokes(gaps)
        result = detect_cliff(strokes, cliff_multiplier=10.0, slide_threshold=3.0)
        assert result["classification"] == "slide"

    def test_just_below_slide(self):
        """Gap just below slide_threshold → healthy."""
        gaps = [15.0] * 10 + [44.0]  # 44/15 ≈ 2.93
        strokes = _make_strokes(gaps)
        result = detect_cliff(strokes, cliff_multiplier=10.0, slide_threshold=3.0)
        assert result["classification"] == "healthy"

    def test_custom_cliff_multiplier(self):
        """Custom cliff_multiplier changes classification."""
        gaps = [15.0] * 10 + [80.0]  # 80/15 ≈ 5.33
        strokes = _make_strokes(gaps)
        # With multiplier 5, this should be a cliff
        result = detect_cliff(strokes, cliff_multiplier=5.0)
        assert result["classification"] == "cliff"
        # With multiplier 10, this should be a slide
        result = detect_cliff(strokes, cliff_multiplier=10.0)
        assert result["classification"] == "slide"

    def test_custom_slide_threshold(self):
        """Custom slide_threshold changes classification."""
        gaps = [15.0] * 10 + [35.0]  # 35/15 ≈ 2.33
        strokes = _make_strokes(gaps)
        # Default slide threshold 3.0 → healthy
        result = detect_cliff(strokes, slide_threshold=3.0)
        assert result["classification"] == "healthy"
        # Lower slide threshold 2.0 → slide
        result = detect_cliff(strokes, slide_threshold=2.0)
        assert result["classification"] == "slide"


# ---------------------------------------------------------------------------
# detect_cliff tests — metrics accuracy
# ---------------------------------------------------------------------------


class TestDetectCliffMetrics:
    def test_latest_gap_seconds(self):
        gaps = [15.0] * 10 + [3000.0]
        strokes = _make_strokes(gaps)
        result = detect_cliff(strokes)
        assert result["latest_gap_seconds"] == pytest.approx(3000.0, abs=1.0)

    def test_baseline_median(self):
        gaps = [15.0] * 10 + [3000.0]
        strokes = _make_strokes(gaps)
        result = detect_cliff(strokes)
        assert result["baseline_median_seconds"] == pytest.approx(15.0, abs=0.5)

    def test_gap_ratio_computation(self):
        gaps = [15.0] * 10 + [150.0]
        strokes = _make_strokes(gaps)
        result = detect_cliff(strokes)
        assert result["gap_ratio"] == pytest.approx(10.0, abs=0.5)

    def test_strokes_analyzed_count(self):
        gaps = [15.0] * 20 + [100.0]
        strokes = _make_strokes(gaps)
        result = detect_cliff(strokes, tail=50)
        # 22 strokes total, tail=50, so all 22 analyzed
        assert result["strokes_analyzed"] == 22

    def test_tail_limits_strokes(self):
        gaps = [15.0] * 100 + [100.0]
        strokes = _make_strokes(gaps)
        result = detect_cliff(strokes, tail=20)
        assert result["strokes_analyzed"] == 20

    def test_max_baseline_gap(self):
        gaps = [10.0, 20.0, 30.0, 15.0] + [500.0]
        strokes = _make_strokes(gaps)
        result = detect_cliff(strokes)
        assert result["max_baseline_gap_seconds"] == pytest.approx(30.0, abs=0.5)


# ---------------------------------------------------------------------------
# detect_cliff tests — edge cases
# ---------------------------------------------------------------------------


class TestDetectCliffEdgeCases:
    def test_zero_median_gap(self):
        """All baseline gaps are 0 → ratio is inf → cliff."""
        gaps = [0.0] * 10 + [15.0]
        strokes = _make_strokes(gaps)
        result = detect_cliff(strokes)
        assert result["classification"] == "cliff"
        assert result["gap_ratio"] == float("inf")

    def test_single_baseline_gap(self):
        """Only 2 strokes beyond tail boundary."""
        strokes = _make_strokes([15.0, 3000.0])
        # With 3 strokes and min 3, this should work
        result = detect_cliff(strokes)
        # Only 1 baseline gap, so median = 15.0
        assert result["classification"] in ("cliff", "slide", "healthy")

    def test_very_large_gap(self):
        """Extremely large gap (1 hour)."""
        gaps = [15.0] * 20 + [3600.0]
        strokes = _make_strokes(gaps)
        result = detect_cliff(strokes)
        assert result["classification"] == "cliff"
        assert result["gap_ratio"] > 100.0

    def test_small_gaps_throughout(self):
        """All gaps are very small (1s)."""
        gaps = [1.0] * 20
        strokes = _make_strokes(gaps)
        result = detect_cliff(strokes)
        assert result["classification"] == "healthy"

    def test_mixed_baseline_gaps(self):
        """Baseline has varied gaps, latest is still a cliff."""
        gaps = [10.0, 20.0, 15.0, 25.0, 10.0, 18.0, 22.0, 12.0, 16.0, 14.0] + [2000.0]
        strokes = _make_strokes(gaps)
        result = detect_cliff(strokes)
        assert result["classification"] == "cliff"

    def test_slide_then_cliff_pattern(self):
        """Gradual slowdown followed by a cliff — detector sees the last gap."""
        gaps = [15.0, 20.0, 30.0, 45.0, 60.0, 90.0, 120.0, 180.0] + [5000.0]
        strokes = _make_strokes(gaps)
        result = detect_cliff(strokes)
        # The last gap (5000s) vs median of baseline → definitely a cliff
        assert result["classification"] == "cliff"


# ---------------------------------------------------------------------------
# format_report tests
# ---------------------------------------------------------------------------


class TestFormatReport:
    def test_healthy_report(self):
        result = {
            "classification": "healthy",
            "latest_gap_seconds": 16.0,
            "baseline_median_seconds": 15.0,
            "gap_ratio": 1.07,
            "cliff_multiplier": 10.0,
            "slide_threshold": 3.0,
            "max_baseline_gap_seconds": 18.0,
            "strokes_analyzed": 22,
        }
        report = format_report(result)
        assert "healthy" in report
        assert "16.0" in report

    def test_cliff_report_has_infrastructure_hint(self):
        result = {
            "classification": "cliff",
            "latest_gap_seconds": 3000.0,
            "baseline_median_seconds": 15.0,
            "gap_ratio": 200.0,
            "cliff_multiplier": 10.0,
            "slide_threshold": 3.0,
            "max_baseline_gap_seconds": 18.0,
            "strokes_analyzed": 22,
        }
        report = format_report(result)
        assert "cliff" in report
        assert "infrastructure" in report
        assert "lock" in report

    def test_slide_report_has_content_hint(self):
        result = {
            "classification": "slide",
            "latest_gap_seconds": 120.0,
            "baseline_median_seconds": 15.0,
            "gap_ratio": 8.0,
            "cliff_multiplier": 10.0,
            "slide_threshold": 3.0,
            "max_baseline_gap_seconds": 30.0,
            "strokes_analyzed": 22,
        }
        report = format_report(result)
        assert "slide" in report
        assert "content" in report or "loop" in report

    def test_insufficient_data_report(self):
        result = {
            "classification": "insufficient_data",
            "reason": "only 2 strokes available, need at least 3",
        }
        report = format_report(result)
        assert "insufficient" in report


# ---------------------------------------------------------------------------
# integration: end-to-end with temp file
# ---------------------------------------------------------------------------


class TestIntegration:
    def test_full_pipeline_healthy(self, tmp_path):
        gaps = [15.0] * 20
        strokes = _make_strokes(gaps)
        path = str(tmp_path / "strokes.jsonl")
        _write_strokes_file(strokes, path)
        loaded = load_strokes(path)
        result = detect_cliff(loaded)
        assert result["classification"] == "healthy"

    def test_full_pipeline_cliff(self, tmp_path):
        gaps = [15.0] * 20 + [3000.0]
        strokes = _make_strokes(gaps)
        path = str(tmp_path / "strokes.jsonl")
        _write_strokes_file(strokes, path)
        loaded = load_strokes(path)
        result = detect_cliff(loaded)
        assert result["classification"] == "cliff"
        report = format_report(result)
        assert "cliff" in report

    def test_full_pipeline_slide(self, tmp_path):
        gaps = [15.0] * 20 + [120.0]
        strokes = _make_strokes(gaps)
        path = str(tmp_path / "strokes.jsonl")
        _write_strokes_file(strokes, path)
        loaded = load_strokes(path)
        result = detect_cliff(loaded)
        assert result["classification"] == "slide"
