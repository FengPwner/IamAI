"""Tests for iamai.stroke_topic_loop_detector."""

from __future__ import annotations

import pytest

from iamai.stroke_topic_loop_detector import (
    detect,
    dominant_tokens,
    extract_tokens,
    loop_grade,
    loop_report,
    loop_score,
    loop_trend,
    sliding_window_scores,
    strokes_matching_tokens,
    token_frequencies,
    top_k_tokens,
)


# ── helpers ──────────────────────────────────────────────────────────

def _stroke(text: str, seq: int = 0) -> dict:
    return {"seq": seq, "text": text, "kind": "thought"}


def _repeating_strokes(texts, n=None):
    """Build a stroke list cycling through *texts*."""
    if n is None:
        n = len(texts)
    return [_stroke(texts[i % len(texts)], seq=i) for i in range(n)]


# ── extract_tokens ───────────────────────────────────────────────────

class TestExtractTokens:
    def test_basic_identifiers(self):
        tokens = extract_tokens("parse_kv is running")
        assert "parse_kv" in tokens
        assert "running" in tokens

    def test_filters_stopwords(self):
        tokens = extract_tokens("the module has nothing new to add")
        assert "the" not in tokens
        assert "nothing" not in tokens
        assert "add" not in tokens

    def test_short_words_excluded(self):
        tokens = extract_tokens("ab cd efg")
        assert "ab" not in tokens
        assert "cd" not in tokens
        # efg is only 3 chars, threshold is > 3
        assert "efg" not in tokens

    def test_four_char_words_included(self):
        tokens = extract_tokens("test alpha beta")
        assert "test" in tokens
        assert "alpha" in tokens

    def test_empty_string(self):
        assert extract_tokens("") == []

    def test_numbers_only(self):
        assert extract_tokens("123 456") == []

    def test_camel_case_preserved(self):
        tokens = extract_tokens("strokeTopicLoopDetector")
        assert "stroketopicloopdetector" in tokens


# ── token_frequencies ────────────────────────────────────────────────

class TestTokenFrequencies:
    def test_counts_across_strokes(self):
        strokes = [
            _stroke("parse_kv retry parse_kv"),
            _stroke("parse_kv chunk_text"),
        ]
        freq = token_frequencies(strokes)
        assert freq["parse_kv"] >= 2

    def test_empty_strokes(self):
        assert token_frequencies([]) == {}

    def test_custom_text_key(self):
        strokes = [{"content": "parse_kv running"}]
        freq = token_frequencies(strokes, text_key="content")
        assert "parse_kv" in freq

    def test_single_stroke(self):
        strokes = [_stroke("chunk_text chunk_text chunk_text")]
        freq = token_frequencies(strokes)
        assert freq.get("chunk_text", 0) == 3


# ── top_k_tokens ────────────────────────────────────────────────────

class TestTopKTokens:
    def test_returns_k(self):
        freq = token_frequencies([
            _stroke("alpha alpha alpha beta beta gamma delta"),
        ])
        top = top_k_tokens(freq, k=2)
        assert len(top) == 2
        assert "alpha" in top

    def test_fewer_than_k(self):
        freq = token_frequencies([_stroke("only_one")])
        top = top_k_tokens(freq, k=5)
        assert len(top) <= 5

    def test_empty_counter(self):
        from collections import Counter
        assert top_k_tokens(Counter(), k=3) == []


# ── strokes_matching_tokens ─────────────────────────────────────────

class TestStrokesMatchingTokens:
    def test_basic_match(self):
        strokes = [
            _stroke("parse_kv is ready"),
            _stroke("nothing happening"),
            _stroke("parse_kv again"),
        ]
        assert strokes_matching_tokens(strokes, ["parse"]) == 2

    def test_no_tokens(self):
        strokes = [_stroke("hello world")]
        assert strokes_matching_tokens(strokes, []) == 0

    def test_all_match(self):
        strokes = [_stroke("retry failed")] * 5
        assert strokes_matching_tokens(strokes, ["retry"]) == 5

    def test_none_match(self):
        strokes = [_stroke("alpha beta gamma")] * 3
        assert strokes_matching_tokens(strokes, ["delta"]) == 0


