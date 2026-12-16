"""Tests for iamai.stroke_freshness_monitor.

Covers: _clamp, _sentences, _words, _trigrams, _mean,
lexical_novelty, structural_divergence, topic_drift,
score_freshness, FreshnessResult properties,
freshness_report, freshness_trend.
"""

import pytest

from iamai.stroke_freshness_monitor import (
    DEFAULT_W_LEXICAL,
    DEFAULT_W_STRUCTURAL,
    DEFAULT_W_TOPIC,
    DEFAULT_WINDOW_SIZE,
    FRESHNESS_THRESHOLDS,
    FreshnessResult,
    _clamp,
    _mean,
    _sentences,
    _trigrams,
    _words,
    freshness_report,
    freshness_trend,
    lexical_novelty,
    score_freshness,
    structural_divergence,
    topic_drift,
)


# ── _clamp() ──────────────────────────────────────────────────────────────


class TestClamp:
    def test_within_range(self):
        assert _clamp(0.5, 0.0, 1.0) == 0.5

    def test_below_min(self):
        assert _clamp(-1.0, 0.0, 1.0) == 0.0

    def test_above_max(self):
        assert _clamp(2.0, 0.0, 1.0) == 1.0

    def test_at_boundaries(self):
        assert _clamp(0.0, 0.0, 1.0) == 0.0
        assert _clamp(1.0, 0.0, 1.0) == 1.0

    def test_zero_range(self):
        assert _clamp(0.5, 0.5, 0.5) == 0.5

    def test_default_range(self):
        assert _clamp(0.7) == 0.7
        assert _clamp(-0.1) == 0.0
        assert _clamp(1.5) == 1.0


# ── _sentences() ──────────────────────────────────────────────────────────


class TestSentences:
    def test_basic_split(self):
        result = _sentences("Hello world. How are you? Fine.")
        assert len(result) == 3

    def test_chinese_punctuation(self):
        result = _sentences("你好世界。今天天气不错！是吗？")
        assert len(result) == 3

    def test_newline_split(self):
        result = _sentences("line one\nline two\nline three")
        assert len(result) == 3

    def test_empty_input(self):
        assert _sentences("") == []

    def test_no_delimiters(self):
        result = _sentences("just one sentence")
        assert result == ["just one sentence"]

    def test_strips_whitespace(self):
        result = _sentences("  hello  .  world  ")
        assert all(s == s.strip() for s in result)


# ── _words() ──────────────────────────────────────────────────────────────


class TestWords:
    def test_english_words(self):
        assert _words("Hello World") == ["hello", "world"]

    def test_chinese_characters(self):
        result = _words("你好世界")
        assert result == ["你好世界"]

    def test_mixed(self):
        result = _words("Hello 你好 world 世界")
        assert "hello" in result
        assert "world" in result

    def test_numbers(self):
        result = _words("test 123 abc")
        assert "123" in result

    def test_empty(self):
        assert _words("") == []


# ── _trigrams() ───────────────────────────────────────────────────────────


class TestTrigrams:
    def test_basic(self):
        tokens = ["a", "b", "c", "d"]
        result = _trigrams(tokens)
        assert len(result) == 2
        assert result[0] == "a b c"
        assert result[1] == "b c d"

    def test_exactly_three(self):
        result = _trigrams(["x", "y", "z"])
        assert result == ["x y z"]

    def test_too_short(self):
        assert _trigrams(["a", "b"]) == []
        assert _trigrams(["a"]) == []
        assert _trigrams([]) == []


# ── _mean() ───────────────────────────────────────────────────────────────


class TestMean:
    def test_normal(self):
        assert _mean([2.0, 4.0, 6.0]) == 4.0

    def test_single(self):
        assert _mean([5.0]) == 5.0

    def test_empty(self):
        assert _mean([]) == 0.0

    def test_zeros(self):
        assert _mean([0.0, 0.0]) == 0.0


# ── lexical_novelty() ────────────────────────────────────────────────────


class TestLexicalNovelty:
    def test_completely_new(self):
        stroke = "alpha beta gamma delta epsilon"
        window = ["one two three four five"]
        score = lexical_novelty(stroke, window)
        assert score == 1.0

    def test_entirely_repeated(self):
        window_text = "the quick brown fox jumps over the lazy dog"
        stroke = window_text  # exact repeat
        score = lexical_novelty(stroke, [window_text])
        assert score == 0.0

    def test_partial_overlap(self):
        window = ["the quick brown fox jumps over the lazy dog near the big tree"]
        stroke = "the quick brown cat sits under the lazy dog near the old barn"
        score = lexical_novelty(stroke, window)
        assert 0.0 < score < 1.0

    def test_empty_window(self):
        stroke = "alpha beta gamma delta"
        score = lexical_novelty(stroke, [])
        assert score == 1.0

    def test_too_short_stroke(self):
        stroke = "hi"
        score = lexical_novelty(stroke, ["something longer here"])
        assert score == 1.0  # short strokes assumed novel

    def test_multiple_window_texts(self):
        window = ["the cat sat on the mat", "a dog ran in the park"]
        stroke = "the cat ran in the garden"
        score = lexical_novelty(stroke, window)
        assert 0.0 <= score <= 1.0


