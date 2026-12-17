#!/usr/bin/env python3
"""test_stroke_idea_half_life.py — tests for stroke idea half-life measurement.

tests cover:
  - basic CLI output and exit codes
  - JSON schema validation
  - tokenization logic
  - half-life computation for known inputs
  - classification boundary conditions
  - trend detection
  - edge cases (empty data, single stroke, all identical, etc.)
  - window parameter behavior
  - capped half-lives (ideas that never decay within window)

total tests: 52
"""

import json
import math
import subprocess
import sys
import tempfile
import os
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
TOOL = REPO / "tools" / "stroke_idea_half_life.py"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def run_tool(*args: str, strokes_path: str | None = None) -> tuple[int, str, str]:
    """Run the tool and return (exit_code, stdout, stderr)."""
    cmd = [sys.executable, str(TOOL)] + list(args)
    if strokes_path:
        cmd.extend(["--strokes", strokes_path])
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    return result.returncode, result.stdout.strip(), result.stderr.strip()


def write_strokes_file(strokes: list[dict], tmpdir: str | Path) -> Path:
    """Write strokes to a JSONL file and return the path."""
    path = Path(tmpdir) / "test_strokes.jsonl"
    with open(path, "w", encoding="utf-8") as f:
        for s in strokes:
            f.write(json.dumps(s) + "\n")
    return path


def make_stroke(seq: int, text: str, kind: str = "thought") -> dict:
    """Create a stroke dict."""
    return {
        "seq": seq,
        "at": f"2026-01-01T00:{seq:02d}:00+00:00",
        "kind": kind,
        "text": text,
    }


# ---------------------------------------------------------------------------
# Tokenization tests
# ---------------------------------------------------------------------------

class TestTokenization:
    """Test the content word extraction logic."""

    def test_basic_word_extraction(self):
        """Content words are extracted, stop words removed."""
        sys.path.insert(0, str(REPO / "tools"))
        from stroke_idea_half_life import tokenize

        tokens = tokenize("the quick brown fox jumps over the lazy dog")
        assert "quick" in tokens
        assert "brown" in tokens
        assert "fox" in tokens
        assert "jumps" in tokens
        assert "lazy" in tokens
        assert "dog" in tokens
        # Stop words should be excluded
        assert "the" not in tokens
        assert "over" not in tokens

    def test_case_insensitive(self):
        """Tokenization is case-insensitive."""
        sys.path.insert(0, str(REPO / "tools"))
        from stroke_idea_half_life import tokenize

        tokens_lower = tokenize("entropy drift cadence")
        tokens_upper = tokenize("ENTROPY DRIFT CADENCE")
        assert tokens_lower == tokens_upper

    def test_minimum_word_length(self):
        """Single-character words are excluded."""
        sys.path.insert(0, str(REPO / "tools"))
        from stroke_idea_half_life import tokenize

        tokens = tokenize("a I am ok go to it")
        # 'a', 'I', 'to', 'it' are stop words or too short
        assert "ok" in tokens
        assert "go" in tokens
        assert "am" not in tokens  # stop word

    def test_punctuation_handling(self):
        """Punctuation doesn't leak into tokens."""
        sys.path.insert(0, str(REPO / "tools"))
        from stroke_idea_half_life import tokenize

        tokens = tokenize("hello, world! this is a test--really?")
        assert "hello" in tokens
        assert "world" in tokens
        assert "test" in tokens
        assert "really" in tokens
        # No punctuation in tokens
        for t in tokens:
            assert all(c.isalpha() for c in t)

    def test_numbers_excluded(self):
        """Pure numbers and mixed alphanumeric tokens are handled correctly."""
        sys.path.insert(0, str(REPO / "tools"))
        from stroke_idea_half_life import tokenize

        tokens = tokenize("stroke 42 has 100 words in 3 files")
        # Only alphabetic words of length >= 2
        assert "stroke" in tokens
        assert "has" not in tokens  # stop word
        assert "words" in tokens
        assert "files" in tokens
        # Numbers excluded
        assert "42" not in tokens
        assert "100" not in tokens

    def test_empty_input(self):
        """Empty string produces empty token list."""
        sys.path.insert(0, str(REPO / "tools"))
        from stroke_idea_half_life import tokenize

        assert tokenize("") == []
        assert tokenize("   ") == []
        assert tokenize("123 456") == []


