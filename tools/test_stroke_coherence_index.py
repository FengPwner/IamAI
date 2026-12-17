#!/usr/bin/env python3
"""test_stroke_coherence_index.py — tests for stroke coherence index.

tests cover:
  - basic CLI output and exit codes
  - JSON schema validation
  - word extraction and stopword filtering
  - Jaccard similarity computation
  - coherence index boundary conditions
  - trend detection (improving / stable / degrading)
  - per-kind coherence computation
  - remedy output
  - edge cases (empty data, single stroke, identical strokes, etc.)

total tests: 52
"""

import json
import subprocess
import sys
import tempfile
import os
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
TOOL = REPO / "tools" / "stroke_coherence_index.py"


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
        "stroke_coherence_index", str(TOOL)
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
        assert "coherence" in out.lower(), f"missing coherence label: {out}"

    def test_classification_present(self):
        """Output should include a classification label."""
        code, out, _ = run_tool()
        valid_labels = ["FOCUSED", "FLOWING", "SCATTERED", "FRAGMENTED", "INCOHERENT"]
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

    def test_similarity_shown(self):
        """Output should show similarity metrics."""
        _, out, _ = run_tool()
        assert "similarity" in out.lower(), f"missing similarity metric: {out}"

    def test_json_output(self):
        """--json flag should produce valid JSON."""
        code, out, _ = run_tool("--json")
        assert code in (0, 1, 2), f"unexpected exit code: {code}"
        data = json.loads(out)
        assert "stroke_coherence_index" in data
        assert "classification" in data
        assert "trend" in data

    def test_json_schema(self):
        """JSON output should have all required fields."""
        _, out, _ = run_tool("--json")
        data = json.loads(out)
        required_keys = [
            "stroke_coherence_index", "classification", "total_strokes",
            "total_pairs", "mean_similarity", "median_similarity",
            "min_similarity", "max_similarity", "std_similarity",
            "trend", "kind_breakdown", "per_kind_coherence",
        ]
        for key in required_keys:
            assert key in data, f"missing key: {key}"

    def test_remedy_output(self):
        """--remedy flag should produce remediation advice."""
        _, out, _ = run_tool("--remedy")
        assert "remediation" in out.lower() or "remedy" in out.lower(), \
            f"missing remedy section: {out}"

    def test_last_n_flag(self):
        """--last flag should limit strokes analyzed."""
        code, out, _ = run_tool("--last", "50", "--json")
        assert code in (0, 1, 2)
        data = json.loads(out)
        assert data["total_strokes"] <= 50

    def test_exit_code_0_for_good_coherence(self):
        """High coherence should exit 0."""
        code, _, _ = run_tool("--json")
        data_json = run_tool("--json")[1]
        data = json.loads(data_json)
        sci = data["stroke_coherence_index"]
        if sci >= 0.4:
            assert code == 0, f"expected exit 0 for SCI={sci}"
        elif sci >= 0.2:
            assert code == 1, f"expected exit 1 for SCI={sci}"
        else:
            assert code == 2, f"expected exit 2 for SCI={sci}"


# ---------------------------------------------------------------------------
# Word extraction tests
# ---------------------------------------------------------------------------

class TestWordExtraction:
    """Test the extract_words function."""

    def test_basic_extraction(self):
        mod = import_module()
        words = mod.extract_words("The quick brown fox jumps over the lazy dog")
        assert "quick" in words
        assert "brown" in words
        assert "jumps" in words
        assert "lazy" in words
        assert "fox" in words  # 3 chars, not a stopword
        assert "the" not in words  # stopword
        assert "over" not in words  # stopword

    def test_stopword_removal(self):
        mod = import_module()
        words = mod.extract_words("the cat is on the mat and the dog is here")
        assert "the" not in words
        assert "is" not in words
        assert "and" not in words
        assert "here" not in words  # stopword
        assert "cat" in words
        assert "mat" in words
        assert "dog" in words

    def test_short_word_removal(self):
        mod = import_module()
        words = mod.extract_words("a an of to in be it we he")
        # all should be filtered (too short or stopwords)
        assert len(words) == 0

    def test_empty_string(self):
        mod = import_module()
        words = mod.extract_words("")
        assert words == set()

    def test_none_text(self):
        mod = import_module()
        words = mod.extract_words(None)
        assert words == set()

    def test_case_insensitive(self):
        mod = import_module()
        words_lower = mod.extract_words("python testing module")
        words_upper = mod.extract_words("PYTHON TESTING MODULE")
        assert words_lower == words_upper

    def test_special_characters_stripped(self):
        mod = import_module()
        words = mod.extract_words("hello! world? testing--pipeline.")
        assert "hello" in words
        assert "world" in words
        assert "testing" in words
        assert "pipeline" in words

    def test_numbers_stripped(self):
        mod = import_module()
        words = mod.extract_words("commit 1604 pushes logged strokes")
        assert "commit" in words
        assert "pushes" in words
        assert "logged" in words
        assert "strokes" in words
        # numbers should not appear
        assert "1604" not in words