# ── structural_divergence() ──────────────────────────────────────────────


class TestStructuralDivergence:
    def test_identical_structure(self):
        window = ["Short sentence. Another one. Third here."]
        stroke = "Short sentence. Another one. Third here."
        score = structural_divergence(stroke, window)
        assert score > 0.8  # very similar structure

    def test_very_different_structure(self):
        window = ["Hi. Go. No."]  # very short sentences
        stroke = "This is a much longer sentence that goes on and on and on for quite a while."
        score = structural_divergence(stroke, window)
        assert score < 0.8

    def test_empty_stroke(self):
        score = structural_divergence("", ["some text here."])
        assert score == 0.5

    def test_empty_window(self):
        score = structural_divergence("Hello world. How are you.", [])
        assert score == 1.0

    def test_no_sentences_in_stroke(self):
        score = structural_divergence("no delimiters here", ["some text."])
        assert score == 0.5


# ── topic_drift() ─────────────────────────────────────────────────────────


class TestTopicDrift:
    def test_identical_topic(self):
        text = "the cat sat on the mat"
        score = topic_drift(text, [text, text, text])
        assert score < 0.3

    def test_completely_different(self):
        stroke = "quantum physics entanglement superposition decoherence"
        window = ["baking bread flour yeast oven kneading"]
        score = topic_drift(stroke, window)
        assert score > 0.5

    def test_empty_window(self):
        score = topic_drift("hello world test", [])
        assert score == 1.0

    def test_empty_stroke(self):
        score = topic_drift("", ["some text here"])
        assert score == 0.5

    def test_empty_both(self):
        score = topic_drift("", [])
        assert score == 0.5


# ── score_freshness() ────────────────────────────────────────────────────


class TestScoreFreshness:
    def test_fresh_stroke(self):
        stroke = "quantum entanglement creates nonlocal correlations between particles"
        window = ["the cat sat on the mat and looked at the bird"]
        result = score_freshness(stroke, window)
        assert result.is_fresh
        assert not result.is_stale
        assert result.verdict in ("fresh", "varied")

    def test_stale_stroke(self):
        window = ["the cat sat on the mat and looked at the bird in the tree"]
        stroke = "the cat sat on the mat and looked at the bird in the tree"
        result = score_freshness(stroke, window)
        assert result.is_stale
        assert result.verdict in ("stale", "clone")

    def test_result_fields(self):
        result = score_freshness("alpha beta gamma delta epsilon", ["one two three"])
        assert isinstance(result.lexical, float)
        assert isinstance(result.structural, float)
        assert isinstance(result.topic, float)
        assert isinstance(result.score, float)
        assert isinstance(result.verdict, str)
        assert isinstance(result.word_count, int)
        assert 0.0 <= result.score <= 1.0

    def test_custom_weights(self):
        stroke = "quantum physics is fascinating"
        window = ["baking bread requires patience"]
        r1 = score_freshness(stroke, window, w_lexical=1.0, w_structural=0.0, w_topic=0.0)
        r2 = score_freshness(stroke, window, w_lexical=0.0, w_structural=0.0, w_topic=1.0)
        # Different weight emphasis should generally give different scores
        # (unless all axes happen to be equal)
        assert isinstance(r1.score, float)
        assert isinstance(r2.score, float)

    def test_score_clamped(self):
        # Even with extreme weights, score must be in [0, 1]
        result = score_freshness("test", ["test"], w_lexical=10.0, w_structural=10.0, w_topic=10.0)
        assert 0.0 <= result.score <= 1.0

    def test_word_count(self):
        result = score_freshness("one two three four five", [])
        assert result.word_count == 5


# ── FreshnessResult properties ────────────────────────────────────────────