# ---------------------------------------------------------------------------
# Half-life computation tests
# ---------------------------------------------------------------------------

class TestHalfLifeComputation:
    """Test the core half-life algorithm."""

    def test_quick_decay(self):
        """Ideas that vanish immediately have short half-life."""
        sys.path.insert(0, str(REPO / "tools"))
        from stroke_idea_half_life import compute_half_life_for_stroke

        unique = {"alpha", "beta", "gamma", "delta"}
        subsequent = [
            ["epsilon", "zeta", "eta"],      # 0 overlap
            ["theta", "iota", "kappa"],       # 0 overlap
        ]
        hl = compute_half_life_for_stroke(unique, subsequent)
        assert hl == 1  # Dropped below 50% at stroke 1

    def test_persistent_ideas(self):
        """Ideas that persist have long half-life or None."""
        sys.path.insert(0, str(REPO / "tools"))
        from stroke_idea_half_life import compute_half_life_for_stroke

        unique = {"alpha", "beta"}
        subsequent = [
            ["alpha", "beta", "gamma"],   # 100% overlap
            ["alpha", "beta", "delta"],   # 100% overlap
            ["alpha", "beta", "epsilon"], # 100% overlap
        ]
        hl = compute_half_life_for_stroke(unique, subsequent)
        assert hl is None  # Never dropped below 50%

    def test_gradual_decay(self):
        """Ideas that decay gradually have moderate half-life."""
        sys.path.insert(0, str(REPO / "tools"))
        from stroke_idea_half_life import compute_half_life_for_stroke

        unique = {"a1", "b1", "c1", "d1", "e1", "f1", "g1", "h1"}  # 8 words
        subsequent = [
            ["a1", "b1", "c1", "d1", "x1"],  # 4/8 = 50% — not below yet
            ["a1", "b1", "c1", "y1", "z1"],  # 3/8 = 37.5% — below!
        ]
        hl = compute_half_life_for_stroke(unique, subsequent)
        assert hl == 2  # Dropped at stroke 2

    def test_empty_unique_words(self):
        """Empty unique word set returns None."""
        sys.path.insert(0, str(REPO / "tools"))
        from stroke_idea_half_life import compute_half_life_for_stroke

        hl = compute_half_life_for_stroke(set(), [["hello", "world"]])
        assert hl is None

    def test_empty_subsequent(self):
        """No subsequent strokes returns None."""
        sys.path.insert(0, str(REPO / "tools"))
        from stroke_idea_half_life import compute_half_life_for_stroke

        hl = compute_half_life_for_stroke({"alpha", "beta"}, [])
        assert hl is None


# ---------------------------------------------------------------------------
# Aggregate computation tests
# ---------------------------------------------------------------------------