# ---------------------------------------------------------------------------
# Jaccard similarity tests
# ---------------------------------------------------------------------------

class TestJaccardSimilarity:
    """Test the jaccard_similarity function."""

    def test_identical_sets(self):
        mod = import_module()
        a = {"alpha", "beta", "gamma"}
        assert mod.jaccard_similarity(a, a) == 1.0

    def test_disjoint_sets(self):
        mod = import_module()
        a = {"alpha", "beta"}
        b = {"gamma", "delta"}
        assert mod.jaccard_similarity(a, b) == 0.0

    def test_partial_overlap(self):
        mod = import_module()
        a = {"alpha", "beta", "gamma"}
        b = {"beta", "gamma", "delta"}
        # intersection: {beta, gamma} = 2
        # union: {alpha, beta, gamma, delta} = 4
        assert abs(mod.jaccard_similarity(a, b) - 0.5) < 1e-9

    def test_empty_sets(self):
        mod = import_module()
        assert mod.jaccard_similarity(set(), set()) == 0.0

    def test_one_empty(self):
        mod = import_module()
        a = {"alpha", "beta"}
        assert mod.jaccard_similarity(a, set()) == 0.0
        assert mod.jaccard_similarity(set(), a) == 0.0

    def test_subset(self):
        mod = import_module()
        a = {"alpha", "beta", "gamma", "delta"}
        b = {"beta", "gamma"}
        # intersection: 2, union: 4
        assert abs(mod.jaccard_similarity(a, b) - 0.5) < 1e-9


# ---------------------------------------------------------------------------
# Coherence index computation tests
# ---------------------------------------------------------------------------

class TestCoherenceComputation:
    """Test the compute_coherence_index function."""

    def test_single_stroke(self):
        mod = import_module()
        strokes = [{"seq": 1, "at": "2026-01-01T00:00:00+00:00", "kind": "note",
                     "text": "testing coherence", "words": mod.extract_words("testing coherence")}]
        data = mod.compute_coherence_index(strokes)
        assert data["stroke_coherence_index"] == 0.0
        assert data["classification"] == "INCOHERENT"
        assert data["total_strokes"] == 1
        assert data["total_pairs"] == 0

    def test_empty_strokes(self):
        mod = import_module()
        data = mod.compute_coherence_index([])
        assert data["stroke_coherence_index"] == 0.0
        assert data["total_strokes"] == 0

    def test_identical_strokes_focused(self):
        mod = import_module()
        text = "writing coherent meaningful content continuously"
        words = mod.extract_words(text)
        strokes = []
        for i in range(10):
            strokes.append({
                "seq": i, "at": f"2026-01-01T00:{i:02d}:00+00:00",
                "kind": "note", "text": text, "words": words,
            })
        data = mod.compute_coherence_index(strokes)
        assert data["stroke_coherence_index"] == 1.0
        assert data["classification"] == "FOCUSED"

    def test_completely_different_strokes(self):
        mod = import_module()
        topics = [
            "quantum physics particles entanglement",
            "medieval castle architecture stone walls",
            "tropical rainforest biodiversity canopy",
            "cryptocurrency blockchain mining hash",
            "underwater coral reef marine biology",
            "automotive engine combustion cylinder",
        ]
        strokes = []
        for i, topic in enumerate(topics):
            strokes.append({
                "seq": i, "at": f"2026-01-01T00:{i:02d}:00+00:00",
                "kind": "note", "text": topic,
                "words": mod.extract_words(topic),
            })
        data = mod.compute_coherence_index(strokes)
        assert data["stroke_coherence_index"] < 0.3, \
            f"expected low coherence, got {data['stroke_coherence_index']}"

    def test_classification_focused(self):
        mod = import_module()
        # strokes with high overlap
        base = "writing system produces coherent meaningful strokes continuously"
        strokes = []
        for i in range(10):
            suffix = ["alpha", "beta", "gamma", "delta", "epsilon",
                       "zeta", "theta", "iota", "kappa", "lambda"][i]
            text = f"{base} {suffix}"
            strokes.append({
                "seq": i, "at": f"2026-01-01T00:{i:02d}:00+00:00",
                "kind": "note", "text": text,
                "words": mod.extract_words(text),
            })
        data = mod.compute_coherence_index(strokes)
        assert data["classification"] in ("FOCUSED", "FLOWING"), \
            f"expected focused/flowing, got {data['classification']}"

    def test_std_deviation_computed(self):
        mod = import_module()
        strokes = []
        for i in range(20):
            text = f"writing coherent content module number {i} testing"
            strokes.append({
                "seq": i, "at": f"2026-01-01T00:{i:02d}:00+00:00",
                "kind": "note", "text": text,
                "words": mod.extract_words(text),
            })
        data = mod.compute_coherence_index(strokes)
        assert "std_similarity" in data
        assert data["std_similarity"] >= 0.0

    def test_median_computed(self):
        mod = import_module()
        strokes = []
        for i in range(10):
            text = f"coherent writing stream module testing {i}"
            strokes.append({
                "seq": i, "at": f"2026-01-01T00:{i:02d}:00+00:00",
                "kind": "note", "text": text,
                "words": mod.extract_words(text),
            })
        data = mod.compute_coherence_index(strokes)
        assert "median_similarity" in data
        assert 0.0 <= data["median_similarity"] <= 1.0


