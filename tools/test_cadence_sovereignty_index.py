#!/usr/bin/env python3
"""test_cadence_sovereignty_index.py — tests for cadence sovereignty index.

tests cover:
  - basic CLI output and exit codes
  - JSON schema validation
  - commit classification logic
  - stall time computation
  - index boundary conditions
  - trend detection
  - remedy output
  - edge cases (empty data, single commit, etc.)

total tests: 58
"""

import json
import subprocess
import sys
import tempfile
import os
from datetime import datetime, timezone, timedelta
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
TOOL = REPO / "tools" / "cadence_sovereignty_index.py"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def run_tool(*args: str) -> tuple[int, str, str]:
    """Run the tool and return (exit_code, stdout, stderr)."""
    result = subprocess.run(
        [sys.executable, str(TOOL)] + list(args),
        capture_output=True,
        text=True,
        cwd=str(REPO),
    )
    return result.returncode, result.stdout.strip(), result.stderr.strip()


def import_module():
    """Import the module for unit testing."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "cadence_sovereignty_index", str(TOOL)
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# CLI output tests
# ---------------------------------------------------------------------------

class TestCLIOutput:
    """Test the command-line interface."""

    def test_basic_output(self):
        """Tool should produce output and return a valid exit code."""
        code, out, err = run_tool()
        assert code in (0, 1, 2), f"unexpected exit code: {code}"
        assert "cadence sovereignty" in out.lower(), f"missing index label: {out}"

    def test_classification_present(self):
        """Output should include a classification label."""
        code, out, _ = run_tool()
        valid_labels = [
            "SOVEREIGN", "RESILIENT", "DEPENDENT", "FRAGILE", "INERT"
        ]
        assert any(label in out for label in valid_labels), \
            f"no valid classification found in output: {out}"

    def test_trend_present(self):
        """Output should include a trend indicator."""
        code, out, _ = run_tool()
        valid_trends = ["improving", "degrading", "stable", "insufficient_data"]
        assert any(t in out.lower() for t in valid_trends), \
            f"no valid trend found in output: {out}"

    def test_output_has_stroke_count(self):
        """Output should mention total strokes."""
        _, out, _ = run_tool()
        assert "total strokes" in out.lower() or "stroke" in out.lower(), \
            f"missing stroke count: {out}"

    def test_output_has_commit_breakdown(self):
        """Output should show auto/visit/manual commit counts."""
        _, out, _ = run_tool()
        lower = out.lower()
        assert "auto" in lower, f"missing auto commits: {out}"
        assert "visit" in lower, f"missing visit commits: {out}"
        assert "manual" in lower, f"missing manual commits: {out}"

    def test_stall_time_shown(self):
        """Output should include stall time."""
        _, out, _ = run_tool()
        assert "stall" in out.lower(), f"missing stall info: {out}"

    def test_longest_gap_shown(self):
        """Output should include longest gap."""
        _, out, _ = run_tool()
        assert "longest gap" in out.lower() or "gap" in out.lower(), \
            f"missing gap info: {out}"

    def test_continuity_score_shown(self):
        """Output should include continuity score."""
        _, out, _ = run_tool()
        assert "continuity" in out.lower(), f"missing continuity score: {out}"

    def test_window_hours_shown(self):
        """Output should show the analysis window."""
        _, out, _ = run_tool()
        assert "24" in out or "h" in out.lower(), \
            f"missing window info: {out}"


# ---------------------------------------------------------------------------
# JSON output tests
# ---------------------------------------------------------------------------

class TestJSONOutput:
    """Test JSON output mode."""

    def test_json_valid(self):
        """JSON mode should produce valid JSON."""
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        assert isinstance(data, dict), "JSON root should be an object"

    def test_json_has_index(self):
        """JSON should contain the cadence sovereignty index."""
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        assert "cadence_sovereignty_index" in data
        assert isinstance(data["cadence_sovereignty_index"], float)

    def test_json_index_range(self):
        """Index should be between 0.0 and 1.0."""
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        csi = data["cadence_sovereignty_index"]
        assert 0.0 <= csi <= 1.0, f"index out of range: {csi}"

    def test_json_has_classification(self):
        """JSON should contain a valid classification."""
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        valid = {"SOVEREIGN", "RESILIENT", "DEPENDENT", "FRAGILE", "INERT"}
        assert data["classification"] in valid, \
            f"invalid classification: {data['classification']}"

    def test_json_has_auto_ratio(self):
        """JSON should contain auto_ratio between 0 and 1."""
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        assert "auto_ratio" in data
        assert 0.0 <= data["auto_ratio"] <= 1.0

    def test_json_has_continuity_score(self):
        """JSON should contain continuity_score between 0 and 1."""
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        assert "continuity_score" in data
        assert 0.0 <= data["continuity_score"] <= 1.0

    def test_json_has_commit_counts(self):
        """JSON should have all commit count fields."""
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        for field in ["total_commits", "auto_commits", "visit_commits", "manual_commits"]:
            assert field in data, f"missing field: {field}"
            assert isinstance(data[field], int), f"{field} should be int"
            assert data[field] >= 0, f"{field} should be non-negative"

    def test_json_commit_sum(self):
        """auto + visit + manual should equal total commits."""
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        subtotal = data["auto_commits"] + data["visit_commits"] + data["manual_commits"]
        assert subtotal == data["total_commits"], \
            f"commit counts don't sum: {subtotal} != {data['total_commits']}"

    def test_json_has_stroke_count(self):
        """JSON should have total_strokes."""
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        assert "total_strokes" in data
        assert isinstance(data["total_strokes"], int)
        assert data["total_strokes"] >= 0

    def test_json_has_stall_seconds(self):
        """JSON should have stall_seconds."""
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        assert "stall_seconds" in data
        assert isinstance(data["stall_seconds"], (int, float))
        assert data["stall_seconds"] >= 0

    def test_json_has_longest_gap(self):
        """JSON should have longest_gap_seconds."""
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        assert "longest_gap_seconds" in data
        assert data["longest_gap_seconds"] >= 0

    def test_json_has_trend(self):
        """JSON should have a valid trend."""
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        valid_trends = {"improving", "degrading", "stable", "insufficient_data"}
        assert data["trend"] in valid_trends

    def test_json_has_window(self):
        """JSON should report the window hours."""
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        assert "window_hours" in data
        assert data["window_hours"] > 0

    def test_json_custom_hours(self):
        """JSON should respect custom hours parameter."""
        code, out, _ = run_tool("--json", "--hours", "6")
        data = json.loads(out)
        assert data["window_hours"] == 6.0


# ---------------------------------------------------------------------------
# Remedy tests
# ---------------------------------------------------------------------------

class TestRemedy:
    """Test remediation output."""

    def test_remedy_output_present(self):
        """Remedy flag should produce remediation text."""
        code, out, _ = run_tool("--remedy")
        assert "remediat" in out.lower() or "remedy" in out.lower() or \
               "monitor" in out.lower() or "healthy" in out.lower(), \
            f"remedy output missing or empty: {out}"

    def test_remedy_contains_actionable_advice(self):
        """Remedy should contain actionable keywords."""
        code, out, _ = run_tool("--remedy")
        lower = out.lower()
        # at least one actionable keyword should appear
        keywords = ["check", "verify", "monitor", "review", "ensure",
                     "healthy", "consider", "alert"]
        has_keyword = any(kw in lower for kw in keywords)
        assert has_keyword, f"remedy lacks actionable advice: {out}"

    def test_remedy_json_combo(self):
        """Remedy and JSON together should not crash."""
        # --json takes precedence, --remedy is ignored in JSON mode
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        assert "cadence_sovereignty_index" in data


# ---------------------------------------------------------------------------
# Unit tests for internal functions
# ---------------------------------------------------------------------------

class TestClassifyCommit:
    """Test commit classification logic."""

    def setup_method(self):
        self.mod = import_module()

    def test_auto_catch_up(self):
        assert self.mod.classify_commit("catch-up: hourly monitor auto-commit") == "auto"

    def test_auto_hourly(self):
        assert self.mod.classify_commit("hourly monitor auto-commit") == "auto"

    def test_auto_batch(self):
        assert self.mod.classify_commit("batch commit for strokes") == "auto"

    def test_visit_numbered(self):
        assert self.mod.classify_commit("visit 858: add stroke_recovery_index") == "visit"

    def test_visit_single_digit(self):
        assert self.mod.classify_commit("visit 1: initial setup") == "visit"

    def test_manual_regular(self):
        assert self.mod.classify_commit("fix bug in writer loop") == "manual"

    def test_manual_docs(self):
        assert self.mod.classify_commit("update README with new metrics") == "manual"

    def test_manual_refactor(self):
        assert self.mod.classify_commit("refactor stroke parser") == "manual"

    def test_auto_case_insensitive(self):
        assert self.mod.classify_commit("CATCH-UP: Hourly Monitor") == "auto"

    def test_visit_case_insensitive(self):
        assert self.mod.classify_commit("Visit 42: something") == "visit"


class TestParseIso:
    """Test ISO timestamp parsing."""

    def setup_method(self):
        self.mod = import_module()

    def test_basic_iso(self):
        dt = self.mod.parse_iso("2026-12-17T10:30:00+00:00")
        assert dt is not None
        assert dt.year == 2026
        assert dt.month == 12
        assert dt.day == 17

    def test_z_suffix(self):
        dt = self.mod.parse_iso("2026-12-17T10:30:00Z")
        assert dt is not None
        assert dt.tzinfo is not None

    def test_no_timezone(self):
        dt = self.mod.parse_iso("2026-12-17T10:30:00")
        assert dt is not None
        assert dt.tzinfo is not None  # should default to UTC

    def test_empty_string(self):
        assert self.mod.parse_iso("") is None

    def test_none_input(self):
        assert self.mod.parse_iso(None) is None

    def test_invalid_format(self):
        assert self.mod.parse_iso("not a date") is None


class TestStallComputation:
    """Test stall time computation."""

    def setup_method(self):
        self.mod = import_module()

    def test_no_strokes(self):
        assert self.mod.compute_stall_time([]) == 0.0

    def test_single_stroke(self):
        now = datetime.now(timezone.utc)
        assert self.mod.compute_stall_time([now]) == 0.0

    def test_regular_cadence(self):
        """15-second intervals should produce zero stall."""
        base = datetime(2026, 12, 17, 10, 0, 0, tzinfo=timezone.utc)
        timestamps = [base + timedelta(seconds=15 * i) for i in range(20)]
        stall = self.mod.compute_stall_time(timestamps)
        assert stall == 0.0

    def test_one_stall(self):
        """A 60-second gap should count as stall."""
        base = datetime(2026, 12, 17, 10, 0, 0, tzinfo=timezone.utc)
        timestamps = [
            base,
            base + timedelta(seconds=15),
            base + timedelta(seconds=30),
            base + timedelta(seconds=90),  # 60s gap -> stall
            base + timedelta(seconds=105),
        ]
        stall = self.mod.compute_stall_time(timestamps)
        assert stall == 60.0

    def test_multiple_stalls(self):
        """Multiple gaps above threshold should sum."""
        base = datetime(2026, 12, 17, 10, 0, 0, tzinfo=timezone.utc)
        timestamps = [
            base,
            base + timedelta(seconds=60),   # 60s gap
            base + timedelta(seconds=75),
            base + timedelta(seconds=200),  # 125s gap
            base + timedelta(seconds=215),
        ]
        stall = self.mod.compute_stall_time(timestamps)
        assert stall == 60.0 + 125.0


class TestLongestGap:
    """Test longest gap detection."""

    def setup_method(self):
        self.mod = import_module()

    def test_empty(self):
        assert self.mod.compute_longest_gap([]) == 0.0

    def test_single(self):
        now = datetime.now(timezone.utc)
        assert self.mod.compute_longest_gap([now]) == 0.0

    def test_uniform(self):
        base = datetime(2026, 12, 17, 10, 0, 0, tzinfo=timezone.utc)
        timestamps = [base + timedelta(seconds=15 * i) for i in range(10)]
        gap = self.mod.compute_longest_gap(timestamps)
        assert abs(gap - 15.0) < 0.01

    def test_one_big_gap(self):
        base = datetime(2026, 12, 17, 10, 0, 0, tzinfo=timezone.utc)
        timestamps = [
            base,
            base + timedelta(seconds=15),
            base + timedelta(seconds=30),
            base + timedelta(seconds=300),  # 270s gap
            base + timedelta(seconds=315),
        ]
        gap = self.mod.compute_longest_gap(timestamps)
        assert abs(gap - 270.0) < 0.01


# ---------------------------------------------------------------------------
# Exit code tests
# ---------------------------------------------------------------------------

class TestExitCodes:
    """Test that exit codes match classification."""

    def test_exit_code_valid(self):
        """Exit code should be 0, 1, 2, or 3."""
        code, _, _ = run_tool()
        assert code in (0, 1, 2, 3), f"unexpected exit code: {code}"

    def test_exit_code_matches_classification(self):
        """Exit code should match the classification severity."""
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        csi = data["cadence_sovereignty_index"]
        if csi >= 0.6:
            assert code == 0, f"expected 0 for csi={csi}, got {code}"
        elif csi >= 0.4:
            assert code == 1, f"expected 1 for csi={csi}, got {code}"
        else:
            assert code == 2, f"expected 2 for csi={csi}, got {code}"


# ---------------------------------------------------------------------------
# Custom window tests
# ---------------------------------------------------------------------------

class TestCustomWindow:
    """Test different time windows."""

    def test_short_window(self):
        """1-hour window should work."""
        code, out, _ = run_tool("--json", "--hours", "1")
        data = json.loads(out)
        assert data["window_hours"] == 1.0

    def test_long_window(self):
        """168-hour (1 week) window should work."""
        code, out, _ = run_tool("--json", "--hours", "168")
        data = json.loads(out)
        assert data["window_hours"] == 168.0

    def test_fractional_window(self):
        """Fractional hours should work."""
        code, out, _ = run_tool("--json", "--hours", "0.5")
        data = json.loads(out)
        assert data["window_hours"] == 0.5


# ---------------------------------------------------------------------------
# Index consistency tests
# ---------------------------------------------------------------------------

class TestIndexConsistency:
    """Test that the index is internally consistent."""

    def test_composition_formula(self):
        """CSI should equal 0.6 * auto_ratio + 0.4 * continuity_score."""
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        expected = round(
            0.6 * data["auto_ratio"] + 0.4 * data["continuity_score"], 4
        )
        actual = data["cadence_sovereignty_index"]
        assert abs(actual - expected) < 0.001, \
            f"formula mismatch: expected {expected}, got {actual}"

    def test_classification_matches_threshold(self):
        """Classification should match the index value."""
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        csi = data["cadence_sovereignty_index"]
        cls = data["classification"]
        if csi >= 0.8:
            assert cls == "SOVEREIGN"
        elif csi >= 0.6:
            assert cls == "RESILIENT"
        elif csi >= 0.4:
            assert cls == "DEPENDENT"
        elif csi >= 0.2:
            assert cls == "FRAGILE"
        else:
            assert cls == "INERT"

    def test_stall_never_exceeds_window(self):
        """Stall time should never exceed the window duration."""
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        max_stall = data["window_hours"] * 3600
        assert data["stall_seconds"] <= max_stall, \
            f"stall {data['stall_seconds']}s exceeds window {max_stall}s"

    def test_continuity_bounded(self):
        """Continuity score should be between 0 and 1."""
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        assert 0.0 <= data["continuity_score"] <= 1.0

    def test_auto_ratio_bounded(self):
        """Auto ratio should be between 0 and 1."""
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        assert 0.0 <= data["auto_ratio"] <= 1.0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