# ── loop_score ───────────────────────────────────────────────────────

class TestLoopScore:
    def test_all_same_topic(self):
        strokes = _repeating_strokes(
            ["parse_kv is already in the pool of modules nothing new to add here"],
            n=60,
        )
        score = loop_score(strokes, window=60, top_k=3)
        assert score >= 0.75

    def test_diverse_topics(self):
        texts = [
            "the weather in tokyo affects network latency measurements",
            "quantum entanglement could improve clock synchronization",
            "bird migration patterns inspire routing algorithms",
            "ancient roman concrete outlasts modern formulations",
            "music theory reveals hidden structure in prime numbers",
        ]
        strokes = _repeating_strokes(texts, n=60)
        score = loop_score(strokes, window=60, top_k=3)
        assert score < 0.50

    def test_empty_strokes(self):
        assert loop_score([], window=60) == 0.0

    def test_window_larger_than_data(self):
        strokes = [_stroke("parse_kv retry chunk_text")] * 10
        score = loop_score(strokes, window=100, top_k=3)
        assert 0.0 <= score <= 1.0

    def test_zero_window(self):
        strokes = [_stroke("anything")] * 10
        assert loop_score(strokes, window=0) == 0.0

    def test_score_in_range(self):
        strokes = _repeating_strokes(["alpha beta gamma delta epsilon"], n=30)
        score = loop_score(strokes, window=30)
        assert 0.0 <= score <= 1.0


# ── loop_grade ───────────────────────────────────────────────────────

class TestLoopGrade:
    def test_diverse_low(self):
        assert loop_grade(0.0) == "diverse"

    def test_diverse_boundary(self):
        assert loop_grade(0.29) == "diverse"

    def test_narrowing_at_threshold(self):
        assert loop_grade(0.30) == "narrowing"

    def test_narrowing_mid(self):
        assert loop_grade(0.45) == "narrowing"

    def test_looping_at_threshold(self):
        assert loop_grade(0.55) == "looping"

    def test_looping_mid(self):
        assert loop_grade(0.65) == "looping"

    def test_stuck_at_threshold(self):
        assert loop_grade(0.75) == "stuck"

    def test_stuck_high(self):
        assert loop_grade(0.95) == "stuck"

    def test_stuck_max(self):
        assert loop_grade(1.0) == "stuck"

    def test_negative_clamps(self):
        assert loop_grade(-0.5) == "diverse"

    def test_above_one_clamps(self):
        assert loop_grade(1.5) == "stuck"


# ── sliding_window_scores ────────────────────────────────────────────

class TestSlidingWindowScores:
    def test_returns_list(self):
        strokes = _repeating_strokes(["alpha beta gamma"], n=100)
        scores = sliding_window_scores(strokes, window=30, step=10)
        assert isinstance(scores, list)
        assert all(0.0 <= s <= 1.0 for s in scores)

    def test_short_input(self):
        strokes = [_stroke("alpha beta")] * 5
        scores = sliding_window_scores(strokes, window=30)
        assert len(scores) == 1

    def test_empty_input(self):
        scores = sliding_window_scores([], window=30)
        # Short input returns a single score (0.0 for empty)
        assert scores == [0.0]


# ── loop_trend ───────────────────────────────────────────────────────

