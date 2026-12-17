#!/usr/bin/env python3
"""Tests for stroke_length_decay.py — stroke length decay measurement."""

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import stroke_length_decay as sld


# ---------------------------------------------------------------------------
# compute_lengths
# ---------------------------------------------------------------------------

class TestComputeLengths:
    def test_empty_list(self):
        assert sld.compute_lengths([]) == []

    def test_strokes_with_text(self):
        strokes = [
            {"text": "hello"},
            {"text": "world!"},
            {"text": "a longer sentence here"},
        ]
        assert sld.compute_lengths(strokes) == [5, 6, 22]

    def test_strokes_with_empty_text(self):
        strokes = [{"text": ""}, {"text": "real"}, {"text": ""}]
        assert sld.compute_lengths(strokes) == [4]

    def test_strokes_missing_text_key(self):
        strokes = [{"seq": 1}, {"text": "ok"}, {"seq": 3}]
        assert sld.compute_lengths(strokes) == [2]

    def test_mixed_content(self):
        strokes = [
            {"text": "short"},
            {"text": "x" * 100},
            {"text": ""},
            {"text": "mid length text"},
        ]
        assert sld.compute_lengths(strokes) == [5, 100, 15]


# ---------------------------------------------------------------------------
# analyze_decay
# ---------------------------------------------------------------------------

class TestAnalyzeDecay:
    def test_insufficient_data_empty(self):
        result = sld.analyze_decay([])
        assert result["decay_class"] == "insufficient_data"
        assert result["sample_size"] == 0

    def test_insufficient_data_five(self):
        result = sld.analyze_decay([10, 20, 30, 40, 50])
        assert result["decay_class"] == "insufficient_data"
        assert result["sample_size"] == 5

    def test_stable_lengths(self):
        """All strokes roughly the same length — should be stable."""
        lengths = [100] * 30
        result = sld.analyze_decay(lengths)
        assert result["decay_class"] == "stable"
        assert result["decay_ratio"] == pytest.approx(1.0, abs=0.01)
        assert result["sample_size"] == 30

    def test_decaying_lengths(self):
        """Late strokes are shorter — should be decaying."""
        early = [200] * 10
        mid = [150] * 10
        late = [120] * 10
        result = sld.analyze_decay(early + mid + late)
        assert result["decay_class"] == "decaying"
        assert result["decay_ratio"] < 0.9
        assert result["mean_len_early"] == 200.0
        assert result["mean_len_late"] == 120.0

    def test_growing_lengths(self):
        """Late strokes are longer — should be growing."""
        early = [50] * 10
        mid = [80] * 10
        late = [120] * 10
        result = sld.analyze_decay(early + mid + late)
        assert result["decay_class"] == "growing"
        assert result["decay_ratio"] > 1.1

    def test_collapsing_lengths(self):
        """Late strokes collapse to near-zero — should be collapsing."""
        early = [200] * 10
        mid = [100] * 10
        late = [10] * 10
        result = sld.analyze_decay(early + mid + late)
        assert result["decay_class"] == "collapsing"
        assert result["decay_ratio"] < 0.5

    def test_minimum_six_strokes(self):
        """Exactly 6 strokes should work (2 per third)."""
        lengths = [100, 100, 90, 90, 80, 80]
        result = sld.analyze_decay(lengths)
        assert result["decay_class"] != "insufficient_data"
        assert result["sample_size"] == 6

    def test_early_zero_lengths(self):
        """If early strokes are zero-length, ratio should not crash."""
        lengths = [0, 0, 10, 10, 20, 20]
        result = sld.analyze_decay(lengths)
        # mean_early = 0 → ratio = None → class = unknown
        assert result["decay_class"] == "unknown"

    def test_decay_ratio_precision(self):
        """Ratio should be rounded to 3 decimal places."""
        early = [100] * 4
        mid = [90] * 4
        late = [85] * 4
        result = sld.analyze_decay(early + mid + late)
        ratio_str = str(result["decay_ratio"])
        # Should have at most 3 decimal places
        if "." in ratio_str:
            assert len(ratio_str.split(".")[1]) <= 3


# ---------------------------------------------------------------------------
# load_strokes
# ---------------------------------------------------------------------------

class TestLoadStrokes:
    def test_missing_file(self, tmp_path):
        result = sld.load_strokes(tmp_path / "nonexistent.json")
        assert result == []

    def test_valid_file(self, tmp_path):
        data = {"strokes": [{"text": "a"}, {"text": "b"}]}
        p = tmp_path / "state.json"
        p.write_text(json.dumps(data), encoding="utf-8")
        result = sld.load_strokes(p)
        assert len(result) == 2
        assert result[0]["text"] == "a"

    def test_corrupt_json(self, tmp_path):
        p = tmp_path / "state.json"
        p.write_text("not json at all {{{", encoding="utf-8")
        result = sld.load_strokes(p)
        assert result == []

    def test_no_strokes_key(self, tmp_path):
        data = {"writer": "qwen", "seq": 42}
        p = tmp_path / "state.json"
        p.write_text(json.dumps(data), encoding="utf-8")
        result = sld.load_strokes(p)
        assert result == []


# ---------------------------------------------------------------------------
# Integration: end-to-end with synthetic data
# ---------------------------------------------------------------------------

class TestIntegration:
    def test_full_pipeline_stable(self, tmp_path):
        """Create a state file with stable-length strokes, run full analysis."""
        strokes = [
            {"text": "x" * (95 + (i % 10)), "seq": i, "kind": "thought"}
            for i in range(60)
        ]
        data = {"strokes": strokes}
        p = tmp_path / "writer_state.test.json"
        p.write_text(json.dumps(data), encoding="utf-8")

        loaded = sld.load_strokes(p)
        lengths = sld.compute_lengths(loaded)
        result = sld.analyze_decay(lengths)

        assert result["decay_class"] == "stable"
        assert 0.9 <= result["decay_ratio"] <= 1.1
        assert result["sample_size"] == 60

    def test_full_pipeline_decay(self, tmp_path):
        """Strokes that shrink from 200 to 50 chars."""
        strokes = []
        for i in range(30):
            length = 200 - (i * 5)  # 200, 195, 190, ..., 55
            strokes.append({"text": "x" * length, "seq": i})
        data = {"strokes": strokes}
        p = tmp_path / "state.json"
        p.write_text(json.dumps(data), encoding="utf-8")

        loaded = sld.load_strokes(p)
        lengths = sld.compute_lengths(loaded)
        result = sld.analyze_decay(lengths)

        assert result["decay_class"] in ("decaying", "collapsing")
        assert result["decay_ratio"] < 0.9

    def test_window_truncation(self, tmp_path):
        """Only the last N strokes should be analyzed."""
        # 100 strokes: first 50 are short, last 50 are long
        strokes = []
        for i in range(100):
            length = 50 if i < 50 else 200
            strokes.append({"text": "x" * length, "seq": i})
        data = {"strokes": strokes}
        p = tmp_path / "state.json"
        p.write_text(json.dumps(data), encoding="utf-8")

        loaded = sld.load_strokes(p)
        # Take only last 50
        recent = loaded[-50:]
        lengths = sld.compute_lengths(recent)
        result = sld.analyze_decay(lengths)

        # All lengths are 200 — should be stable
        assert result["decay_class"] == "stable"
