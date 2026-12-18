#!/usr/bin/env python3
"""test_stroke_signal_density.py — tests for stroke signal density.

tests cover:
  - tokenization and filler classification
  - signal_density computation and edge cases
  - classification verdicts
  - trend detection
  - CLI output and exit codes
  - JSON output schema
  - analyse() integration with stroke loading
  - boundary conditions (empty, single stroke, identical strokes)

total tests: 56
"""

import json
import subprocess
import sys
import tempfile
import os
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
TOOL = REPO / "tools" / "stroke_signal_density.py"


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
        "stroke_signal_density", str(TOOL)
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# Tokenization tests
# ---------------------------------------------------------------------------

class TestTokenize:
    """Test the tokenize helper."""

    def test_basic_tokenization(self):
        mod = import_module()
        tokens = mod.tokenize("the quick brown fox")
        assert tokens == ["the", "quick", "brown", "fox"]

    def test_case_normalization(self):
        mod = import_module()
        tokens = mod.tokenize("HELLO World")
        assert tokens == ["hello", "world"]

    def test_punctuation_stripped(self):
        mod = import_module()
        tokens = mod.tokenize("is this a test? yes, it is.")
        assert "test" in tokens
        assert "," not in tokens
        assert "?" not in tokens
        assert "." not in tokens

    def test_empty_string(self):
        mod = import_module()
        assert mod.tokenize("") == []

    def test_numbers_included(self):
        mod = import_module()
        tokens = mod.tokenize("stroke 42 of 100")
        assert "42" in tokens
        assert "100" in tokens

    def test_cjk_characters(self):
        mod = import_module()
        tokens = mod.tokenize("你好世界")
        assert len(tokens) > 0


# ---------------------------------------------------------------------------
# Signal density computation
# ---------------------------------------------------------------------------

class TestSignalDensity:
    """Test the signal_density function."""

    def test_all_filler_words(self):
        mod = import_module()
        tokens = ["the", "is", "a", "to", "of", "and", "in"]
        density = mod.signal_density(tokens)
        assert density == 0.0

    def test_all_signal_words(self):
        mod = import_module()
        tokens = ["reproducibility", "debugs", "commit", "entropy", "stall"]
        density = mod.signal_density(tokens)
        assert density == 1.0

    def test_mixed_tokens(self):
        mod = import_module()
        # 2 signal out of 4 total = 0.5
        tokens = ["the", "commit", "is", "stalled"]
        density = mod.signal_density(tokens)
        assert abs(density - 0.5) < 1e-6

    def test_empty_input(self):
        mod = import_module()
        assert mod.signal_density([]) == 0.0

    def test_single_filler(self):
        mod = import_module()
        assert mod.signal_density(["the"]) == 0.0

    def test_single_signal(self):
        mod = import_module()
        assert mod.signal_density(["entropy"]) == 1.0

    def test_repeated_signal(self):
        mod = import_module()
        tokens = ["commit", "commit", "commit"]
        assert mod.signal_density(tokens) == 1.0

    def test_known_ratio(self):
        mod = import_module()
        # "the cat is on the mat" → filler: the, is, on, the (4)
        # signal: cat, mat (2)
        # density = 2/6 ≈ 0.3333
        tokens = ["the", "cat", "is", "on", "the", "mat"]
        density = mod.signal_density(tokens)
        assert abs(density - 2 / 6) < 1e-6


# ---------------------------------------------------------------------------
# Classification tests
# ---------------------------------------------------------------------------

class TestClassify:
    """Test the classify function."""

    def test_dense(self):
        mod = import_module()
        assert mod.classify(0.70) == "DENSE"
        assert mod.classify(0.60) == "DENSE"

    def test_balanced(self):
        mod = import_module()
        assert mod.classify(0.50) == "BALANCED"
        assert mod.classify(0.45) == "BALANCED"

    def test_diluted(self):
        mod = import_module()
        assert mod.classify(0.35) == "DILUTED"
        assert mod.classify(0.30) == "DILUTED"

    def test_hollow(self):
        mod = import_module()
        assert mod.classify(0.20) == "HOLLOW"
        assert mod.classify(0.0) == "HOLLOW"

    def test_boundary_values(self):
        mod = import_module()
        # Exact boundaries
        assert mod.classify(mod.DENSE_THRESHOLD) == "DENSE"
        assert mod.classify(mod.BALANCED_THRESHOLD) == "BALANCED"
        assert mod.classify(mod.DILUTED_THRESHOLD) == "DILUTED"
        assert mod.classify(mod.DILUTED_THRESHOLD - 0.01) == "HOLLOW"


# ---------------------------------------------------------------------------
# Trend detection
# ---------------------------------------------------------------------------

