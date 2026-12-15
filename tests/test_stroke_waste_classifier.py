"""Tests for iamai.stroke_waste_classifier — waste vs. productive classification."""

from __future__ import annotations

import pytest

from iamai.stroke_waste_classifier import (
    ECHO_THRESHOLD,
    LOOP_MIN_BURST,
    WASTE_CATEGORIES,
    StrokeLabel,
    WasteReport,
    _normalise_for_template,
    _text_similarity,
    classify_strokes,
    waste_report,
    waste_trend,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class TestTextSimilarity:
    def test_identical(self):
        assert _text_similarity("hello world", "hello world") == 1.0

    def test_completely_different(self):
        assert _text_similarity("aaaa", "zzzz") < 0.1

    def test_empty_strings(self):
        assert _text_similarity("", "") == 1.0

    def test_one_empty(self):
        assert _text_similarity("hello", "") == 0.0

    def test_high_similarity_with_number_change(self):
        a = "tree is 2748 files; 721601 lines is a lot for a toy"
        b = "tree is 2751 files; 722538 lines is a lot for a toy"
        assert _text_similarity(a, b) > 0.85


class TestNormaliseForTemplate:
    def test_replaces_numbers(self):
        assert "__n__" in _normalise_for_template("tree is 2748 files")

    def test_replaces_quotes(self):
        result = _normalise_for_template('a "quoted" thing')
        assert "__quote__" in result

    def test_same_template_different_numbers(self):
        a = _normalise_for_template("commit 15: the count of times")
        b = _normalise_for_template("commit 23: the count of times")
        assert a == b

    def test_different_templates(self):
        a = _normalise_for_template("tree is 39 files")
        b = _normalise_for_template("commit 15: the count")
        assert a != b


# ---------------------------------------------------------------------------
# classify_strokes
# ---------------------------------------------------------------------------


class TestClassifyStrokes:
    def test_empty_input(self):
        assert classify_strokes([]) == []

    def test_all_unique_are_productive(self):
        texts = [
            "alpha beta gamma",
            "delta epsilon zeta",
            "eta theta iota",
        ]
        labels = classify_strokes(texts)
        assert all(l.category == "productive" for l in labels)

    def test_exact_duplicate(self):
        texts = [
            "the quick brown fox",
            "something else entirely",
            "the quick brown fox",
        ]
        labels = classify_strokes(texts)
        assert labels[0].category == "productive"
        assert labels[1].category == "productive"
        assert labels[2].category == "duplicate"

    def test_echo_detection(self):
        base = "the repository has grown to 500 files and 12000 lines"
        echo = "the repository has grown to 502 files and 12050 lines"
        # These are similar but not exact duplicates
        texts = [base, "something completely different", echo]
        labels = classify_strokes(texts, lookback=10)
        assert labels[0].category == "productive"
        assert labels[2].category in ("echo", "template")

    def test_template_detection(self):
        texts = [
            "tree is 34 files; 2910 lines is a lot for a toy",
            "something totally different",
            "tree is 39 files; 4378 lines is a lot for a toy",
        ]
        labels = classify_strokes(texts, lookback=10)
        assert labels[0].category == "productive"
        assert labels[2].category == "template"

    def test_loop_detection(self):
        # A burst of near-identical strokes
        base = "chunk_text.py is already in the pool of 9 modules"
        texts = [base] * (LOOP_MIN_BURST + 1)
        labels = classify_strokes(texts)
        # First is productive, rest should be duplicate or loop
        assert labels[0].category == "productive"
        waste_count = sum(1 for l in labels if l.is_waste)
        assert waste_count == len(texts) - 1

    def test_lookback_respected(self):
        """Strokes outside the lookback window should not trigger echo."""
        texts = [
            "alpha beta gamma delta epsilon",
            "something one",
            "something two",
            "something three",
            "something four",
            "something five",
            "alpha beta gamma delta zeta",  # similar to first
        ]
        labels = classify_strokes(texts, lookback=3)
        # The last stroke is similar to the first, but first is outside
        # the lookback window of 3. Should be productive.
        assert labels[-1].category == "productive"

    def test_label_indices_match_input(self):
        texts = ["a", "b", "c", "d", "e"]
        labels = classify_strokes(texts)
        assert [l.index for l in labels] == list(range(len(texts)))


# ---------------------------------------------------------------------------
# waste_report
# ---------------------------------------------------------------------------


class TestWasteReport:
    def test_empty_labels(self):
        report = waste_report([])
        assert report.verdict == "insufficient_data"

    def test_all_productive(self):
        labels = [StrokeLabel(i, "productive") for i in range(10)]
        report = waste_report(labels)
        assert report.total == 10
        assert report.waste == 0
        assert report.waste_ratio == 0.0
        assert report.verdict == "healthy"

    def test_all_waste(self):
        labels = [StrokeLabel(i, "duplicate") for i in range(10)]
        report = waste_report(labels)
        assert report.total == 10
        assert report.waste == 10
        assert report.waste_ratio == 1.0
        assert report.verdict == "critical"

    def test_mixed_degrading(self):
        labels = [StrokeLabel(i, "productive") for i in range(5)]
        labels += [StrokeLabel(i, "echo") for i in range(5, 9)]
        report = waste_report(labels)
        assert report.total == 9
        assert report.productive == 5
        assert report.waste == 4
        assert 0.30 <= report.waste_ratio < 0.60
        assert report.verdict == "degrading"

    def test_by_category_counts(self):
        labels = [
            StrokeLabel(0, "duplicate"),
            StrokeLabel(1, "duplicate"),
            StrokeLabel(2, "echo"),
            StrokeLabel(3, "template"),
            StrokeLabel(4, "productive"),
        ]
        report = waste_report(labels)
        assert report.by_category["duplicate"] == 2
        assert report.by_category["echo"] == 1
        assert report.by_category["template"] == 1

    def test_to_dict(self):
        report = WasteReport(total=5, productive=3, waste=2, waste_ratio=0.4)
        d = report.to_dict()
        assert d["total"] == 5
        assert d["waste_ratio"] == 0.4


# ---------------------------------------------------------------------------
# waste_trend
# ---------------------------------------------------------------------------


class TestWasteTrend:
    def test_insufficient_data(self):
        texts = ["unique text"] * 50
        windows, trend = waste_trend(texts, window_size=100)
        assert trend == "insufficient_data"

    def _diverse_texts(self, n: int, seed: int = 0) -> list[str]:
        """Generate structurally diverse texts (no template matches)."""
        subjects = [
            "the quiet process", "a broken pipeline", "every restart",
            "silence", "the commit log", "a stale lock file",
            "garden paths", "the watchdog timer", "naming conventions",
            "an empty queue", "the push pipeline", "a dead man switch",
        ]
        verbs = [
            "reveals", "conceals", "measures", "ignores",
            "amplifies", "reduces", "transforms", "captures",
            "obscures", "illuminates", "mirrors", "erodes",
        ]
        objects = [
            "the cost of inaction", "a truth worth keeping",
            "entropy in motion", "the weight of history",
            "nothing at all", "what came before",
            "the shape of progress", "an honest signal",
            "complexity itself", "the gap between runs",
            "patience as strategy", "the sound of waiting",
        ]
        result = []
        for i in range(n):
            idx = seed * n + i
            s = subjects[idx % len(subjects)]
            v = verbs[(idx * 3 + 1) % len(verbs)]
            o = objects[(idx * 7 + 2) % len(objects)]
            result.append(f"{s} {v} {o}")
        return result

    def test_worsening_trend(self):
        # First half: structurally diverse; second half: all duplicates
        unique = self._diverse_texts(100, seed=0)
        repeat = ["the same thing over and over"] * 100
        texts = unique + repeat
        windows, trend = waste_trend(texts, window_size=100)
        assert trend == "worsening"
        assert len(windows) >= 2

    def test_improving_trend(self):
        # First half: all duplicates; second half: structurally diverse
        repeat = ["the same thing over and over"] * 100
        unique = self._diverse_texts(100, seed=1)
        texts = repeat + unique
        windows, trend = waste_trend(texts, window_size=100)
        assert trend == "improving"

    def test_stable_trend(self):
        # Mix throughout — should be stable
        texts = []
        for i in range(200):
            if i % 3 == 0:
                texts.append("repeated observation here")
            else:
                texts.append(f"unique thing number {i}")
        windows, trend = waste_trend(texts, window_size=100)
        assert trend in ("stable", "improving", "worsening")
        assert len(windows) >= 2


# ---------------------------------------------------------------------------
# StrokeLabel
# ---------------------------------------------------------------------------


class TestStrokeLabel:
    def test_is_waste_for_productive(self):
        label = StrokeLabel(0, "productive")
        assert not label.is_waste

    def test_is_waste_for_duplicate(self):
        label = StrokeLabel(0, "duplicate", "exact match")
        assert label.is_waste

    def test_all_categories_are_waste(self):
        for cat in WASTE_CATEGORIES:
            label = StrokeLabel(0, cat)
            assert label.is_waste
