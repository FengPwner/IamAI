"""Tests for iamai.content_saturation."""

from __future__ import annotations

import pytest

from iamai.content_saturation import (
    _char_ngrams,
    _content_hash,
    _token_set,
    classify,
    diminishing_returns,
    ngram_overlap,
    novel_token_proportion,
    saturation_report,
    uniqueness_ratio,
)


# ---------------------------------------------------------------------------
# _char_ngrams
# ---------------------------------------------------------------------------

class TestCharNgrams:
    def test_basic(self):
        assert _char_ngrams("hello", 4) == ["hell", "ello"]

    def test_short_string(self):
        assert _char_ngrams("hi", 4) == []

    def test_exact_length(self):
        assert _char_ngrams("test", 4) == ["test"]

    def test_empty(self):
        assert _char_ngrams("", 4) == []

    def test_single_ngram(self):
        assert _char_ngrams("ab", 2) == ["ab"]

    def test_case_normalised(self):
        assert _char_ngrams("Hello", 4) == ["hell", "ello"]

    def test_whitespace_preserved(self):
        ngrams = _char_ngrams("a b c", 3)
        assert "a b" in ngrams


# ---------------------------------------------------------------------------
# _content_hash
# ---------------------------------------------------------------------------

class TestContentHash:
    def test_same_content_same_hash(self):
        assert _content_hash("hello world") == _content_hash("hello world")

    def test_whitespace_normalised(self):
        assert _content_hash("hello  world") == _content_hash("hello world")

    def test_different_content(self):
        assert _content_hash("hello") != _content_hash("world")

    def test_hash_length(self):
        assert len(_content_hash("anything")) == 16


# ---------------------------------------------------------------------------
# _token_set
# ---------------------------------------------------------------------------

class TestTokenSet:
    def test_basic(self):
        assert _token_set("Hello World hello") == {"hello", "world"}

    def test_empty(self):
        assert _token_set("") == set()

    def test_single(self):
        assert _token_set("word") == {"word"}


# ---------------------------------------------------------------------------
# ngram_overlap
# ---------------------------------------------------------------------------

class TestNgramOverlap:
    def test_no_overlap(self):
        recent = ["abcdefgh"]
        historical = ["xyzuvwqp"]
        assert ngram_overlap(recent, historical, 4) == 0.0

    def test_full_overlap(self):
        text = "the quick brown fox jumps over the lazy dog"
        assert ngram_overlap([text], [text], 4) == 1.0

    def test_partial_overlap(self):
        recent = ["the cat sat on the mat"]
        historical = ["the dog ran on the grass"]
        # "the " and " on " will overlap
        ov = ngram_overlap(recent, historical, 4)
        assert 0.0 < ov < 1.0

    def test_empty_recent(self):
        assert ngram_overlap([], ["some history"], 4) == 0.0

    def test_empty_historical(self):
        # All recent n-grams are "novel" → 0 overlap
        assert ngram_overlap(["fresh content here"], [], 4) == 0.0

    def test_both_empty(self):
        assert ngram_overlap([], [], 4) == 0.0

    def test_short_strings_no_ngrams(self):
        assert ngram_overlap(["ab"], ["cd"], 4) == 0.0

    def test_custom_n(self):
        recent = ["abcdef"]
        historical = ["abcxyz"]
        ov = ngram_overlap(recent, historical, 3)
        assert ov > 0  # "abc" overlaps


# ---------------------------------------------------------------------------
# uniqueness_ratio
# ---------------------------------------------------------------------------

class TestUniquenessRatio:
    def test_all_unique(self):
        strokes = ["alpha", "bravo", "charlie"]
        assert uniqueness_ratio(strokes) == 1.0

    def test_all_identical(self):
        strokes = ["same text"] * 5
        assert uniqueness_ratio(strokes) == pytest.approx(1 / 5)

    def test_some_duplicates(self):
        strokes = ["a", "b", "a", "c"]
        assert uniqueness_ratio(strokes) == 0.75

    def test_empty(self):
        assert uniqueness_ratio([]) == 0.0

    def test_single(self):
        assert uniqueness_ratio(["only one"]) == 1.0

    def test_whitespace_normalised_duplicates(self):
        strokes = ["hello  world", "hello world"]
        # Same content after normalisation → only first is unique
        assert uniqueness_ratio(strokes) == 0.5


# ---------------------------------------------------------------------------
# novel_token_proportion
# ---------------------------------------------------------------------------

class TestNovelTokenProportion:
    def test_all_novel(self):
        assert novel_token_proportion("new words here", set()) == 1.0

    def test_all_known(self):
        known = {"old", "words", "here"}
        assert novel_token_proportion("old words here", known) == 0.0

    def test_mixed(self):
        known = {"old", "words"}
        # "new" is novel, "old" and "words" are known → 1/3
        assert novel_token_proportion("new old words", known) == pytest.approx(1 / 3)

    def test_empty_stroke(self):
        assert novel_token_proportion("", {"anything"}) == 0.0

    def test_empty_known(self):
        assert novel_token_proportion("some text", set()) == 1.0


