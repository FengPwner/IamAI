"""Tests for iamai/writer_burst_coherence.py — burst detection and coherence scoring."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from iamai.writer_burst_coherence import (
    burst_coherence_report,
    burst_summary,
    classify_coherence,
    detect_bursts,
    jaccard_similarity,
    score_burst_coherence,
    tokenize,
)


# ---------------------------------------------------------------------------
# tokenize
# ---------------------------------------------------------------------------

class TestTokenize:
    def test_simple_sentence(self):
        assert tokenize("hello world") == {"hello", "world"}

    def test_lowercases_tokens(self):
        assert tokenize("Hello WORLD") == {"hello", "world"}

    def test_strips_punctuation(self):
        assert tokenize("hello, world!") == {"hello", "world"}

    def test_includes_numbers(self):
        assert tokenize("test 123") == {"test", "123"}

    def test_empty_string(self):
        assert tokenize("") == set()

    def test_whitespace_only(self):
        assert tokenize("   \t\n  ") == set()

    def test_contraction(self):
        assert "don't" in tokenize("don't stop")

    def test_repeated_words_dedup(self):
        assert tokenize("the the the") == {"the"}


# ---------------------------------------------------------------------------
# jaccard_similarity
# ---------------------------------------------------------------------------

class TestJaccardSimilarity:
    def test_identical_sets(self):
        assert jaccard_similarity({"a", "b"}, {"a", "b"}) == 1.0

    def test_disjoint_sets(self):
        assert jaccard_similarity({"a"}, {"b"}) == 0.0

    def test_partial_overlap(self):
        assert jaccard_similarity({"a", "b", "c"}, {"b", "c", "d"}) == 0.5

    def test_both_empty(self):
        assert jaccard_similarity(set(), set()) == 0.0

    def test_one_empty(self):
        assert jaccard_similarity({"a"}, set()) == 0.0

    def test_subset(self):
        assert jaccard_similarity({"a"}, {"a", "b"}) == 0.5

    def test_single_element_match(self):
        assert jaccard_similarity({"x"}, {"x"}) == 1.0


# ---------------------------------------------------------------------------
# classify_coherence
# ---------------------------------------------------------------------------

class TestClassifyCoherence:
    def test_coherent_high(self):
        assert classify_coherence(0.80) == "coherent"

    def test_coherent_boundary(self):
        assert classify_coherence(0.60) == "coherent"

    def test_drifting_low_boundary(self):
        assert classify_coherence(0.59) == "drifting"

    def test_drifting_mid(self):
        assert classify_coherence(0.45) == "drifting"

    def test_drifting_high_boundary(self):
        assert classify_coherence(0.35) == "drifting"

    def test_fragmented_low_boundary(self):
        assert classify_coherence(0.34) == "fragmented"

    def test_fragmented_mid(self):
        assert classify_coherence(0.25) == "fragmented"

    def test_fragmented_high_boundary(self):
        assert classify_coherence(0.15) == "fragmented"

    def test_scattered_below_boundary(self):
        assert classify_coherence(0.14) == "scattered"

    def test_scattered_zero(self):
        assert classify_coherence(0.0) == "scattered"

    def test_negative_clamped(self):
        assert classify_coherence(-0.5) == "scattered"


# ---------------------------------------------------------------------------
# detect_bursts
# ---------------------------------------------------------------------------

class TestDetectBursts:
    def test_single_burst(self):
        strokes = [
            {"text": "a", "ts": 0},
            {"text": "b", "ts": 3},
            {"text": "c", "ts": 6},
        ]
        bursts = detect_bursts(strokes, cadence_s=15, min_burst_size=3)
        assert len(bursts) == 1
        assert bursts[0]["size"] == 3

    def test_no_burst_when_too_few(self):
        strokes = [
            {"text": "a", "ts": 0},
            {"text": "b", "ts": 3},
        ]
        bursts = detect_bursts(strokes, cadence_s=15, min_burst_size=3)
        assert len(bursts) == 0

    def test_gap_breaks_burst(self):
        strokes = [
            {"text": "a", "ts": 0},
            {"text": "b", "ts": 3},
            {"text": "c", "ts": 6},
            {"text": "d", "ts": 100},
            {"text": "e", "ts": 103},
            {"text": "f", "ts": 106},
        ]
        bursts = detect_bursts(strokes, cadence_s=15, min_burst_size=3)
        assert len(bursts) == 2

    def test_trailing_burst(self):
        strokes = [
            {"text": "a", "ts": 0},
            {"text": "b", "ts": 100},
            {"text": "c", "ts": 103},
            {"text": "d", "ts": 106},
            {"text": "e", "ts": 109},
        ]
        bursts = detect_bursts(strokes, cadence_s=15, min_burst_size=3)
        assert len(bursts) == 1
        assert bursts[0]["size"] == 4

    def test_duration_computed(self):
        strokes = [
            {"text": "a", "ts": 10},
            {"text": "b", "ts": 13},
            {"text": "c", "ts": 16},
        ]
        bursts = detect_bursts(strokes, cadence_s=15, min_burst_size=3)
        assert bursts[0]["duration_s"] == 6

    def test_gaps_list(self):
        strokes = [
            {"text": "a", "ts": 0},
            {"text": "b", "ts": 5},
            {"text": "c", "ts": 10},
        ]
        bursts = detect_bursts(strokes, cadence_s=15, min_burst_size=3)
        assert bursts[0]["gaps"] == [5, 5]

    def test_empty_input(self):
        assert detect_bursts([], cadence_s=15, min_burst_size=3) == []

    def test_threshold_ratio_matters(self):
        strokes = [
            {"text": "a", "ts": 0},
            {"text": "b", "ts": 10},
            {"text": "c", "ts": 20},
        ]
        # With 0.5 ratio: threshold = 15, gap 10 < 15 → burst
        b1 = detect_bursts(strokes, cadence_s=30, burst_threshold_ratio=0.5, min_burst_size=3)
        assert len(b1) == 1
        # With 0.2 ratio: threshold = 6, gap 10 >= 6 → no burst
        b2 = detect_bursts(strokes, cadence_s=30, burst_threshold_ratio=0.2, min_burst_size=3)
        assert len(b2) == 0


# ---------------------------------------------------------------------------
# score_burst_coherence
# ---------------------------------------------------------------------------

class TestScoreBurstCoherence:
    def test_identical_strokes(self):
        burst = {"strokes": [
            {"text": "the cat sat", "ts": 0},
            {"text": "the cat sat", "ts": 5},
            {"text": "the cat sat", "ts": 10},
        ]}
        assert score_burst_coherence(burst) == 1.0

    def test_completely_different(self):
        burst = {"strokes": [
            {"text": "alpha beta", "ts": 0},
            {"text": "gamma delta", "ts": 5},
            {"text": "epsilon zeta", "ts": 10},
        ]}
        assert score_burst_coherence(burst) == 0.0

    def test_partial_overlap(self):
        burst = {"strokes": [
            {"text": "the cat sat on mat", "ts": 0},
            {"text": "the cat lay on rug", "ts": 5},
            {"text": "a dog sat on rug", "ts": 10},
        ]}
        score = score_burst_coherence(burst)
        assert 0.2 < score < 0.7

    def test_single_stroke(self):
        burst = {"strokes": [{"text": "hello", "ts": 0}]}
        assert score_burst_coherence(burst) == 1.0

    def test_empty_text_strokes(self):
        burst = {"strokes": [
            {"text": "", "ts": 0},
            {"text": "", "ts": 5},
        ]}
        assert score_burst_coherence(burst) == 0.0


# ---------------------------------------------------------------------------
# burst_coherence_report
# ---------------------------------------------------------------------------

class TestBurstCoherenceReport:
    def test_no_bursts(self):
        strokes = [
            {"text": "a", "ts": 0},
            {"text": "b", "ts": 100},
        ]
        r = burst_coherence_report(strokes, cadence_s=15, min_burst_size=3)
        assert r["burst_count"] == 0
        assert r["overall_coherence"] == 1.0
        assert r["overall_label"] == "coherent"

    def test_single_coherent_burst(self):
        strokes = [
            {"text": "the cat sat on the mat", "ts": 0},
            {"text": "the cat sat on the rug", "ts": 3},
            {"text": "the cat lay on the rug", "ts": 6},
        ]
        r = burst_coherence_report(strokes, cadence_s=15, min_burst_size=3)
        assert r["burst_count"] == 1
        assert r["total_burst_strokes"] == 3
        assert r["bursts"][0]["label"] in ("coherent", "drifting")

    def test_multiple_bursts(self):
        strokes = [
            {"text": "alpha beta gamma", "ts": 0},
            {"text": "alpha beta delta", "ts": 3},
            {"text": "alpha gamma delta", "ts": 6},
            {"text": "completely unrelated", "ts": 200},
            {"text": "something else entirely", "ts": 300},
            {"text": "one two three", "ts": 400},
            {"text": "one two four", "ts": 403},
            {"text": "one three four", "ts": 406},
        ]
        r = burst_coherence_report(strokes, cadence_s=15, min_burst_size=3)
        assert r["burst_count"] >= 1

    def test_empty_input(self):
        r = burst_coherence_report([], cadence_s=15, min_burst_size=3)
        assert r["burst_count"] == 0

    def test_report_structure(self):
        r = burst_coherence_report([], cadence_s=15, min_burst_size=3)
        assert "burst_count" in r
        assert "total_burst_strokes" in r
        assert "bursts" in r
        assert "overall_coherence" in r
        assert "overall_label" in r


# ---------------------------------------------------------------------------
# burst_summary
# ---------------------------------------------------------------------------

class TestBurstSummary:
    def test_no_bursts(self):
        assert burst_summary([], cadence_s=15) == "no bursts detected"

    def test_with_burst(self):
        strokes = [
            {"text": "the cat sat on the mat", "ts": 0},
            {"text": "the cat sat on the rug", "ts": 3},
            {"text": "the cat lay on the rug", "ts": 6},
        ]
        s = burst_summary(strokes, cadence_s=15)
        assert "1 burst(s)" in s
        assert "3 strokes total" in s
