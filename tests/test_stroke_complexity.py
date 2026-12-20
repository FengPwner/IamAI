"""Tests for iamai/stroke_complexity.py — stroke complexity tracking.

Covers tokenisation, per-stroke scoring, trajectory classification,
window comparison, full report generation, and edge cases.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from iamai.stroke_complexity import (
    avg_sentence_length,
    avg_word_length,
    classify_delta,
    complexity_report,
    complexity_trajectory,
    lexical_richness,
    score_strokes,
    stroke_complexity,
)


# ---------------------------------------------------------------------------
# _tokenize (tested indirectly via lexical_richness)
# ---------------------------------------------------------------------------

class TestLexicalRichness:
    def test_all_unique(self):
        assert lexical_richness("hello world foo bar") == 1.0

    def test_all_same(self):
        assert lexical_richness("the the the the") == 0.25

    def test_half_repeat(self):
        # "the cat the cat" → 2 unique / 4 total = 0.5
        assert lexical_richness("the cat the cat") == 0.5

    def test_empty_string(self):
        assert lexical_richness("") == 0.0

    def test_single_word(self):
        assert lexical_richness("hello") == 1.0

    def test_case_insensitive(self):
        # "Hello hello HELLO" → all same token "hello" → TTR = 1/3
        result = lexical_richness("Hello hello HELLO")
        assert abs(result - 1 / 3) < 1e-9

    def test_punctuation_stripped(self):
        # "hello, hello!" → tokens ["hello", "hello"] → TTR = 0.5
        assert lexical_richness("hello, hello!") == 0.5

    def test_long_text_high_richness(self):
        text = "the quick brown fox jumps over each unique word once"
        assert lexical_richness(text) == 1.0


# ---------------------------------------------------------------------------
# avg_sentence_length
# ---------------------------------------------------------------------------

class TestAvgSentenceLength:
    def test_two_sentences(self):
        # "Hello world. How are you?" → sentences: ["Hello world", "How are you"]
        # word counts: 2, 3 → avg = 2.5
        assert avg_sentence_length("Hello world. How are you?") == 2.5

    def test_single_sentence(self):
        # No sentence-ending punctuation → entire text is one sentence
        result = avg_sentence_length("hello world foo")
        assert result == 3.0

    def test_empty_string(self):
        assert avg_sentence_length("") == 0.0

    def test_only_punctuation(self):
        assert avg_sentence_length("...!!!") == 0.0

    def test_three_sentences(self):
        text = "One two. Three four five. Six."
        # sentences: ["One two", "Three four five", "Six"]
        # word counts: 2, 3, 1 → avg = 2.0
        assert avg_sentence_length(text) == 2.0

    def test_exclamation_splits(self):
        text = "Wow! Amazing!"
        # sentences: ["Wow", "Amazing"] → avg = 1.0
        assert avg_sentence_length(text) == 1.0

    def test_question_mark_splits(self):
        text = "How? Why? What?"
        # sentences: ["How", "Why", "What"] → avg = 1.0
        assert avg_sentence_length(text) == 1.0


# ---------------------------------------------------------------------------
# avg_word_length
# ---------------------------------------------------------------------------

class TestAvgWordLength:
    def test_simple(self):
        # "hi world" → tokens ["hi", "world"] → (2+5)/2 = 3.5
        assert avg_word_length("hi world") == 3.5

    def test_single_word(self):
        assert avg_word_length("hello") == 5.0

    def test_empty_string(self):
        assert avg_word_length("") == 0.0

    def test_long_words(self):
        text = "philosophical epistemological"
        # "philosophical" = 13, "epistemological" = 15 → avg = 14.0
        assert avg_word_length(text) == 14.0

    def test_case_insensitive(self):
        # Tokens are lowercased but length is unchanged
        assert avg_word_length("HELLO") == avg_word_length("hello")

    def test_numbers_count(self):
        # "a 12345" → ["a", "12345"] → (1+5)/2 = 3.0
        assert avg_word_length("a 12345") == 3.0


# ---------------------------------------------------------------------------
# stroke_complexity
# ---------------------------------------------------------------------------

class TestStrokeComplexity:
    def test_empty_text(self):
        assert stroke_complexity("") == 0.0

    def test_whitespace_only(self):
        assert stroke_complexity("   \t\n  ") == 0.0

    def test_range(self):
        text = "the quick brown fox jumps over the lazy dog"
        score = stroke_complexity(text)
        assert 0.0 <= score <= 1.0

    def test_simple_text_low_score(self):
        text = "a b c d"
        score = stroke_complexity(text)
        assert score < 0.5

    def test_complex_text_higher_score(self):
        text = (
            "The philosophical implications of recursive self-reference "
            "in computational epistemology warrant deeper investigation."
        )
        score = stroke_complexity(text)
        assert score > 0.3

    def test_custom_ceilings(self):
        text = "one two three four five six seven eight nine ten"
        default = stroke_complexity(text)
        lowered = stroke_complexity(text, sent_len_ceil=5.0)
        # Lower ceiling → sentence length component clamped higher relative proportion
        # but actually: 10 words / 5.0 ceil = 2.0 → clamped to 1.0
        # vs 10 words / 30.0 ceil = 0.333
        assert lowered >= default

    def test_deterministic(self):
        text = "some text to test determinism here"
        assert stroke_complexity(text) == stroke_complexity(text)


# ---------------------------------------------------------------------------
# score_strokes
# ---------------------------------------------------------------------------

class TestScoreStrokes:
    def test_adds_complexity_field(self):
        strokes = [{"text": "hello world"}, {"text": "hi"}]
        scored = score_strokes(strokes)
        assert "complexity" in scored[0]
        assert "complexity" in scored[1]

    def test_preserves_original_fields(self):
        strokes = [{"text": "hello", "ts": 42, "id": "a"}]
        scored = score_strokes(strokes)
        assert scored[0]["ts"] == 42
        assert scored[0]["id"] == "a"

    def test_empty_list(self):
        assert score_strokes([]) == []

    def test_empty_text_zero_complexity(self):
        scored = score_strokes([{"text": ""}])
        assert scored[0]["complexity"] == 0.0

    def test_custom_text_key(self):
        strokes = [{"content": "hello world"}]
        scored = score_strokes(strokes, text_key="content")
        assert scored[0]["complexity"] > 0.0

    def test_missing_key_treated_as_empty(self):
        strokes = [{"other": "data"}]
        scored = score_strokes(strokes)
        assert scored[0]["complexity"] == 0.0

    def test_ordering(self):
        strokes = [
            {"text": "a b c"},
            {"text": "extraordinary philosophical contemplation demonstrates epistemology"},
        ]
        scored = score_strokes(strokes)
        assert scored[1]["complexity"] > scored[0]["complexity"]


# ---------------------------------------------------------------------------
# classify_delta
# ---------------------------------------------------------------------------

class TestClassifyDelta:
    def test_growing(self):
        assert classify_delta(0.10) == "growing"
        assert classify_delta(0.05) == "growing"
        assert classify_delta(1.0) == "growing"

    def test_stable(self):
        assert classify_delta(0.0) == "stable"
        assert classify_delta(0.04) == "stable"
        assert classify_delta(-0.04) == "stable"
        assert classify_delta(0.0499) == "stable"

    def test_plateaued(self):
        assert classify_delta(-0.05) == "plateaued"
        assert classify_delta(-0.07) == "plateaued"
        assert classify_delta(-0.099) == "plateaued"

    def test_declining(self):
        assert classify_delta(-0.10) == "declining"
        assert classify_delta(-0.15) == "declining"
        assert classify_delta(-1.0) == "declining"

    def test_boundary_values(self):
        assert classify_delta(0.05) == "growing"
        assert classify_delta(-0.05) == "plateaued"
        assert classify_delta(-0.10) == "declining"


# ---------------------------------------------------------------------------
# complexity_trajectory
# ---------------------------------------------------------------------------

class TestComplexityTrajectory:
    def test_basic_structure(self):
        strokes = [{"text": "hello world"} for _ in range(10)]
        traj = complexity_trajectory(strokes)
        assert "early_mean" in traj
        assert "late_mean" in traj
        assert "delta" in traj
        assert "label" in traj

    def test_growing_trajectory(self):
        early = [{"text": "a b c d"} for _ in range(5)]
        late = [
            {
                "text": "extraordinary philosophical contemplation demonstrates epistemological understanding"
            }
            for _ in range(5)
        ]
        strokes = early + late
        traj = complexity_trajectory(strokes, window_pct=0.4)
        assert traj["label"] == "growing"
        assert traj["delta"] > 0

    def test_stable_trajectory(self):
        strokes = [
            {"text": "the quick brown fox jumps over"} for _ in range(10)
        ]
        traj = complexity_trajectory(strokes)
        assert traj["label"] == "stable"
        assert abs(traj["delta"]) < 0.05

    def test_declining_trajectory(self):
        early = [
            {
                "text": "extraordinary philosophical contemplation demonstrates epistemological understanding"
            }
            for _ in range(5)
        ]
        late = [{"text": "a b c d"} for _ in range(5)]
        strokes = early + late
        traj = complexity_trajectory(strokes, window_pct=0.4)
        assert traj["label"] == "declining"
        assert traj["delta"] < -0.10

    def test_too_few_strokes_raises(self):
        with pytest.raises(ValueError, match="need >= 2"):
            complexity_trajectory([{"text": "alone"}])

    def test_empty_strokes_raises(self):
        with pytest.raises(ValueError):
            complexity_trajectory([])

    def test_window_pct_respected(self):
        strokes = [{"text": "hello world"} for _ in range(20)]
        traj = complexity_trajectory(strokes, window_pct=0.10)
        # window = max(1, int(20 * 0.10)) = 2
        assert "early_mean" in traj

    def test_small_window(self):
        strokes = [{"text": "a b"}, {"text": "c d e f g h i j"}]
        traj = complexity_trajectory(strokes, window_pct=0.5)
        assert traj["label"] in ("growing", "stable", "plateaued", "declining")

    def test_two_strokes(self):
        strokes = [{"text": "hello"}, {"text": "world"}]
        traj = complexity_trajectory(strokes)
        assert traj["label"] in ("growing", "stable", "plateaued", "declining")


# ---------------------------------------------------------------------------
# complexity_report
# ---------------------------------------------------------------------------

class TestComplexityReport:
    def test_report_keys(self):
        strokes = [
            {"text": "hello world", "ts": 0},
            {"text": "foo bar baz", "ts": 1},
            {"text": "testing things", "ts": 2},
        ]
        report = complexity_report(strokes)
        expected_keys = {
            "early_mean",
            "late_mean",
            "delta",
            "label",
            "total_strokes",
            "overall_mean",
            "simplest_indices",
        }
        assert expected_keys.issubset(report.keys())

    def test_total_strokes_count(self):
        strokes = [{"text": "a"} for _ in range(7)]
        report = complexity_report(strokes)
        assert report["total_strokes"] == 7

    def test_simplest_indices(self):
        strokes = [
            {"text": "extraordinary philosophical contemplation"},
            {"text": "a b"},
            {"text": "extraordinary philosophical contemplation"},
            {"text": "c d"},
        ]
        report = complexity_report(strokes, simplest_n=2)
        assert len(report["simplest_indices"]) == 2
        # The simplest strokes (indices 1 and 3) should be flagged
        assert 1 in report["simplest_indices"]
        assert 3 in report["simplest_indices"]

    def test_empty_strokes(self):
        report = complexity_report([])
        assert report["total_strokes"] == 0
        assert report["label"] == "stable"
        assert report["simplest_indices"] == []

    def test_overall_mean_in_range(self):
        strokes = [
            {"text": "the quick brown fox"},
            {"text": "a b c d e f g h i j k l m n o p q r s t"},
        ]
        report = complexity_report(strokes)
        assert 0.0 <= report["overall_mean"] <= 1.0

    def test_simplest_n_larger_than_strokes(self):
        strokes = [{"text": "only one"}, {"text": "only two"}]
        report = complexity_report(strokes, simplest_n=10)
        assert len(report["simplest_indices"]) == 2

    def test_single_stroke_report(self):
        # complexity_report handles 1 stroke via the empty guard? No — 
        # 1 stroke goes through, but trajectory needs >= 2.
        # Actually complexity_report checks `not strokes` first (empty),
        # then calls complexity_trajectory which raises for < 2.
        with pytest.raises(ValueError):
            complexity_report([{"text": "alone"}])

    def test_report_label_matches_delta(self):
        strokes = [{"text": "a b c d e f"} for _ in range(5)] + [
            {
                "text": "extraordinary philosophical contemplation demonstrates "
                "epistemological understanding warranting investigation"
            }
            for _ in range(5)
        ]
        report = complexity_report(strokes, window_pct=0.4)
        if report["delta"] >= 0.05:
            assert report["label"] == "growing"
        elif report["delta"] > -0.05:
            assert report["label"] == "stable"
        elif report["delta"] > -0.10:
            assert report["label"] == "plateaued"
        else:
            assert report["label"] == "declining"

    def test_deterministic(self):
        strokes = [
            {"text": "alpha beta gamma"},
            {"text": "delta epsilon zeta"},
            {"text": "eta theta iota"},
        ]
        r1 = complexity_report(strokes)
        r2 = complexity_report(strokes)
        assert r1 == r2


# ---------------------------------------------------------------------------
# Edge cases & integration
# ---------------------------------------------------------------------------

class TestEdgeCases:
    def test_very_long_stroke(self):
        text = " ".join([f"word{i}" for i in range(500)])
        score = stroke_complexity(text)
        assert 0.0 <= score <= 1.0

    def test_unicode_text(self):
        # Unicode characters in words should still work
        text = "café résumé naïve"
        score = stroke_complexity(text)
        assert score >= 0.0

    def test_mixed_content(self):
        strokes = [
            {"text": "simple text", "ts": 0},
            {"text": "a" * 1000, "ts": 1},
            {"text": "", "ts": 2},
            {"text": "normal content here", "ts": 3},
        ]
        report = complexity_report(strokes)
        assert report["total_strokes"] == 4
        assert report["overall_mean"] >= 0.0

    def test_all_empty_strokes(self):
        strokes = [{"text": ""}, {"text": ""}, {"text": ""}]
        report = complexity_report(strokes)
        assert report["overall_mean"] == 0.0
        assert report["label"] == "stable"

    def test_report_simplest_ordered_by_complexity(self):
        strokes = [
            {"text": "medium complexity sentence here"},
            {"text": "a b"},
            {"text": "extraordinary philosophical contemplation demonstrates epistemology"},
            {"text": "c d"},
        ]
        report = complexity_report(strokes, simplest_n=2)
        # indices 1 and 3 (the simplest) should be in simplest_indices
        complexities = [stroke_complexity(s["text"]) for s in strokes]
        sorted_indices = sorted(range(len(complexities)), key=lambda i: complexities[i])
        expected_simplest = sorted_indices[:2]
        assert set(report["simplest_indices"]) == set(expected_simplest)
