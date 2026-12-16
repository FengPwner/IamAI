"""Tests for iamai/stroke_diversity.py — stroke-type diversity metrics."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from iamai.stroke_diversity import (
    classify_diversity,
    coverage_ratio,
    diversity_report,
    evenness,
    simpson_diversity,
)


# ---------------------------------------------------------------------------
# simpson_diversity
# ---------------------------------------------------------------------------

class TestSimpsonDiversity:
    def test_empty(self):
        assert simpson_diversity({}) == 0.0

    def test_single_category(self):
        assert simpson_diversity({"metrics": 100}) == 0.0

    def test_two_equal(self):
        result = simpson_diversity({"a": 50, "b": 50})
        assert 0.49 < result < 0.51

    def test_six_equal(self):
        counts = {"a": 10, "b": 10, "c": 10, "d": 10, "e": 10, "f": 10}
        result = simpson_diversity(counts)
        # 1 - D = 1 - (6*90)/(60*59) ≈ 0.8475
        assert 0.84 < result < 0.86

    def test_heavily_skewed(self):
        counts = {"a": 97, "b": 1, "c": 1, "d": 1}
        result = simpson_diversity(counts)
        assert result < 0.1

    def test_single_stroke(self):
        assert simpson_diversity({"a": 1}) == 0.0

    def test_all_zeros(self):
        assert simpson_diversity({"a": 0, "b": 0}) == 0.0


# ---------------------------------------------------------------------------
# coverage_ratio
# ---------------------------------------------------------------------------

class TestCoverageRatio:
    def test_all_present(self):
        counts = {"metrics": 1, "note": 1, "snippet": 1, "thought": 1, "devlog": 1, "garden": 1}
        assert coverage_ratio(counts) == 1.0

    def test_half_present(self):
        counts = {"metrics": 1, "note": 1, "snippet": 1}
        assert coverage_ratio(counts) == 0.5

    def test_none_present(self):
        assert coverage_ratio({}) == 0.0

    def test_empty_categories(self):
        assert coverage_ratio({"a": 1}, categories=[]) == 0.0

    def test_custom_categories(self):
        counts = {"x": 5, "y": 3}
        assert coverage_ratio(counts, categories=["x", "y", "z"]) == pytest.approx(2 / 3)

    def test_extra_keys_ignored(self):
        counts = {"metrics": 1, "note": 1, "unknown": 99}
        assert coverage_ratio(counts) == pytest.approx(2 / 6)


# ---------------------------------------------------------------------------
# evenness
# ---------------------------------------------------------------------------

class TestEvenness:
    def test_empty(self):
        assert evenness({}) == 0.0

    def test_single(self):
        assert evenness({"a": 10}) == 0.0

    def test_perfectly_even(self):
        counts = {"a": 10, "b": 10, "c": 10}
        result = evenness(counts)
        assert 0.99 < result <= 1.0

    def test_uneven(self):
        counts = {"a": 90, "b": 5, "c": 5}
        result = evenness(counts)
        assert 0.3 < result < 0.5

    def test_two_categories_even(self):
        result = evenness({"a": 50, "b": 50})
        assert 0.99 < result <= 1.0


# ---------------------------------------------------------------------------
# classify_diversity
# ---------------------------------------------------------------------------

class TestClassifyDiversity:
    def test_healthy(self):
        assert classify_diversity(0.8, 0.8) == "healthy"

    def test_healthy_boundary(self):
        assert classify_diversity(0.6, 0.5) == "healthy"

    def test_monoculture(self):
        assert classify_diversity(0.1, 0.2) == "monoculture"

    def test_skewed_low_simpson(self):
        assert classify_diversity(0.2, 0.6) == "skewed"

    def test_skewed_low_coverage(self):
        assert classify_diversity(0.7, 0.3) == "skewed"


# ---------------------------------------------------------------------------
# diversity_report
# ---------------------------------------------------------------------------

class TestDiversityReport:
    def test_healthy_report(self):
        counts = {"metrics": 67, "note": 67, "snippet": 67, "thought": 67, "devlog": 66, "garden": 66}
        report = diversity_report(counts)
        assert report["classification"] == "healthy"
        assert report["categories_present"] == 6
        assert report["categories_expected"] == 6
        assert report["total_strokes"] == 400
        assert report["simpson"] > 0.8
        assert report["coverage"] == 1.0

    def test_monoculture_report(self):
        counts = {"metrics": 100}
        report = diversity_report(counts)
        assert report["classification"] == "monoculture"
        assert report["categories_present"] == 1

    def test_empty_report(self):
        report = diversity_report({})
        assert report["total_strokes"] == 0
        assert report["simpson"] == 0.0
        assert report["coverage"] == 0.0