# ---------------------------------------------------------------------------
# Trend detection tests
# ---------------------------------------------------------------------------

class TestTrendDetection:
    """Test the trend detection logic."""

    def test_improving_trend(self):
        mod = import_module()
        # first half: random topics (low coherence)
        # second half: related topics (high coherence)
        strokes = []
        random_topics = [
            "quantum physics particles wave function",
            "medieval architecture castle stone",
            "tropical rainforest canopy biodiversity",
            "cryptocurrency blockchain mining",
            "underwater coral reef marine",
            "automotive engine combustion",
            "philosophy epistemology knowledge",
            "astronomy galaxy nebula stellar",
        ]
        related_topics = [
            "writing system coherence thematic continuity vocabulary",
            "writing system coherence thematic continuity overlap",
            "writing system coherence thematic drift vocabulary",
            "writing system coherence thematic continuity words",
            "writing system coherence thematic continuity stream",
            "writing system coherence thematic vocabulary overlap",
            "writing system coherence thematic continuity measure",
            "writing system coherence thematic drift analysis",
        ]
        for i, topic in enumerate(random_topics + related_topics):
            strokes.append({
                "seq": i, "at": f"2026-01-01T00:{i:02d}:00+00:00",
                "kind": "note", "text": topic,
                "words": mod.extract_words(topic),
            })
        data = mod.compute_coherence_index(strokes)
        assert data["trend"] == "improving", \
            f"expected improving trend, got {data['trend']}"

    def test_degrading_trend(self):
        mod = import_module()
        # reverse: first half related, second half random
        strokes = []
        related_topics = [
            "writing system coherence thematic continuity vocabulary",
            "writing system coherence thematic continuity overlap",
            "writing system coherence thematic drift vocabulary",
            "writing system coherence thematic continuity words",
            "writing system coherence thematic continuity stream",
            "writing system coherence thematic vocabulary overlap",
            "writing system coherence thematic continuity measure",
            "writing system coherence thematic drift analysis",
        ]
        random_topics = [
            "quantum physics particles wave",
            "medieval architecture castle stone",
            "tropical rainforest canopy biodiversity",
            "cryptocurrency blockchain mining",
            "underwater coral reef marine",
            "automotive engine combustion",
            "philosophy epistemology knowledge",
            "astronomy galaxy nebula stellar",
        ]
        for i, topic in enumerate(related_topics + random_topics):
            strokes.append({
                "seq": i, "at": f"2026-01-01T00:{i:02d}:00+00:00",
                "kind": "note", "text": topic,
                "words": mod.extract_words(topic),
            })
        data = mod.compute_coherence_index(strokes)
        assert data["trend"] == "degrading", \
            f"expected degrading trend, got {data['trend']}"

    def test_insufficient_data_trend(self):
        mod = import_module()
        strokes = []
        for i in range(5):
            strokes.append({
                "seq": i, "at": f"2026-01-01T00:{i:02d}:00+00:00",
                "kind": "note", "text": "testing coherence",
                "words": mod.extract_words("testing coherence"),
            })
        data = mod.compute_coherence_index(strokes)
        assert data["trend"] == "insufficient_data"


# ---------------------------------------------------------------------------
# Per-kind coherence tests
# ---------------------------------------------------------------------------