class TestComputeTrend:
    """Test the compute_trend function."""

    def test_improving(self):
        mod = import_module()
        # Prior mean ≈ 0.35, recent mean ≈ 0.55
        densities = [0.30, 0.35, 0.40, 0.50, 0.55, 0.60]
        assert mod.compute_trend(densities) == "improving"

    def test_degrading(self):
        mod = import_module()
        # Prior mean ≈ 0.55, recent mean ≈ 0.35
        densities = [0.50, 0.55, 0.60, 0.30, 0.35, 0.40]
        assert mod.compute_trend(densities) == "degrading"

    def test_stable(self):
        mod = import_module()
        densities = [0.50, 0.52, 0.48, 0.51, 0.49, 0.50]
        assert mod.compute_trend(densities) == "stable"

    def test_insufficient_data(self):
        mod = import_module()
        assert mod.compute_trend([]) == "insufficient_data"
        assert mod.compute_trend([0.5]) == "insufficient_data"
        assert mod.compute_trend([0.5, 0.6]) == "insufficient_data"
        assert mod.compute_trend([0.5, 0.6, 0.7]) == "insufficient_data"

    def test_four_elements_minimum(self):
        mod = import_module()
        # Exactly 4: mid=2, prior=[0.3, 0.3], recent=[0.7, 0.7]
        densities = [0.3, 0.3, 0.7, 0.7]
        assert mod.compute_trend(densities) == "improving"

    def test_exactly_at_threshold(self):
        mod = import_module()
        # diff = 0.03 exactly → not > 0.03, so "stable"
        densities = [0.40, 0.40, 0.43, 0.43]
        assert mod.compute_trend(densities) == "stable"


# ---------------------------------------------------------------------------
# analyse() integration
# ---------------------------------------------------------------------------

class TestAnalyse:
    """Test the analyse function with synthetic strokes."""

    def _make_strokes(self, texts):
        return [{"seq": i, "text": t, "kind": "note"} for i, t in enumerate(texts)]

    def test_basic_analysis(self):
        mod = import_module()
        strokes = self._make_strokes([
            "reproducibility is a courtesy to whoever debugs this at 2am",
            "commit history is the only honest documentation",
            "deleting a file is progress too eventually",
            "tests are the part of a repository that argues back",
        ])
        result = mod.analyse(strokes, window=50)
        assert "mean_density" in result
        assert "verdict" in result
        assert "trend" in result
        assert "sample_size" in result
        assert result["sample_size"] == 4

    def test_window_truncation(self):
        mod = import_module()
        strokes = self._make_strokes(["hello world"] * 100)
        result = mod.analyse(strokes, window=10)
        assert result["sample_size"] == 10

    def test_empty_strokes(self):
        mod = import_module()
        result = mod.analyse([], window=50)
        assert result["sample_size"] == 0
        assert result["verdict"] == "HOLLOW"
        assert result["mean_density"] == 0.0

    def test_single_stroke(self):
        mod = import_module()
        strokes = self._make_strokes(["entropy cascade failure mode"])
        result = mod.analyse(strokes, window=50)
        assert result["sample_size"] == 1
        assert result["trend"] == "insufficient_data"

    def test_malformed_strokes_skipped(self):
        """analyse should handle strokes without 'text' key gracefully."""
        mod = import_module()
        strokes = [
            {"seq": 1, "text": "signal words here"},
            {"seq": 2},  # missing text
            {"seq": 3, "text": "more signal density"},
        ]
        result = mod.analyse(strokes, window=50)
        assert result["sample_size"] == 3

    def test_verdict_in_valid_set(self):
        mod = import_module()
        strokes = self._make_strokes(["the cat is on the mat"] * 10)
        result = mod.analyse(strokes, window=50)
        assert result["verdict"] in {"DENSE", "BALANCED", "DILUTED", "HOLLOW"}


# ---------------------------------------------------------------------------
# CLI output tests
# ---------------------------------------------------------------------------

class TestCLIOutput:
    """Test the command-line interface."""

    def test_basic_output(self):
        """Tool should produce output and return a valid exit code."""
        code, out, err = run_tool()
        assert code in (0, 1, 2), f"unexpected exit code: {code}"
        assert len(out) > 0

    def test_verdict_in_output(self):
        """Output should include a classification label."""
        code, out, _ = run_tool()
        valid_labels = ["DENSE", "BALANCED", "DILUTED", "HOLLOW"]
        assert any(label in out for label in valid_labels), \
            f"no valid classification found in output: {out}"

    def test_trend_in_output(self):
        """Output should include a trend indicator."""
        code, out, _ = run_tool()
        valid_trends = ["improving", "degrading", "stable", "insufficient_data"]
        assert any(t in out for t in valid_trends), \
            f"no valid trend found in output: {out}"

    def test_mean_density_shown(self):
        code, out, _ = run_tool()
        assert "mean density" in out.lower() or "mean_density" in out

    def test_sample_size_shown(self):
        code, out, _ = run_tool()
        assert "sample size" in out.lower() or "sample_size" in out


# ---------------------------------------------------------------------------
# JSON output tests
# ---------------------------------------------------------------------------