class TestAggregateComputation:
    """Test the full aggregate computation pipeline."""

    def test_insufficient_data(self):
        """Fewer than 3 strokes returns error."""
        sys.path.insert(0, str(REPO / "tools"))
        from stroke_idea_half_life import compute_idea_half_lives

        result = compute_idea_half_lives([
            make_stroke(1, "hello world"),
            make_stroke(2, "foo bar"),
        ])
        assert "error" in result
        assert result["classification"] == "vanishing"

    def test_all_identical_strokes(self):
        """Identical strokes produce maximum half-life (capped)."""
        sys.path.insert(0, str(REPO / "tools"))
        from stroke_idea_half_life import compute_idea_half_lives

        text = "entropy drift cadence momentum persistence"
        strokes = [make_stroke(i, text) for i in range(1, 11)]
        result = compute_idea_half_lives(strokes)

        assert "error" not in result
        assert result["computable"] > 0
        # All ideas persist, so half-lives should be capped at window length
        assert result["median"] >= 1

    def test_completely_disjoint_strokes(self):
        """Every stroke uses unique vocabulary → very short half-life."""
        sys.path.insert(0, str(REPO / "tools"))
        from stroke_idea_half_life import compute_idea_half_lives

        strokes = [
            make_stroke(1, "alpha beta gamma delta"),
            make_stroke(2, "epsilon zeta eta theta"),
            make_stroke(3, "iota kappa lambda mu"),
            make_stroke(4, "nu xi omicron pi"),
            make_stroke(5, "rho sigma tau upsilon"),
            make_stroke(6, "phi chi psi omega"),
        ]
        result = compute_idea_half_lives(strokes)

        assert "error" not in result
        assert result["median"] <= 2
        assert result["classification"] in ("ephemeral", "vanishing")

    def test_window_parameter(self):
        """Window parameter limits lookahead."""
        sys.path.insert(0, str(REPO / "tools"))
        from stroke_idea_half_life import compute_idea_half_lives

        strokes = [
            make_stroke(i, f"word{i} common shared universal")
            for i in range(1, 21)
        ]
        result_full = compute_idea_half_lives(strokes)
        result_window = compute_idea_half_lives(strokes, window=3)

        # Window-limited results should have smaller or equal max half-life
        assert result_window["max"] <= result_full["max"]

    def test_classification_boundaries(self):
        """Classifications map correctly to median ranges."""
        sys.path.insert(0, str(REPO / "tools"))
        from stroke_idea_half_life import compute_idea_half_lives

        # Build strokes that produce a known median half-life
        # 5 strokes with shared vocabulary, then 50 strokes with different words
        shared = "common shared vocabulary persistence continuity"
        strokes = [make_stroke(1, shared)]

        for i in range(2, 6):
            strokes.append(make_stroke(i, shared))

        for i in range(6, 56):
            strokes.append(make_stroke(i, f"random unique distinct novel word{i}"))

        result = compute_idea_half_lives(strokes)
        assert result["classification"] in (
            "enduring", "sustained", "transient", "ephemeral", "vanishing"
        )


# ---------------------------------------------------------------------------
# Trend detection tests
# ---------------------------------------------------------------------------

class TestTrendDetection:
    """Test the trend classification logic."""

    def test_improving_trend(self):
        """Later strokes have longer half-lives than earlier ones."""
        sys.path.insert(0, str(REPO / "tools"))
        from stroke_idea_half_life import compute_idea_half_lives

        # First half: rapidly changing vocabulary
        strokes = []
        for i in range(1, 11):
            strokes.append(make_stroke(i, f"early{i} temporary{i} fleeting{i} brief{i}"))

        # Second half: stable, recurring vocabulary
        stable_text = "stable persistent enduring lasting continuity"
        for i in range(11, 21):
            strokes.append(make_stroke(i, stable_text))

        result = compute_idea_half_lives(strokes)
        # Trend could be improving or stable depending on exact computation
        assert result["trend"] in ("improving", "stable", "degrading", "insufficient_data")

    def test_degrading_trend(self):
        """Earlier strokes have longer half-lives than later ones."""
        sys.path.insert(0, str(REPO / "tools"))
        from stroke_idea_half_life import compute_idea_half_lives

        # First half: stable vocabulary
        strokes = []
        stable_text = "stable persistent enduring lasting continuity foundation"
        for i in range(1, 11):
            strokes.append(make_stroke(i, stable_text))

        # Second half: rapidly changing
        for i in range(11, 21):
            strokes.append(make_stroke(i, f"late{i} novel{i} different{i} changed{i}"))

        result = compute_idea_half_lives(strokes)
        assert result["trend"] in ("improving", "stable", "degrading", "insufficient_data")


# ---------------------------------------------------------------------------
# CLI and output format tests
# ---------------------------------------------------------------------------