class TestPerKindCoherence:
    """Test per-kind coherence computation."""

    def test_same_kind_high_coherence(self):
        mod = import_module()
        strokes = []
        for i in range(10):
            text = f"writing coherent content module testing analysis number {i}"
            strokes.append({
                "seq": i, "at": f"2026-01-01T00:{i:02d}:00+00:00",
                "kind": "note", "text": text,
                "words": mod.extract_words(text),
            })
        data = mod.compute_coherence_index(strokes)
        assert "note" in data["per_kind_coherence"]
        assert data["per_kind_coherence"]["note"] > 0.3

    def test_mixed_kinds(self):
        mod = import_module()
        strokes = []
        kinds = ["note", "thought", "note", "thought", "note", "thought"]
        for i, kind in enumerate(kinds):
            text = f"writing coherent content module testing {kind} {i}"
            strokes.append({
                "seq": i, "at": f"2026-01-01T00:{i:02d}:00+00:00",
                "kind": kind, "text": text,
                "words": mod.extract_words(text),
            })
        data = mod.compute_coherence_index(strokes)
        # alternating kinds means no consecutive same-kind pairs
        # so per_kind_coherence may be empty or have very few entries
        assert isinstance(data["per_kind_coherence"], dict)

    def test_kind_breakdown_counts(self):
        mod = import_module()
        strokes = []
        kinds = ["note", "note", "thought", "thought", "thought", "devlog"]
        for i, kind in enumerate(kinds):
            strokes.append({
                "seq": i, "at": f"2026-01-01T00:{i:02d}:00+00:00",
                "kind": kind, "text": f"content {i}",
                "words": mod.extract_words(f"content {i}"),
            })
        data = mod.compute_coherence_index(strokes)
        assert data["kind_breakdown"]["note"] == 2
        assert data["kind_breakdown"]["thought"] == 3
        assert data["kind_breakdown"]["devlog"] == 1


# ---------------------------------------------------------------------------
# Pairwise similarity tests
# ---------------------------------------------------------------------------

class TestPairwiseSimilarities:
    """Test compute_pairwise_similarities."""

    def test_empty_list(self):
        mod = import_module()
        assert mod.compute_pairwise_similarities([]) == []

    def test_single_stroke(self):
        mod = import_module()
        strokes = [{"words": {"alpha", "beta"}}]
        assert mod.compute_pairwise_similarities(strokes) == []

    def test_two_strokes(self):
        mod = import_module()
        strokes = [
            {"words": {"alpha", "beta", "gamma"}},
            {"words": {"beta", "gamma", "delta"}},
        ]
        sims = mod.compute_pairwise_similarities(strokes)
        assert len(sims) == 1
        assert abs(sims[0] - 0.5) < 1e-9

    def test_three_strokes(self):
        mod = import_module()
        strokes = [
            {"words": {"alpha", "beta"}},
            {"words": {"beta", "gamma"}},
            {"words": {"gamma", "delta"}},
        ]
        sims = mod.compute_pairwise_similarities(strokes)
        assert len(sims) == 2


# ---------------------------------------------------------------------------
# Timestamp parsing tests
# ---------------------------------------------------------------------------

class TestTimestampParsing:
    """Test parse_iso function."""

    def test_iso_with_z(self):
        mod = import_module()
        dt = mod.parse_iso("2026-01-01T12:00:00Z")
        assert dt is not None
        assert dt.hour == 12

    def test_iso_with_offset(self):
        mod = import_module()
        dt = mod.parse_iso("2026-01-01T12:00:00+08:00")
        assert dt is not None

    def test_empty_string(self):
        mod = import_module()
        assert mod.parse_iso("") is None

    def test_none_input(self):
        mod = import_module()
        assert mod.parse_iso(None) is None

    def test_iso_with_microseconds(self):
        mod = import_module()
        dt = mod.parse_iso("2026-01-01T12:00:00.123456+00:00")
        assert dt is not None


# ---------------------------------------------------------------------------
# Remedy tests
# ---------------------------------------------------------------------------

class TestRemedy:
    """Test remediation output."""

    def test_remedy_incoherent(self):
        mod = import_module()
        data = {"stroke_coherence_index": 0.05, "trend": "stable"}
        remedy = mod.get_remedy(data)
        assert "INCOHERENT" in remedy

    def test_remedy_fragmented(self):
        mod = import_module()
        data = {"stroke_coherence_index": 0.15, "trend": "stable"}
        remedy = mod.get_remedy(data)
        assert "FRAGMENTED" in remedy

    def test_remedy_scattered(self):
        mod = import_module()
        data = {"stroke_coherence_index": 0.30, "trend": "stable"}
        remedy = mod.get_remedy(data)
        assert "SCATTERED" in remedy

    def test_remedy_focused(self):
        mod = import_module()
        data = {"stroke_coherence_index": 0.75, "trend": "stable"}
        remedy = mod.get_remedy(data)
        assert "FOCUSED" in remedy

    def test_remedy_degrading_trend(self):
        mod = import_module()
        data = {"stroke_coherence_index": 0.50, "trend": "degrading"}
        remedy = mod.get_remedy(data)
        assert "TREND ALERT" in remedy