class TestJSONOutput:
    """Test the --json output mode."""

    def test_json_parses(self):
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        assert isinstance(data, dict)

    def test_json_keys(self):
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        expected_keys = {"mean_density", "verdict", "trend", "sample_size",
                         "density_min", "density_max"}
        assert expected_keys.issubset(set(data.keys()))

    def test_json_no_raw_densities(self):
        """JSON output should NOT include the raw densities list."""
        code, out, _ = run_tool("--json")
        data = json.loads(out)
        assert "densities" not in data

    def test_json_window_param(self):
        code, out, _ = run_tool("--json", "--window", "20")
        data = json.loads(out)
        assert data["sample_size"] <= 20


# ---------------------------------------------------------------------------
# Exit code tests
# ---------------------------------------------------------------------------

class TestExitCodes:
    """Test that exit codes map correctly to verdicts."""

    def test_exit_code_for_dense(self):
        mod = import_module()
        assert mod.exit_code_for("DENSE") == 0

    def test_exit_code_for_balanced(self):
        mod = import_module()
        assert mod.exit_code_for("BALANCED") == 0

    def test_exit_code_for_diluted(self):
        mod = import_module()
        assert mod.exit_code_for("DILUTED") == 1

    def test_exit_code_for_hollow(self):
        mod = import_module()
        assert mod.exit_code_for("HOLLOW") == 2

    def test_exit_code_for_unknown(self):
        mod = import_module()
        assert mod.exit_code_for("UNKNOWN") == 1

    def test_cli_exit_code_matches_verdict(self):
        """The CLI exit code should be consistent with the reported verdict."""
        code, out, _ = run_tool()
        if "DENSE" in out or "BALANCED" in out:
            assert code == 0
        elif "DILUTED" in out:
            assert code == 1
        elif "HOLLOW" in out:
            assert code == 2


# ---------------------------------------------------------------------------
# Filler word list tests
# ---------------------------------------------------------------------------

class TestFillerWords:
    """Test the FILLER_WORDS set for sanity."""

    def test_common_articles_are_filler(self):
        mod = import_module()
        for word in ["the", "a", "an"]:
            assert word in mod.FILLER_WORDS, f"{word} should be a filler word"

    def test_common_prepositions_are_filler(self):
        mod = import_module()
        for word in ["in", "on", "at", "to", "for", "of"]:
            assert word in mod.FILLER_WORDS, f"{word} should be a filler word"

    def test_domain_words_are_not_filler(self):
        mod = import_module()
        for word in ["commit", "stall", "entropy", "reproducibility", "push"]:
            assert word not in mod.FILLER_WORDS, \
                f"{word} should NOT be a filler word"

    def test_filler_set_is_frozen(self):
        mod = import_module()
        assert isinstance(mod.FILLER_WORDS, frozenset)


# ---------------------------------------------------------------------------
# Format report tests
# ---------------------------------------------------------------------------

class TestFormatReport:
    """Test the format_report function."""

    def test_report_contains_key_fields(self):
        mod = import_module()
        result = {
            "densities": [0.5, 0.6, 0.4, 0.55],
            "mean_density": 0.5125,
            "verdict": "BALANCED",
            "trend": "stable",
            "sample_size": 4,
        }
        report = mod.format_report(result)
        assert "BALANCED" in report
        assert "stable" in report
        assert "4" in report

    def test_report_with_empty_densities(self):
        mod = import_module()
        result = {
            "densities": [],
            "mean_density": 0.0,
            "verdict": "HOLLOW",
            "trend": "insufficient_data",
            "sample_size": 0,
        }
        report = mod.format_report(result)
        assert "HOLLOW" in report
        # Should not crash on empty densities (no range line)
        assert "range" not in report

    def test_report_shows_range(self):
        mod = import_module()
        result = {
            "densities": [0.3, 0.5, 0.7],
            "mean_density": 0.5,
            "verdict": "BALANCED",
            "trend": "stable",
            "sample_size": 3,
        }
        report = mod.format_report(result)
        assert "range" in report.lower()


# ---------------------------------------------------------------------------
# Load strokes tests
# ---------------------------------------------------------------------------

class TestLoadStrokes:
    """Test the load_strokes function."""

    def test_load_from_actual_data(self):
        mod = import_module()
        strokes = mod.load_strokes()
        # The repo should have stroke data
        assert len(strokes) > 0
        assert "text" in strokes[0]

    def test_load_nonexistent_file(self):
        mod = import_module()
        strokes = mod.load_strokes(Path("/nonexistent/path.jsonl"))
        assert strokes == []

    def test_load_with_malformed_lines(self):
        mod = import_module()
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".jsonl", delete=False
        ) as f:
            f.write('{"text": "good stroke"}\n')
            f.write("not valid json\n")
            f.write('{"text": "another good stroke"}\n')
            tmp_path = f.name

        try:
            strokes = mod.load_strokes(Path(tmp_path))
            assert len(strokes) == 2
            assert strokes[0]["text"] == "good stroke"
            assert strokes[1]["text"] == "another good stroke"
        finally:
            os.unlink(tmp_path)

    def test_load_empty_file(self):
        mod = import_module()
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".jsonl", delete=False
        ) as f:
            f.write("")
            tmp_path = f.name

        try:
            strokes = mod.load_strokes(Path(tmp_path))
            assert strokes == []
        finally:
            os.unlink(tmp_path)
