"""Tests for iamai/zone_attention_drift.py — zone attention drift analysis.

Covers zone extraction, attention vectors, classification, drift
measurement, drift patterns, full reports, and edge cases.

63 tests total.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from iamai.zone_attention_drift import (
    attention_drift,
    attention_report,
    attention_vector,
    classify_attention,
    classify_drift,
    drift_pattern,
    zone_from_path,
)


# ===========================================================================
# zone_from_path — 12 tests
# ===========================================================================

class TestZoneFromPath:
    def test_simple_subdir(self):
        assert zone_from_path("src/main.py") == "src"

    def test_root_file(self):
        assert zone_from_path("README.md") == "."

    def test_nested_subdir(self):
        assert zone_from_path("tests/unit/test_foo.py") == "tests"

    def test_deeply_nested(self):
        assert zone_from_path("a/b/c/d/e.py") == "a"

    def test_data_directory(self):
        assert zone_from_path("data/strokes.jsonl") == "data"

    def test_notes_directory(self):
        assert zone_from_path("notes/history.md") == "notes"

    def test_tools_directory(self):
        assert zone_from_path("tools/writer_loop.py") == "tools"

    def test_iamai_directory(self):
        assert zone_from_path("iamai/__init__.py") == "iamai"

    def test_root_level_config(self):
        assert zone_from_path(".gitignore") == "."

    def test_backslash_windows_path(self):
        assert zone_from_path("src\\main.py") == "src"

    def test_empty_string(self):
        assert zone_from_path("") == "."

    def test_docs_directory(self):
        assert zone_from_path("docs/DEVLOG.md") == "docs"


# ===========================================================================
# attention_vector — 11 tests
# ===========================================================================

class TestAttentionVector:
    def test_single_zone(self):
        vec = attention_vector(["src/a.py", "src/b.py"])
        assert vec == {"src": 1.0}

    def test_two_zones_equal(self):
        vec = attention_vector(["src/a.py", "tests/b.py"])
        assert vec == {"src": 0.5, "tests": 0.5}

    def test_two_zones_unequal(self):
        vec = attention_vector(["src/a.py", "src/b.py", "tests/c.py"])
        assert abs(vec["src"] - 0.6667) < 0.001
        assert abs(vec["tests"] - 0.3333) < 0.001

    def test_three_zones(self):
        vec = attention_vector(["src/a.py", "tests/b.py", "docs/c.md"])
        for zone in ("src", "tests", "docs"):
            assert abs(vec[zone] - 0.3333) < 0.001

    def test_root_files(self):
        vec = attention_vector(["README.md", "LICENSE"])
        assert vec == {".": 1.0}

    def test_mixed_root_and_subdir(self):
        vec = attention_vector(["README.md", "src/a.py"])
        assert vec == {".": 0.5, "src": 0.5}

    def test_empty_input(self):
        assert attention_vector([]) == {}

    def test_explicit_zones_superset(self):
        vec = attention_vector(["src/a.py"], zones=["src", "tests", "docs"])
        assert "tests" in vec
        assert vec["tests"] == 0.0
        assert vec["src"] == 1.0

    def test_explicit_zones_missing(self):
        vec = attention_vector(["src/a.py", "tests/b.py"], zones=["src"])
        # tests not in explicit zones but present in files — still included
        assert "tests" in vec

    def test_sum_to_one(self):
        vec = attention_vector(["src/a.py", "tests/b.py", "docs/c.md", "tools/d.py"])
        assert abs(sum(vec.values()) - 1.0) < 0.01

    def test_large_input(self):
        files = [f"zone{i % 5}/file{i}.py" for i in range(100)]
        vec = attention_vector(files)
        assert len(vec) == 5
        for v in vec.values():
            assert abs(v - 0.2) < 0.01


# ===========================================================================
# classify_attention — 10 tests
# ===========================================================================

class TestClassifyAttention:
    def test_tunnel_vision_high(self):
        assert classify_attention({"src": 0.85, "tests": 0.15}) == "tunnel_vision"

    def test_tunnel_vision_boundary(self):
        assert classify_attention({"src": 0.71}) == "tunnel_vision"

    def test_focused_upper(self):
        assert classify_attention({"src": 0.70, "tests": 0.30}) == "focused"

    def test_focused_lower(self):
        assert classify_attention({"src": 0.50, "tests": 0.50}) == "focused"

    def test_balanced_upper(self):
        assert classify_attention({"src": 0.49, "tests": 0.30, "docs": 0.21}) == "balanced"

    def test_balanced_boundary(self):
        assert classify_attention({"src": 0.30, "a": 0.25, "b": 0.25, "c": 0.20}) == "balanced"

    def test_dispersed(self):
        assert classify_attention({"a": 0.25, "b": 0.25, "c": 0.25, "d": 0.25}) == "dispersed"

    def test_dispersed_low_max(self):
        assert classify_attention({"a": 0.20, "b": 0.20, "c": 0.20, "d": 0.20, "e": 0.20}) == "dispersed"

    def test_empty_vector(self):
        assert classify_attention({}) == "empty"

    def test_single_zone_full(self):
        assert classify_attention({"src": 1.0}) == "tunnel_vision"


# ===========================================================================
# attention_drift — 11 tests
# ===========================================================================

class TestAttentionDrift:
    def test_identical_vectors(self):
        v = {"src": 0.5, "tests": 0.5}
        assert attention_drift(v, v) == 0.0

    def test_completely_disjoint(self):
        assert attention_drift({"src": 1.0}, {"tests": 1.0}) == 1.0

    def test_partial_overlap(self):
        a = {"src": 0.7, "tests": 0.3}
        b = {"src": 0.3, "tests": 0.7}
        d = attention_drift(a, b)
        assert abs(d - 0.4) < 0.001

    def test_new_zone_appears(self):
        a = {"src": 1.0}
        b = {"src": 0.5, "docs": 0.5}
        d = attention_drift(a, b)
        assert abs(d - 0.5) < 0.001

    def test_zone_disappears(self):
        a = {"src": 0.5, "docs": 0.5}
        b = {"src": 1.0}
        d = attention_drift(a, b)
        assert abs(d - 0.5) < 0.001

    def test_both_empty(self):
        assert attention_drift({}, {}) == 0.0

    def test_one_empty(self):
        d = attention_drift({"src": 1.0}, {})
        assert d == 0.5

    def test_symmetry(self):
        a = {"src": 0.6, "tests": 0.4}
        b = {"src": 0.3, "tests": 0.3, "docs": 0.4}
        assert attention_drift(a, b) == attention_drift(b, a)

    def test_small_shift(self):
        a = {"src": 0.5, "tests": 0.5}
        b = {"src": 0.55, "tests": 0.45}
        d = attention_drift(a, b)
        assert d < 0.15

    def test_three_zone_shift(self):
        a = {"src": 0.4, "tests": 0.4, "docs": 0.2}
        b = {"src": 0.2, "tests": 0.4, "docs": 0.4}
        d = attention_drift(a, b)
        assert abs(d - 0.2) < 0.001

    def test_return_type(self):
        d = attention_drift({"src": 0.5, "tests": 0.5}, {"docs": 1.0})
        assert isinstance(d, float)


# ===========================================================================
# classify_drift — 7 tests
# ===========================================================================

class TestClassifyDrift:
    def test_stable_zero(self):
        assert classify_drift(0.0) == "stable"

    def test_stable_low(self):
        assert classify_drift(0.10) == "stable"

    def test_stable_boundary(self):
        assert classify_drift(0.14) == "stable"

    def test_rotating_low(self):
        assert classify_drift(0.15) == "rotating"

    def test_rotating_mid(self):
        assert classify_drift(0.30) == "rotating"

    def test_rotating_high(self):
        assert classify_drift(0.45) == "rotating"

    def test_oscillating(self):
        assert classify_drift(0.46) == "oscillating"


# ===========================================================================
# drift_pattern — 6 tests
# ===========================================================================

class TestDriftPattern:
    def test_empty_sequence(self):
        result = drift_pattern([])
        assert result["label"] == "no_data"

    def test_single_distance(self):
        result = drift_pattern([0.10])
        assert result["label"] == "stable"
        assert result["dominant_ratio"] == 1.0
        assert result["stdev"] == 0.0

    def test_all_stable(self):
        result = drift_pattern([0.05, 0.10, 0.02])
        assert result["label"] == "stable"
        assert result["counts"].get("stable", 0) == 3

    def test_all_rotating(self):
        result = drift_pattern([0.20, 0.30, 0.40])
        assert result["label"] == "rotating"

    def test_mixed_dominant(self):
        result = drift_pattern([0.10, 0.20, 0.10, 0.50])
        assert result["label"] == "stable"
        assert result["dominant_ratio"] == 0.5

    def test_summary_stats(self):
        result = drift_pattern([0.10, 0.20, 0.30])
        assert abs(result["mean"] - 0.2) < 0.001
        assert result["median"] == 0.2
        assert result["stdev"] > 0


# ===========================================================================
# attention_report — 6 tests
# ===========================================================================

class TestAttentionReport:
    def test_empty_input(self):
        report = attention_report([])
        assert report["total_windows"] == 0
        assert report["total_commits"] == 0
        assert report["pattern"]["label"] == "no_data"

    def test_single_window(self):
        commits = [["src/a.py"], ["src/b.py"], ["tests/c.py"]]
        report = attention_report(commits, window_size=3)
        assert report["total_windows"] == 1
        assert report["drifts"] == []
        assert report["total_commits"] == 3

    def test_two_windows_drift(self):
        commits = [
            ["src/a.py", "src/b.py"],   # window 1: all src
            ["tests/c.py", "docs/d.md"], # window 2: tests + docs
        ]
        report = attention_report(commits, window_size=1)
        assert report["total_windows"] == 2
        assert len(report["drifts"]) == 1
        assert report["drifts"][0] > 0

    def test_tunnel_vision_detected(self):
        commits = [
            ["src/a.py", "src/b.py", "src/c.py", "src/d.py", "src/e.py"],
            ["tests/a.py", "tests/b.py", "docs/c.md", "notes/d.md", "tools/e.py"],
        ]
        report = attention_report(commits, window_size=1)
        # Window 0 is all src → tunnel vision
        assert report["tunnel_vision_count"] >= 1
        tunnel_zones = report["tunnel_vision_zones"]
        assert any(tz["zone"] == "src" for tz in tunnel_zones)

    def test_window_size_respected(self):
        commits = [[f"src/{i}.py"] for i in range(10)]
        report = attention_report(commits, window_size=5)
        assert report["total_windows"] == 2

    def test_pattern_label_present(self):
        commits = [
            ["src/a.py"], ["tests/b.py"], ["docs/c.md"],
            ["src/d.py"], ["tests/e.py"], ["docs/f.md"],
        ]
        report = attention_report(commits, window_size=2)
        assert "label" in report["pattern"]
        assert report["total_windows"] == 3
        assert len(report["drifts"]) == 2