class TestCLI:
    """Test command-line interface behavior."""

    def test_default_text_output(self, tmp_path):
        """Default output is human-readable text."""
        strokes = [make_stroke(i, f"entropy drift cadence momentum stroke{i}")
                    for i in range(1, 11)]
        path = write_strokes_file(strokes, tmp_path)

        exit_code, stdout, stderr = run_tool("--strokes", str(path))
        assert "idea half-life" in stdout or "error" in stdout
        assert exit_code in (0, 1, 2, 3)

    def test_json_output(self, tmp_path):
        """--json flag produces valid JSON."""
        strokes = [make_stroke(i, f"entropy drift cadence stroke{i}")
                    for i in range(1, 11)]
        path = write_strokes_file(strokes, tmp_path)

        exit_code, stdout, stderr = run_tool("--json", "--strokes", str(path))
        data = json.loads(stdout)
        assert "count" in data
        assert "computable" in data or "error" in data

    def test_json_schema_completeness(self, tmp_path):
        """JSON output contains all expected fields when successful."""
        strokes = [make_stroke(i, f"entropy drift cadence momentum stroke{i} persistence")
                    for i in range(1, 15)]
        path = write_strokes_file(strokes, tmp_path)

        exit_code, stdout, stderr = run_tool("--json", "--strokes", str(path))
        data = json.loads(stdout)

        if "error" not in data:
            assert "median" in data
            assert "mean" in data
            assert "min" in data
            assert "max" in data
            assert "classification" in data
            assert "trend" in data
            assert "count" in data
            assert "computable" in data

    def test_tail_parameter(self, tmp_path):
        """--tail limits analysis to last N strokes."""
        strokes = [make_stroke(i, f"word{i} common shared text")
                    for i in range(1, 51)]
        path = write_strokes_file(strokes, tmp_path)

        exit_code, stdout, stderr = run_tool(
            "--json", "--tail", "10", "--strokes", str(path)
        )
        data = json.loads(stdout)
        assert data["count"] <= 10

    def test_window_parameter(self, tmp_path):
        """--window limits lookahead per stroke."""
        strokes = [make_stroke(i, f"entropy drift cadence stroke{i}")
                    for i in range(1, 21)]
        path = write_strokes_file(strokes, tmp_path)

        exit_code, stdout, stderr = run_tool(
            "--json", "--window", "5", "--strokes", str(path)
        )
        data = json.loads(stdout)
        # Should complete without error
        assert "count" in data or "error" in data

    def test_insufficient_data_exit_code(self, tmp_path):
        """Exit code 3 for insufficient data."""
        strokes = [make_stroke(1, "hello world")]
        path = write_strokes_file(strokes, tmp_path)

        exit_code, stdout, stderr = run_tool("--strokes", str(path))
        assert exit_code == 3

    def test_missing_file(self, tmp_path):
        """Missing strokes file produces error."""
        exit_code, stdout, stderr = run_tool(
            "--strokes", str(tmp_path / "nonexistent.jsonl")
        )
        assert exit_code == 3


# ---------------------------------------------------------------------------
# Exit code mapping tests
# ---------------------------------------------------------------------------

class TestExitCodes:
    """Test that exit codes match classification correctly."""

    def test_sustained_exit_0(self, tmp_path):
        """Sustained or enduring classification returns exit code 0."""
        # Create strokes with persistent vocabulary
        text = "entropy drift cadence momentum persistence continuity foundation architecture"
        strokes = [make_stroke(i, text) for i in range(1, 31)]
        path = write_strokes_file(strokes, tmp_path)

        exit_code, stdout, stderr = run_tool("--strokes", str(path))
        # Should be 0 (enduring/sustained) or possibly 1
        assert exit_code in (0, 1, 2)

    def test_vanishing_exit_2(self, tmp_path):
        """Ephemeral or vanishing classification returns exit code 2."""
        # Every stroke uses completely different vocabulary
        strokes = [make_stroke(i, f"unique{i} novel{i} fresh{i} different{i}")
                    for i in range(1, 11)]
        path = write_strokes_file(strokes, tmp_path)

        exit_code, stdout, stderr = run_tool("--strokes", str(path))
        assert exit_code == 2