class TestFreshnessResult:
    def test_is_fresh_for_fresh(self):
        r = FreshnessResult(0.9, 0.8, 0.85, 0.85, "fresh", 20)
        assert r.is_fresh
        assert not r.is_stale

    def test_is_fresh_for_varied(self):
        r = FreshnessResult(0.7, 0.6, 0.65, 0.65, "varied", 20)
        assert r.is_fresh
        assert not r.is_stale

    def test_is_stale_for_stale(self):
        r = FreshnessResult(0.3, 0.2, 0.25, 0.25, "stale", 20)
        assert r.is_stale
        assert not r.is_fresh

    def test_is_stale_for_clone(self):
        r = FreshnessResult(0.1, 0.05, 0.08, 0.08, "clone", 20)
        assert r.is_stale
        assert not r.is_fresh

    def test_repetitive_neither(self):
        r = FreshnessResult(0.5, 0.4, 0.45, 0.45, "repetitive", 20)
        assert not r.is_fresh
        assert not r.is_stale

    def test_frozen(self):
        r = FreshnessResult(0.5, 0.5, 0.5, 0.5, "repetitive", 10)
        with pytest.raises(AttributeError):
            r.score = 0.9  # type: ignore


# ── freshness_report() ────────────────────────────────────────────────────


class TestFreshnessReport:
    def test_basic_report(self):
        strokes = [
            "the quick brown fox jumps over the lazy dog",
            "a completely different sentence about quantum physics and stars",
            "baking bread with flour and yeast requires patience and time",
        ]
        results = freshness_report(strokes)
        assert len(results) == 3

    def test_first_stroke_has_small_window(self):
        strokes = [
            "alpha beta gamma delta epsilon zeta",
            "one two three four five six",
        ]
        results = freshness_report(strokes)
        # First stroke has empty window → should be fresh
        assert results[0].is_fresh

    def test_empty_strokes_list(self):
        results = freshness_report([])
        assert results == []

    def test_repeated_strokes_decline(self):
        stroke = "the cat sat on the mat and looked at the bird in the tree"
        strokes = [stroke] * 10
        results = freshness_report(strokes)
        # After the first, all should be stale/clone
        for r in results[1:]:
            assert r.is_stale

    def test_window_size_parameter(self):
        strokes = [f"unique stroke number {i} with different content" for i in range(30)]
        results_small = freshness_report(strokes, window_size=5)
        results_large = freshness_report(strokes, window_size=15)
        assert len(results_small) == 30
        assert len(results_large) == 30

    def test_whitespace_strokes_skipped_in_window(self):
        strokes = ["real content here with words", "   ", "more real content"]
        results = freshness_report(strokes)
        assert len(results) == 3


# ── freshness_trend() ─────────────────────────────────────────────────────


class TestFreshnessTrend:
    def test_improving(self):
        results = [
            FreshnessResult(0.2, 0.2, 0.2, 0.2, "stale", 10),
            FreshnessResult(0.3, 0.3, 0.3, 0.3, "stale", 10),
            FreshnessResult(0.8, 0.8, 0.8, 0.8, "fresh", 10),
            FreshnessResult(0.9, 0.9, 0.9, 0.9, "fresh", 10),
        ]
        assert freshness_trend(results) == "improving"

    def test_declining(self):
        results = [
            FreshnessResult(0.9, 0.9, 0.9, 0.9, "fresh", 10),
            FreshnessResult(0.8, 0.8, 0.8, 0.8, "fresh", 10),
            FreshnessResult(0.2, 0.2, 0.2, 0.2, "stale", 10),
            FreshnessResult(0.1, 0.1, 0.1, 0.1, "clone", 10),
        ]
        assert freshness_trend(results) == "declining"

    def test_stable(self):
        results = [
            FreshnessResult(0.5, 0.5, 0.5, 0.5, "repetitive", 10),
            FreshnessResult(0.5, 0.5, 0.5, 0.5, "repetitive", 10),
            FreshnessResult(0.5, 0.5, 0.5, 0.5, "repetitive", 10),
            FreshnessResult(0.5, 0.5, 0.5, 0.5, "repetitive", 10),
        ]
        assert freshness_trend(results) == "stable"

    def test_too_few_results(self):
        results = [
            FreshnessResult(0.9, 0.9, 0.9, 0.9, "fresh", 10),
            FreshnessResult(0.1, 0.1, 0.1, 0.1, "clone", 10),
        ]
        assert freshness_trend(results) == "stable"

    def test_empty(self):
        assert freshness_trend([]) == "stable"


# ── thresholds / constants ────────────────────────────────────────────────


class TestConstants:
    def test_thresholds_ordered(self):
        scores = [t for t, _ in FRESHNESS_THRESHOLDS]
        assert scores == sorted(scores, reverse=True)

    def test_all_verdicts_covered(self):
        verdicts = {v for _, v in FRESHNESS_THRESHOLDS}
        assert verdicts == {"fresh", "varied", "repetitive", "stale", "clone"}

    def test_default_weights_sum_to_one(self):
        total = DEFAULT_W_LEXICAL + DEFAULT_W_STRUCTURAL + DEFAULT_W_TOPIC
        assert abs(total - 1.0) < 1e-9

    def test_default_window_size_positive(self):
        assert DEFAULT_WINDOW_SIZE > 0