# ---------------------------------------------------------------------------
# diminishing_returns
# ---------------------------------------------------------------------------

class TestDiminishingReturns:
    def test_identical_strokes(self):
        # After the first stroke, all subsequent ones add nothing
        strokes = ["the same text repeated"] * 5
        dr = diminishing_returns(strokes, window=3)
        assert dr == pytest.approx(0.0)

    def test_each_stroke_unique(self):
        strokes = ["alpha one", "bravo two", "charlie three", "delta four", "echo five"]
        dr = diminishing_returns(strokes, window=5)
        # Each stroke has entirely new tokens
        assert dr > 0.5

    def test_empty(self):
        assert diminishing_returns([], window=5) == 0.0

    def test_single_stroke(self):
        # Single stroke, all tokens novel
        dr = diminishing_returns(["hello world"], window=5)
        assert dr == 1.0

    def test_window_smaller_than_strokes(self):
        strokes = ["a b", "c d", "e f", "g h", "i j", "k l", "m n", "o p"]
        dr = diminishing_returns(strokes, window=3)
        assert 0.0 < dr <= 1.0

    def test_gradual_saturation(self):
        # First strokes are novel, later ones recycle
        strokes = [
            "alpha bravo charlie",
            "delta echo foxtrot",
            "alpha bravo charlie",  # duplicate
            "alpha bravo charlie",  # duplicate
        ]
        dr = diminishing_returns(strokes, window=4)
        assert dr <= 0.5  # lots of repetition


# ---------------------------------------------------------------------------
# classify
# ---------------------------------------------------------------------------

class TestClassify:
    def test_fresh(self):
        assert classify(0.1, 0.9, 0.5) == "fresh"

    def test_stale(self):
        assert classify(0.9, 0.1, 0.05) == "stale"

    def test_saturated_high_overlap(self):
        assert classify(0.7, 0.6, 0.2) == "saturated"

    def test_saturated_low_uniqueness(self):
        assert classify(0.4, 0.4, 0.3) == "saturated"

    def test_warming(self):
        assert classify(0.4, 0.6, 0.25) == "warming"

    def test_boundary_fresh(self):
        # overlap < 0.3, uniqueness >= 0.8, novelty >= 0.3
        assert classify(0.29, 0.80, 0.30) == "fresh"

    def test_boundary_stale(self):
        # overlap >= 0.8, uniqueness < 0.3
        assert classify(0.80, 0.29, 0.1) == "stale"

    def test_neither_fresh_nor_stale_nor_saturated(self):
        # overlap=0.5, uniqueness=0.6, novelty=0.2
        # overlap < 0.6 and uniqueness >= 0.5 → warming
        assert classify(0.5, 0.6, 0.2) == "warming"


# ---------------------------------------------------------------------------
# saturation_report
# ---------------------------------------------------------------------------

class TestSaturationReport:
    def test_basic_report_keys(self):
        report = saturation_report(
            recent=["new content about testing"],
            historical=["old content about writing"],
        )
        expected_keys = {
            "ngram_overlap",
            "uniqueness",
            "novelty",
            "classification",
            "recent_count",
            "historical_count",
        }
        assert set(report.keys()) == expected_keys

    def test_report_counts(self):
        report = saturation_report(
            recent=["a", "b", "c"],
            historical=["x", "y"],
        )
        assert report["recent_count"] == 3
        assert report["historical_count"] == 2

    def test_report_empty(self):
        report = saturation_report(recent=[], historical=[])
        assert report["ngram_overlap"] == 0.0
        assert report["uniqueness"] == 0.0
        assert report["recent_count"] == 0

    def test_report_classification_present(self):
        report = saturation_report(
            recent=["fresh unique content"],
            historical=["something different entirely"],
        )
        assert report["classification"] in ("fresh", "warming", "saturated", "stale")

    def test_report_rounded(self):
        report = saturation_report(
            recent=["test content here now"],
            historical=["historical data points"],
        )
        # Check that numeric values are rounded to 4 decimal places
        for key in ("ngram_overlap", "uniqueness", "novelty"):
            val = report[key]
            assert val == round(val, 4)

    def test_full_pipeline_fresh(self):
        # Construct data that should classify as "fresh"
        recent = [f"completely novel topic number {i}" for i in range(10)]
        historical = ["unrelated ancient historical data"]
        report = saturation_report(recent, historical)
        # Should be fairly fresh
        assert report["uniqueness"] == 1.0
        assert report["classification"] in ("fresh", "warming")

    def test_full_pipeline_stale(self):
        # All identical strokes → stale
        recent = ["repeated text"] * 10
        historical = ["repeated text"]
        report = saturation_report(recent, historical)
        assert report["uniqueness"] == 0.1
        assert report["classification"] == "stale"