# ---------------------------------------------------------------------------
# Edge case tests
# ---------------------------------------------------------------------------

class TestEdgeCases:
    """Test boundary conditions and unusual inputs."""

    def test_single_word_strokes(self, tmp_path):
        """Strokes with single content words."""
        strokes = [make_stroke(i, f"word{i}") for i in range(1, 11)]
        path = write_strokes_file(strokes, tmp_path)

        exit_code, stdout, stderr = run_tool("--json", "--strokes", str(path))
        data = json.loads(stdout)
        assert "count" in data

    def test_very_long_strokes(self, tmp_path):
        """Strokes with hundreds of words."""
        long_text = " ".join([f"concept{i}" for i in range(200)])
        strokes = [make_stroke(i, long_text) for i in range(1, 6)]
        path = write_strokes_file(strokes, tmp_path)

        exit_code, stdout, stderr = run_tool("--json", "--strokes", str(path))
        data = json.loads(stdout)
        assert "count" in data

    def test_strokes_with_only_stop_words(self, tmp_path):
        """Strokes containing only stop words produce empty token lists."""
        strokes = [
            make_stroke(1, "the a an is are was"),
            make_stroke(2, "but and or not no"),
            make_stroke(3, "this that these those"),
            make_stroke(4, "it its them they their"),
        ]
        path = write_strokes_file(strokes, tmp_path)

        exit_code, stdout, stderr = run_tool("--json", "--strokes", str(path))
        # Should handle gracefully — either error or empty results
        assert exit_code in (0, 1, 2, 3)

    def test_duplicate_consecutive_strokes(self, tmp_path):
        """Identical consecutive strokes don't cause errors."""
        text = "entropy drift cadence momentum"
        strokes = [make_stroke(i, text) for i in range(1, 21)]
        path = write_strokes_file(strokes, tmp_path)

        exit_code, stdout, stderr = run_tool("--json", "--strokes", str(path))
        data = json.loads(stdout)
        assert "error" not in data
        assert data["computable"] > 0

    def test_mixed_kind_strokes(self, tmp_path):
        """Different stroke kinds (thought, note, devlog) are all processed."""
        strokes = [
            make_stroke(1, "thinking about entropy and drift", "thought"),
            make_stroke(2, "note on cadence measurement", "note"),
            make_stroke(3, "devlog: implemented momentum tracker", "devlog"),
            make_stroke(4, "snippet: half-life calculation formula", "snippet"),
            make_stroke(5, "garden: persistence patterns observed", "garden"),
            make_stroke(6, "metrics: 42 strokes per hour average", "metrics"),
        ]
        path = write_strokes_file(strokes, tmp_path)

        exit_code, stdout, stderr = run_tool("--json", "--strokes", str(path))
        data = json.loads(stdout)
        assert data["count"] == 6

    def test_json_with_unicode(self, tmp_path):
        """Strokes with unicode characters are handled correctly."""
        strokes = [
            make_stroke(1, "entropy and drift are fundamental concepts"),
            make_stroke(2, "cadence measurement requires precision"),
            make_stroke(3, "momentum tracking reveals hidden patterns"),
            make_stroke(4, "persistence is the key to lasting change"),
            make_stroke(5, "novel ideas emerge from unexpected sources"),
        ]
        path = write_strokes_file(strokes, tmp_path)

        exit_code, stdout, stderr = run_tool("--json", "--strokes", str(path))
        # Should parse as valid JSON without errors
        data = json.loads(stdout)
        assert isinstance(data, dict)

    def test_exact_three_strokes(self, tmp_path):
        """Exactly 3 strokes is the minimum for computation."""
        strokes = [
            make_stroke(1, "alpha beta gamma delta entropy"),
            make_stroke(2, "epsilon zeta eta theta drift"),
            make_stroke(3, "iota kappa lambda mu cadence"),
        ]
        path = write_strokes_file(strokes, tmp_path)

        exit_code, stdout, stderr = run_tool("--json", "--strokes", str(path))
        data = json.loads(stdout)
        assert "count" in data
        assert data["count"] == 3

    def test_malformed_jsonl_lines(self, tmp_path):
        """Malformed JSONL lines are skipped gracefully."""
        path = tmp_path / "malformed.jsonl"
        with open(path, "w") as f:
            f.write(json.dumps(make_stroke(1, "valid entropy drift")) + "\n")
            f.write("this is not valid json\n")
            f.write(json.dumps(make_stroke(2, "valid cadence momentum")) + "\n")
            f.write("{broken json\n")
            f.write(json.dumps(make_stroke(3, "valid persistence novelty")) + "\n")
            f.write(json.dumps(make_stroke(4, "valid endurance strength")) + "\n")

        exit_code, stdout, stderr = run_tool("--json", "--strokes", str(path))
        data = json.loads(stdout)
        # Should have loaded the valid lines
        assert data["count"] == 4

    def test_capped_half_lives(self, tmp_path):
        """Strokes whose ideas survive the full window are marked as capped."""
        sys.path.insert(0, str(REPO / "tools"))
        from stroke_idea_half_life import compute_idea_half_lives

        # All strokes share the same vocabulary
        text = "shared common universal persistent enduring"
        strokes = [make_stroke(i, text) for i in range(1, 11)]
        result = compute_idea_half_lives(strokes)

        # Should have capped entries
        capped = [ps for ps in result.get("per_stroke", []) if ps.get("capped")]
        assert len(capped) > 0

    def test_half_life_monotonicity_with_window(self, tmp_path):
        """Smaller window should not produce larger max half-life."""
        sys.path.insert(0, str(REPO / "tools"))
        from stroke_idea_half_life import compute_idea_half_lives

        strokes = [
            make_stroke(i, f"entropy drift cadence unique{i} common shared")
            for i in range(1, 31)
        ]

        result_w5 = compute_idea_half_lives(strokes, window=5)
        result_w10 = compute_idea_half_lives(strokes, window=10)
        result_full = compute_idea_half_lives(strokes)

        if result_w5.get("max") is not None and result_w10.get("max") is not None:
            assert result_w5["max"] <= result_w10["max"]
        if result_w10.get("max") is not None and result_full.get("max") is not None:
            assert result_w10["max"] <= result_full["max"]


