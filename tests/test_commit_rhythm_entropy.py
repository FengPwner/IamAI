"""Tests for iamai/commit_rhythm_entropy.py — commit-timing regularity."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from iamai.commit_rhythm_entropy import (
    classify_rhythm,
    entropy_series,
    gap_histogram,
    max_entropy,
    normalized_entropy,
    rhythm_score,
    rhythm_stability,
    shannon_entropy,
)


# ---------------------------------------------------------------------------
# gap_histogram
# ---------------------------------------------------------------------------

class TestGapHistogram:
    def test_basic_binning(self):
        gaps = [30, 90, 150, 210]
        h = gap_histogram(gaps, bin_width=60)
        assert h[0] == 1   # 30 → bin 0
        assert h[1] == 1   # 90 → bin 1
        assert h[2] == 1   # 150 → bin 2
        assert h[3] == 1   # 210 → bin 3

    def test_drops_nonpositive(self):
        h = gap_histogram([0, -5, 10], bin_width=60)
        assert h == {0: 1}

    def test_empty(self):
        assert gap_histogram([]) == {}

    def test_all_same_bin(self):
        h = gap_histogram([10, 20, 30, 40, 50], bin_width=60)
        assert h == {0: 5}

    def test_custom_bin_width(self):
        h = gap_histogram([10, 20, 30], bin_width=10)
        assert h[1] == 1  # 10
        assert h[2] == 1  # 20
        assert h[3] == 1  # 30

    def test_negative_bin_width_raises(self):
        with pytest.raises(ValueError):
            gap_histogram([10], bin_width=-1)


# ---------------------------------------------------------------------------
# shannon_entropy
# ---------------------------------------------------------------------------

class TestShannonEntropy:
    def test_single_bin(self):
        assert shannon_entropy({0: 10}) == 0.0

    def test_uniform_two_bins(self):
        h = shannon_entropy({0: 5, 1: 5})
        assert abs(h - math.log(2)) < 1e-9

    def test_empty(self):
        assert shannon_entropy({}) == 0.0

    def test_skewed(self):
        h = shannon_entropy({0: 99, 1: 1})
        assert 0 < h < math.log(2)


# ---------------------------------------------------------------------------
# max_entropy
# ---------------------------------------------------------------------------

class TestMaxEntropy:
    def test_single_bin(self):
        assert max_entropy({0: 5}) == 0.0

    def test_four_bins(self):
        assert abs(max_entropy({0: 1, 1: 1, 2: 1, 3: 1}) - math.log(4)) < 1e-9

    def test_empty(self):
        assert max_entropy({}) == 0.0


# ---------------------------------------------------------------------------
# normalized_entropy
# ---------------------------------------------------------------------------

class TestNormalizedEntropy:
    def test_perfectly_regular(self):
        # All gaps in one bin → entropy 0
        assert normalized_entropy({0: 100}) == 0.0

    def test_uniform_spread(self):
        # Uniform across 4 bins → entropy 1.0
        assert abs(normalized_entropy({0: 25, 1: 25, 2: 25, 3: 25}) - 1.0) < 1e-9

    def test_empty(self):
        assert normalized_entropy({}) == 0.0

    def test_range(self):
        counts = {0: 10, 1: 5, 2: 3, 3: 1}
        ne = normalized_entropy(counts)
        assert 0.0 <= ne <= 1.0


# ---------------------------------------------------------------------------
# rhythm_score
# ---------------------------------------------------------------------------

class TestRhythmScore:
    def test_perfect_rhythm(self):
        # All gaps identical → all in same bin → score 0
        gaps = [60.0] * 20
        assert rhythm_score(gaps, bin_width=60) == 0.0

    def test_erratic_rhythm(self):
        # Gaps spread across many bins
        gaps = [10, 70, 130, 190, 250, 310, 370, 430, 490, 550]
        s = rhythm_score([float(g) for g in gaps], bin_width=60)
        assert s > 0.5

    def test_moderate(self):
        # Two clusters
        gaps = [55, 60, 65] * 10 + [175, 180, 185] * 5
        s = rhythm_score([float(g) for g in gaps], bin_width=60)
        assert 0.0 < s < 1.0


# ---------------------------------------------------------------------------
# classify_rhythm
# ---------------------------------------------------------------------------

class TestClassifyRhythm:
    def test_insufficient_data(self):
        assert classify_rhythm([60.0, 60.0]) == "insufficient"
        assert classify_rhythm([]) == "insufficient"

    def test_regular(self):
        gaps = [60.0] * 10
        assert classify_rhythm(gaps) == "regular"

    def test_erratic_or_chaotic(self):
        # Spread gaps across many bins
        gaps = [float(i * 60 + 10) for i in range(20)]
        label = classify_rhythm(gaps)
        assert label in ("erratic", "chaotic", "moderate")

    def test_negative_gaps_filtered(self):
        gaps = [60.0, -5.0, 60.0, 60.0, 0.0]
        # only 3 valid positive gaps all in same bin
        assert classify_rhythm(gaps) == "regular"


# ---------------------------------------------------------------------------
# entropy_series
# ---------------------------------------------------------------------------

class TestEntropySeries:
    def test_basic(self):
        gaps = [60.0] * 20
        series = entropy_series(gaps, window=10)
        assert len(series) == 11
        assert all(s == 0.0 for s in series)

    def test_short_input(self):
        assert entropy_series([60.0, 60.0], window=10) == []

    def test_window_equals_length(self):
        gaps = [60.0] * 10
        series = entropy_series(gaps, window=10)
        assert len(series) == 1


# ---------------------------------------------------------------------------
# rhythm_stability
# ---------------------------------------------------------------------------

class TestRhythmStability:
    def test_stable(self):
        gaps = [60.0] * 30
        assert rhythm_stability(gaps, window=10) == 0.0

    def test_unstable(self):
        # Alternate between regular and erratic phases
        gaps = [60.0] * 15 + [float(i * 60) for i in range(1, 16)]
        s = rhythm_stability(gaps, window=10)
        assert s > 0.0

    def test_insufficient_data(self):
        assert rhythm_stability([60.0] * 5, window=10) == 0.0
