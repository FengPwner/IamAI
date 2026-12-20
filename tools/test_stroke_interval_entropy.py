#!/usr/bin/env python3
"""Tests for stroke_interval_entropy module.

44 tests covering:
- parsing and loading
- interval computation
- binning logic
- Shannon entropy calculation
- normalisation
- classification boundaries
- end-to-end pipeline
- edge cases and error handling
"""

import json
import math
import os
import sys
import tempfile
from pathlib import Path

import pytest

# Ensure the tools directory is importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from tools.stroke_interval_entropy import (
    CLASSIFICATIONS,
    EntropyResult,
    Stroke,
    bin_intervals,
    classify,
    compute_intervals,
    load_strokes,
    measure_entropy,
    normalise_entropy,
    parse_timestamp,
    shannon_entropy,
)


# ── helpers ──────────────────────────────────────────────────────


def _make_stroke(seq: int, at: str, kind: str = "thought", text: str = "") -> Stroke:
    return Stroke(seq=seq, at=at, kind=kind, text=text)


def _write_jsonl(lines: list) -> Path:
    """Write a list of dicts to a temp JSONL file, return path."""
    fd, path = tempfile.mkstemp(suffix=".jsonl")
    with os.fdopen(fd, "w") as f:
        for obj in lines:
            f.write(json.dumps(obj) + "\n")
    return Path(path)


# ── parse_timestamp ──────────────────────────────────────────────


class TestParseTimestamp:
    def test_iso_with_offset(self):
        dt = parse_timestamp("2026-12-20T14:00:00+00:00")
        assert dt.hour == 14

    def test_iso_with_z(self):
        dt = parse_timestamp("2026-12-20T14:00:00Z")
        assert dt.hour == 14

    def test_iso_no_tz(self):
        dt = parse_timestamp("2026-12-20T14:00:00")
        assert dt.hour == 14

    def test_whitespace_stripped(self):
        dt = parse_timestamp("  2026-12-20T14:00:00Z  ")
        assert dt.hour == 14


# ── load_strokes ─────────────────────────────────────────────────


class TestLoadStrokes:
    def test_loads_all(self, tmp_path):
        p = tmp_path / "s.jsonl"
        p.write_text(
            json.dumps({"seq": 1, "at": "2026-01-01T00:00:00Z", "kind": "thought", "text": "a"}) + "\n"
            + json.dumps({"seq": 2, "at": "2026-01-01T00:01:00Z", "kind": "thought", "text": "b"}) + "\n"
        )
        strokes = load_strokes(p)
        assert len(strokes) == 2
        assert strokes[0].seq == 1
        assert strokes[1].text == "b"

    def test_tail_limits(self, tmp_path):
        p = tmp_path / "s.jsonl"
        lines = []
        for i in range(10):
            lines.append(json.dumps({"seq": i, "at": f"2026-01-01T00:{i:02d}:00Z"}))
        p.write_text("\n".join(lines) + "\n")
        strokes = load_strokes(p, tail=3)
        assert len(strokes) == 3
        assert strokes[0].seq == 7

    def test_skips_blank_lines(self, tmp_path):
        p = tmp_path / "s.jsonl"
        p.write_text(
            json.dumps({"seq": 1, "at": "2026-01-01T00:00:00Z"}) + "\n\n\n"
            + json.dumps({"seq": 2, "at": "2026-01-01T00:01:00Z"}) + "\n"
        )
        strokes = load_strokes(p)
        assert len(strokes) == 2

    def test_tail_larger_than_data(self, tmp_path):
        p = tmp_path / "s.jsonl"
        p.write_text(json.dumps({"seq": 1, "at": "2026-01-01T00:00:00Z"}) + "\n")
        strokes = load_strokes(p, tail=100)
        assert len(strokes) == 1


# ── compute_intervals ────────────────────────────────────────────