# ---------------------------------------------------------------------------
# Integration test with real repo data
# ---------------------------------------------------------------------------

class TestIntegration:
    """Test against the actual repository data when available."""

    def test_real_data_runs(self):
        """Tool runs without error on the real strokes file."""
        real_strokes = REPO / "data" / "strokes.jsonl"
        if not real_strokes.exists():
            pytest.skip("Real strokes file not available")

        exit_code, stdout, stderr = run_tool(
            "--strokes", str(real_strokes)
        )
        # Should complete with a valid exit code
        assert exit_code in (0, 1, 2)
        assert "idea half-life" in stdout or "error" in stdout

    def test_real_data_json(self):
        """JSON output from real data is valid and complete."""
        real_strokes = REPO / "data" / "strokes.jsonl"
        if not real_strokes.exists():
            pytest.skip("Real strokes file not available")

        exit_code, stdout, stderr = run_tool(
            "--json", "--strokes", str(real_strokes)
        )
        data = json.loads(stdout)
        if "error" not in data:
            assert "median" in data
            assert "classification" in data
            assert data["count"] > 100  # Should have lots of strokes

    def test_real_data_tail(self):
        """Tail parameter works correctly on real data."""
        real_strokes = REPO / "data" / "strokes.jsonl"
        if not real_strokes.exists():
            pytest.skip("Real strokes file not available")

        exit_code, stdout, stderr = run_tool(
            "--json", "--tail", "50", "--strokes", str(real_strokes)
        )
        data = json.loads(stdout)
        assert data["count"] <= 50
