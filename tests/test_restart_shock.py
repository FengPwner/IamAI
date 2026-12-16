"""Tests for iamai/restart_shock.py — post-restart behavioral deviation."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from iamai.restart_shock import (
    cadence_ratio,
    classify_cadence_shock,
    classify_topic_shock,
    classify_vocabulary_shock,
    cosine_similarity,
    shock_report,
    type_token_ratio,
    vocabulary_drop,
)


# ---------------------------------------------------------------------------
# cadence_ratio
# ---------------------------------------------------------------------------

class TestCadenceRatio:
    def test_no_shock(self):
        assert cadence_ratio([15.0, 15.0, 15.0], [15.0, 15.0, 15.0]) == 1.0

    def test_mild_shock(self):
        ratio = cadence_ratio([15.0, 15.0], [20.0, 22.0])
        assert 1.3 < ratio < 1.5

    def test_severe_shock(self):
        ratio = cadence_ratio([15.0], [45.0])
        assert ratio == 3.0

    def test_empty_pre(self):
        assert cadence_ratio([], [10.0]) == 1.0

    def test_empty_post(self):
        assert cadence_ratio([10.0], []) == 0.0

    def test_both_empty(self):
        assert cadence_ratio([], []) == 1.0

    def test_zero_pre_values(self):
        assert cadence_ratio([0.0, 0.0], [5.0]) == 1.0


# ---------------------------------------------------------------------------
# classify_cadence_shock
# ---------------------------------------------------------------------------

class TestClassifyCadenceShock:
    def test_normal(self):
        assert classify_cadence_shock(1.0) == "normal"

    def test_normal_boundary(self):
        assert classify_cadence_shock(1.5) == "normal"

    def test_elevated(self):
        assert classify_cadence_shock(1.6) == "elevated"

    def test_elevated_boundary(self):
        assert classify_cadence_shock(2.0) == "elevated"

    def test_critical(self):
        assert classify_cadence_shock(2.1) == "critical"

    def test_very_high(self):
        assert classify_cadence_shock(10.0) == "critical"


# ---------------------------------------------------------------------------
# type_token_ratio
# ---------------------------------------------------------------------------

class TestTypeTokenRatio:
    def test_all_unique(self):
        assert type_token_ratio("alpha beta gamma delta") == 1.0

    def test_repeated(self):
        ttr = type_token_ratio("alpha beta alpha beta")
        assert ttr == 0.5

    def test_empty(self):
        assert type_token_ratio("") == 0.0

    def test_stopwords_removed(self):
        # "the the the" → all stopwords → 0 tokens
        assert type_token_ratio("the the the") == 0.0

    def test_mixed_case(self):
        # all lowercase to "alpha", 3 occurrences → unique=1, total=3
        ttr = type_token_ratio("Alpha ALPHA alpha")
        assert ttr == pytest.approx(1.0 / 3.0)


# ---------------------------------------------------------------------------
# vocabulary_drop
# ---------------------------------------------------------------------------

class TestVocabularyDrop:
    def test_no_drop(self):
        assert vocabulary_drop(0.8, 0.8) == 1.0

    def test_mild_drop(self):
        ratio = vocabulary_drop(0.8, 0.6)
        assert 0.7 < ratio < 0.8

    def test_severe_drop(self):
        ratio = vocabulary_drop(0.8, 0.3)
        assert ratio < 0.5

    def test_zero_pre(self):
        assert vocabulary_drop(0.0, 0.5) == 1.0


# ---------------------------------------------------------------------------
# classify_vocabulary_shock
# ---------------------------------------------------------------------------

class TestClassifyVocabularyShock:
    def test_normal(self):
        assert classify_vocabulary_shock(0.8) == "normal"

    def test_normal_boundary(self):
        assert classify_vocabulary_shock(0.7) == "normal"

    def test_transient(self):
        assert classify_vocabulary_shock(0.6) == "transient"

    def test_transient_boundary(self):
        assert classify_vocabulary_shock(0.5) == "transient"

    def test_collapse(self):
        assert classify_vocabulary_shock(0.4) == "collapse"

    def test_zero(self):
        assert classify_vocabulary_shock(0.0) == "collapse"


# ---------------------------------------------------------------------------
# cosine_similarity
# ---------------------------------------------------------------------------

class TestCosineSimilarity:
    def test_identical(self):
        text = "the writer process cadence rhythm"
        assert cosine_similarity(text, text) == pytest.approx(1.0)

    def test_completely_different(self):
        a = "quantum physics particle wave"
        b = "cooking recipe ingredient flavor"
        assert cosine_similarity(a, b) == 0.0

    def test_partial_overlap(self):
        a = "writer process cadence rhythm stroke"
        b = "writer process restart shock recovery"
        sim = cosine_similarity(a, b)
        assert 0.2 < sim < 0.8

    def test_empty_a(self):
        assert cosine_similarity("", "hello world") == 0.0

    def test_empty_b(self):
        assert cosine_similarity("hello world", "") == 0.0

    def test_both_empty(self):
        assert cosine_similarity("", "") == 0.0


# ---------------------------------------------------------------------------
# classify_topic_shock
# ---------------------------------------------------------------------------

class TestClassifyTopicShock:
    def test_continuous(self):
        assert classify_topic_shock(0.5) == "continuous"

    def test_continuous_boundary(self):
        assert classify_topic_shock(0.4) == "continuous"

    def test_drift(self):
        assert classify_topic_shock(0.3) == "drift"

    def test_drift_boundary(self):
        assert classify_topic_shock(0.2) == "drift"

    def test_disconnect(self):
        assert classify_topic_shock(0.1) == "disconnect"

    def test_zero(self):
        assert classify_topic_shock(0.0) == "disconnect"


# ---------------------------------------------------------------------------
# shock_report
# ---------------------------------------------------------------------------

class TestShockReport:
    def test_recovered(self):
        report = shock_report(
            pre_gaps=[15.0, 15.0],
            post_gaps=[16.0, 17.0],
            pre_ttr=0.8,
            post_ttr=0.75,
            pre_text="writer cadence rhythm process",
            post_text="writer cadence rhythm process",
        )
        assert report["overall"] == "recovered"
        assert report["cadence"]["severity"] == "normal"

    def test_shocked(self):
        report = shock_report(
            pre_gaps=[15.0],
            post_gaps=[25.0],
            pre_ttr=0.8,
            post_ttr=0.5,
            pre_text="writer cadence rhythm process stroke",
            post_text="writer cadence restart recovery shock",
        )
        assert report["overall"] == "shocked"

    def test_failed(self):
        report = shock_report(
            pre_gaps=[15.0],
            post_gaps=[50.0],
            pre_ttr=0.8,
            post_ttr=0.2,
            pre_text="writer cadence rhythm process stroke",
            post_text="banana monkey jungle",
        )
        assert report["overall"] == "failed"

    def test_report_keys(self):
        report = shock_report([15.0], [15.0], 0.8, 0.8, "a b c", "a b c")
        assert "cadence" in report
        assert "vocabulary" in report
        assert "topic" in report
        assert "overall" in report