class TestComputeIntervals:
    def test_basic_intervals(self):
        strokes = [
            _make_stroke(1, "2026-01-01T00:00:00Z"),
            _make_stroke(2, "2026-01-01T00:00:15Z"),
            _make_stroke(3, "2026-01-01T00:00:30Z"),
        ]
        intervals = compute_intervals(strokes)
        assert intervals == [15.0, 15.0]

    def test_single_stroke(self):
        intervals = compute_intervals([_make_stroke(1, "2026-01-01T00:00:00Z")])
        assert intervals == []

    def test_empty(self):
        assert compute_intervals([]) == []

    def test_variable_gaps(self):
        strokes = [
            _make_stroke(1, "2026-01-01T00:00:00Z"),
            _make_stroke(2, "2026-01-01T00:00:10Z"),
            _make_stroke(3, "2026-01-01T00:01:00Z"),
            _make_stroke(4, "2026-01-01T00:01:05Z"),
        ]
        intervals = compute_intervals(strokes)
        assert intervals == [10.0, 50.0, 5.0]

    def test_negative_clamped_to_zero(self):
        """If timestamps go backwards (shouldn't happen), interval is clamped to 0."""
        strokes = [
            _make_stroke(1, "2026-01-01T00:01:00Z"),
            _make_stroke(2, "2026-01-01T00:00:00Z"),
        ]
        intervals = compute_intervals(strokes)
        assert intervals == [0.0]


# ── bin_intervals ────────────────────────────────────────────────


class TestBinIntervals:
    def test_uniform_intervals(self):
        counts, edges = bin_intervals([15.0, 15.0, 15.0], bin_width=60)
        # All fall in bin 0 (0-59s)
        assert counts[0] == 3

    def test_spread_intervals(self):
        counts, edges = bin_intervals([10.0, 70.0, 130.0], bin_width=60)
        assert counts[0] == 1   # 0-59
        assert counts[1] == 1   # 60-119
        assert counts[2] == 1   # 120-179

    def test_empty(self):
        counts, edges = bin_intervals([], bin_width=60)
        assert counts == []
        assert edges == []

    def test_exact_boundary(self):
        counts, edges = bin_intervals([60.0], bin_width=60)
        assert counts[1] == 1   # 60.0 falls in bin 1

    def test_large_interval_fills_high_bin(self):
        """A very large interval should land in a high-index bin."""
        counts, edges = bin_intervals([15.0, 15.0, 15.0, 9999.0], bin_width=60)
        # 9999/60 = 166, so it should be in bin 166 or higher
        high_bins = counts[160:]
        assert sum(high_bins) >= 1


# ── shannon_entropy ──────────────────────────────────────────────


class TestShannonEntropy:
    def test_uniform_distribution(self):
        # 4 bins, all equal → H = log2(4) = 2.0
        h = shannon_entropy([25, 25, 25, 25])
        assert abs(h - 2.0) < 0.001

    def test_single_bin(self):
        # All in one bin → H = 0
        h = shannon_entropy([100])
        assert h == 0.0

    def test_two_equal_bins(self):
        # H = log2(2) = 1.0
        h = shannon_entropy([50, 50])
        assert abs(h - 1.0) < 0.001

    def test_heavily_skewed(self):
        # Almost all in one bin → low entropy
        h = shannon_entropy([997, 1, 1, 1])
        assert h < 0.5

    def test_empty_counts(self):
        h = shannon_entropy([])
        assert h == 0.0

    def test_zeros_ignored(self):
        # Bins with 0 count don't contribute
        h = shannon_entropy([100, 0, 0])
        assert h == 0.0


# ── normalise_entropy ────────────────────────────────────────────


class TestNormaliseEntropy:
    def test_max_entropy(self):
        # raw = log2(4) = 2.0, n_bins = 4 → norm = 1.0
        assert normalise_entropy(2.0, 4) == 1.0

    def test_zero_entropy(self):
        assert normalise_entropy(0.0, 4) == 0.0

    def test_half_entropy(self):
        # raw = 1.0, n_bins = 4 → norm = 1.0 / 2.0 = 0.5
        assert abs(normalise_entropy(1.0, 4) - 0.5) < 0.001

    def test_single_bin(self):
        assert normalise_entropy(0.0, 1) == 0.0

    def test_capped_at_one(self):
        # raw > max possible → clamp to 1.0
        assert normalise_entropy(10.0, 4) == 1.0


# ── classify ─────────────────────────────────────────────────────


class TestClassify:
    def test_steady(self):
        assert classify(0.0) == "STEADY"
        assert classify(0.29) == "STEADY"

    def test_natural(self):
        assert classify(0.30) == "NATURAL"
        assert classify(0.54) == "NATURAL"

    def test_erratic(self):
        assert classify(0.55) == "ERRATIC"
        assert classify(0.74) == "ERRATIC"

    def test_chaotic(self):
        assert classify(0.75) == "CHAOTIC"
        assert classify(1.0) == "CHAOTIC"

    def test_boundary_values(self):
        """Verify exact boundary assignments."""
        assert classify(0.30) == "NATURAL"   # not STEADY
        assert classify(0.55) == "ERRATIC"   # not NATURAL
        assert classify(0.75) == "CHAOTIC"   # not ERRATIC