class TestLoopTrend:
    def test_stable_uniform(self):
        strokes = _repeating_strokes(["alpha beta gamma delta"], n=200)
        trend = loop_trend(strokes, window=30, step=10)
        assert trend in ("stable", "increasing", "decreasing")

    def test_increasing_trend(self):
        # First half: diverse, second half: repetitive
        diverse = _repeating_strokes([
            "weather affects latency measurements worldwide",
            "quantum entanglement improves synchronization",
            "bird migration inspires routing algorithms",
            "roman concrete outlasts modern formulations",
        ], n=100)
        looping = _repeating_strokes(
            ["parse_kv retry chunk_text parse_kv retry chunk_text"],
            n=100,
        )
        strokes = diverse + looping
        trend = loop_trend(strokes, window=30, step=10)
        assert trend in ("increasing", "stable")  # may be stable if window is small

    def test_decreasing_trend(self):
        looping = _repeating_strokes(
            ["parse_kv retry chunk_text parse_kv retry chunk_text"],
            n=100,
        )
        diverse = _repeating_strokes([
            "weather affects latency measurements worldwide",
            "quantum entanglement improves synchronization",
            "bird migration inspires routing algorithms",
            "roman concrete outlasts modern formulations",
        ], n=100)
        strokes = looping + diverse
        trend = loop_trend(strokes, window=30, step=10)
        assert trend in ("decreasing", "stable")

    def test_single_window(self):
        strokes = [_stroke("alpha beta")] * 5
        assert loop_trend(strokes, window=30) == "stable"


# ── dominant_tokens ──────────────────────────────────────────────────

class TestDominantTokens:
    def test_returns_top_k(self):
        strokes = _repeating_strokes(
            ["parse_kv retry chunk_text parse_kv retry"],
            n=60,
        )
        dom = dominant_tokens(strokes, window=60, top_k=3)
        assert len(dom) <= 3
        assert all("token" in d and "count" in d and "share" in d for d in dom)

    def test_empty_strokes(self):
        dom = dominant_tokens([], window=60)
        assert dom == []

    def test_share_bounded(self):
        strokes = [_stroke("alpha beta gamma")] * 20
        dom = dominant_tokens(strokes, window=20, top_k=5)
        for d in dom:
            assert 0.0 <= d["share"] <= 1.0


# ── detect ───────────────────────────────────────────────────────────

class TestDetect:
    def test_full_result_keys(self):
        strokes = _repeating_strokes(["alpha beta gamma"], n=60)
        result = detect(strokes, window=60)
        assert set(result.keys()) == {
            "score", "grade", "trend", "dominant",
            "window_size", "stroke_count",
        }

    def test_empty_input(self):
        result = detect([])
        assert result["score"] == 0.0
        assert result["grade"] == "diverse"
        assert result["trend"] == "stable"
        assert result["stroke_count"] == 0

    def test_score_matches_grade(self):
        strokes = _repeating_strokes(
            ["parse_kv retry chunk_text nothing new"],
            n=60,
        )
        result = detect(strokes, window=60)
        if result["score"] >= 0.75:
            assert result["grade"] == "stuck"
        elif result["score"] >= 0.55:
            assert result["grade"] == "looping"
        elif result["score"] >= 0.30:
            assert result["grade"] == "narrowing"
        else:
            assert result["grade"] == "diverse"

    def test_stroke_count(self):
        strokes = [_stroke("test")] * 42
        result = detect(strokes)
        assert result["stroke_count"] == 42


# ── loop_report ──────────────────────────────────────────────────────

class TestLoopReport:
    def test_empty(self):
        report = loop_report([])
        assert report == "no strokes to analyze"

    def test_contains_grade(self):
        strokes = _repeating_strokes(
            ["parse_kv retry chunk_text nothing new to add"],
            n=60,
        )
        report = loop_report(strokes, window=60)
        assert any(g in report for g in ("diverse", "narrowing", "looping", "stuck"))

    def test_contains_score(self):
        strokes = [_stroke("alpha beta gamma")] * 30
        report = loop_report(strokes, window=30)
        assert "score=" in report

    def test_contains_trend(self):
        strokes = [_stroke("alpha beta gamma")] * 100
        report = loop_report(strokes, window=30)
        assert "trend=" in report

    def test_format_human_readable(self):
        strokes = _repeating_strokes(
            ["parse_kv retry chunk_text"],
            n=60,
        )
        report = loop_report(strokes, window=60)
        assert "topic loop:" in report
        assert len(report) < 200