# ── end-to-end measure_entropy ───────────────────────────────────


class TestMeasureEntropy:
    def _make_strokes_file(self, tmp_path, n, interval_seconds=15):
        """Create a JSONL file with n strokes at fixed interval."""
        from datetime import datetime, timedelta, timezone

        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        lines = []
        for i in range(n):
            t = base + timedelta(seconds=i * interval_seconds)
            lines.append({
                "seq": i + 1,
                "at": t.isoformat(),
                "kind": "thought",
                "text": f"stroke {i + 1}",
            })
        p = tmp_path / "strokes.jsonl"
        p.write_text("\n".join(json.dumps(l) for l in lines) + "\n")
        return p

    def test_steady_writer(self, tmp_path):
        """Fixed 15s intervals → all in one bin → STEADY."""
        p = self._make_strokes_file(tmp_path, 50, interval_seconds=15)
        result = measure_entropy(p, bin_width=60)
        assert result.classification == "STEADY"
        assert result.n_strokes == 50
        assert result.n_intervals == 49

    def test_natural_writer(self, tmp_path):
        """Intervals varying 10-25s → mostly one bin → NATURAL or STEADY."""
        import random
        random.seed(42)
        from datetime import datetime, timedelta, timezone

        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        lines = []
        t = base
        for i in range(100):
            lines.append({"seq": i + 1, "at": t.isoformat(), "kind": "thought", "text": ""})
            t += timedelta(seconds=random.randint(10, 25))
        p = tmp_path / "strokes.jsonl"
        p.write_text("\n".join(json.dumps(l) for l in lines) + "\n")
        result = measure_entropy(p, bin_width=60)
        assert result.classification in ("STEADY", "NATURAL")

    def test_erratic_writer(self, tmp_path):
        """Intervals varying 5-300s → spread across bins → ERRATIC or CHAOTIC."""
        import random
        random.seed(99)
        from datetime import datetime, timedelta, timezone

        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        lines = []
        t = base
        for i in range(200):
            lines.append({"seq": i + 1, "at": t.isoformat(), "kind": "thought", "text": ""})
            t += timedelta(seconds=random.randint(5, 300))
        p = tmp_path / "strokes.jsonl"
        p.write_text("\n".join(json.dumps(l) for l in lines) + "\n")
        result = measure_entropy(p, bin_width=60)
        assert result.classification in ("ERRATIC", "CHAOTIC")

    def test_tail_parameter(self, tmp_path):
        """tail=10 should only use last 10 strokes."""
        p = self._make_strokes_file(tmp_path, 100, interval_seconds=15)
        result = measure_entropy(p, bin_width=60, tail=10)
        assert result.n_strokes == 10
        assert result.n_intervals == 9

    def test_insufficient_strokes(self, tmp_path):
        p = self._make_strokes_file(tmp_path, 2, interval_seconds=15)
        with pytest.raises(ValueError, match="at least 3"):
            measure_entropy(p)

    def test_json_output_structure(self, tmp_path):
        p = self._make_strokes_file(tmp_path, 20, interval_seconds=15)
        result = measure_entropy(p, bin_width=60)
        d = result.__dict__
        required_keys = [
            "n_strokes", "n_intervals", "bin_width", "n_bins",
            "raw_entropy", "max_entropy", "normalised_entropy",
            "classification", "bin_counts", "bin_edges", "sample_window",
        ]
        for k in required_keys:
            assert k in d, f"missing key: {k}"

    def test_sample_window_reflects_tail(self, tmp_path):
        p = self._make_strokes_file(tmp_path, 50, interval_seconds=15)
        result_full = measure_entropy(p, bin_width=60)
        result_tail = measure_entropy(p, bin_width=60, tail=20)
        assert result_full.sample_window == 50
        assert result_tail.sample_window == 20


# ── error handling ───────────────────────────────────────────────


class TestErrorHandling:
    def test_nonexistent_file(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            measure_entropy(tmp_path / "nope.jsonl")

    def test_empty_file(self, tmp_path):
        p = tmp_path / "empty.jsonl"
        p.write_text("")
        with pytest.raises(ValueError, match="at least 3"):
            measure_entropy(p)

    def test_one_stroke(self, tmp_path):
        p = tmp_path / "one.jsonl"
        p.write_text(json.dumps({"seq": 1, "at": "2026-01-01T00:00:00Z"}) + "\n")
        with pytest.raises(ValueError, match="at least 3"):
            measure_entropy(p)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
