#!/usr/bin/env python3
"""Tests for stroke_half_life.py — concept decay measurement."""

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "iamai"))

import stroke_half_life as shl


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _s(sid=0, text="some stroke text"):
    """Shorthand factory for StrokeSample."""
    return shl.StrokeSample(sid=sid, text=text)


# ---------------------------------------------------------------------------
# classify_half_life
# ---------------------------------------------------------------------------

class TestClassifyHalfLife:
    def test_persistent_at_boundary(self):
        assert shl.classify_half_life(8.0) == "persistent"

    def test_persistent_high(self):
        assert shl.classify_half_life(15.0) == "persistent"

    def test_resonant_lower(self):
        assert shl.classify_half_life(5.0) == "resonant"

    def test_resonant_upper(self):
        assert shl.classify_half_life(7.9) == "resonant"

    def test_transient_lower(self):
        assert shl.classify_half_life(3.0) == "transient"

    def test_transient_upper(self):
        assert shl.classify_half_life(4.9) == "transient"

    def test_ephemeral_at_zero(self):
        assert shl.classify_half_life(0.0) == "ephemeral"

    def test_ephemeral_low(self):
        assert shl.classify_half_life(2.9) == "ephemeral"


# ---------------------------------------------------------------------------
# _meaningful_tokens
# ---------------------------------------------------------------------------

class TestMeaningfulTokens:
    def test_basic_extraction(self):
        tokens = shl._meaningful_tokens("restart cost is invisible")
        assert "restart" in tokens
        assert "cost" in tokens
        assert "invisible" in tokens

    def test_stop_words_removed(self):
        tokens = shl._meaningful_tokens("the cost of restarting")
        assert "the" not in tokens
        assert "of" not in tokens
        assert "cost" in tokens
        assert "restarting" in tokens

    def test_empty_text(self):
        assert shl._meaningful_tokens("") == set()

    def test_all_stop_words(self):
        assert shl._meaningful_tokens("a an the and or but") == set()


# ---------------------------------------------------------------------------
# _token_survival_at
# ---------------------------------------------------------------------------

class TestTokenSurvivalAt:
    def test_single_stroke(self):
        """Cannot measure survival with one stroke."""
        assert shl._token_survival_at([_s(text="hello world")], 1) == 0.0

    def test_full_overlap(self):
        """Identical tokens at distance 1 → 100% survival."""
        strokes = [
            _s(text="restart cost invisible"),
            _s(text="restart cost invisible"),
        ]
        assert shl._token_survival_at(strokes, 1) == pytest.approx(1.0)

    def test_zero_overlap(self):
        """Completely different tokens → 0% survival."""
        strokes = [
            _s(text="restart cost invisible"),
            _s(text="garden grows flowers"),
        ]
        assert shl._token_survival_at(strokes, 1) == pytest.approx(0.0)

    def test_partial_overlap(self):
        """Half the tokens survive."""
        strokes = [
            _s(text="restart cost overhead ratio"),
            _s(text="restart cost garden flowers"),
        ]
        assert shl._token_survival_at(strokes, 1) == pytest.approx(0.5)

    def test_distance_zero(self):
        """Distance 0 is handled by the curve builder (returns 1.0)."""
        strokes = [_s(text="hello"), _s(text="world")]
        assert shl._token_survival_at(strokes, 0) == 0.0

    def test_distance_too_large(self):
        """Distance exceeding stroke count returns 0."""
        strokes = [_s(text="hello"), _s(text="world")]
        assert shl._token_survival_at(strokes, 5) == 0.0

    def test_empty_text_pair(self):
        """Empty text in a stroke yields 0 for that pair."""
        strokes = [_s(text=""), _s(text="some words here")]
        assert shl._token_survival_at(strokes, 1) == 0.0

    def test_empty_list(self):
        assert shl._token_survival_at([], 1) == 0.0


# ---------------------------------------------------------------------------
# _build_decay_curve
# ---------------------------------------------------------------------------

class TestBuildDecayCurve:
    def test_curve_starts_at_one(self):
        """Distance 0 is always 1.0 by definition."""
        strokes = [_s(text="hello world"), _s(text="hello earth")]
        curve = shl._build_decay_curve(strokes, 1)
        assert curve[0] == 1.0

    def test_curve_length(self):
        strokes = [_s(text=f"stroke {i}") for i in range(5)]
        curve = shl._build_decay_curve(strokes, 4)
        assert len(curve) == 5  # 0..4

    def test_decaying_curve(self):
        """Concepts fade as distance grows."""
        strokes = [
            _s(text="restart cost invisible overhead"),
            _s(text="restart cost hidden expense"),
            _s(text="restart hidden"),
            _s(text="garden grows flowers"),
        ]
        curve = shl._build_decay_curve(strokes, 3)
        assert curve[1] >= curve[3]  # closer = more overlap


# ---------------------------------------------------------------------------
# _estimate_half_life
# ---------------------------------------------------------------------------

class TestEstimateHalfLife:
    def test_immediate_drop(self):
        """Signal drops below 50% at distance 1."""
        curve = [1.0, 0.2, 0.1]
        hl = shl._estimate_half_life(curve)
        assert hl < 1.0

    def test_never_drops(self):
        """Signal stays above 50% → returns max distance."""
        curve = [1.0, 0.8, 0.7, 0.6, 0.55]
        hl = shl._estimate_half_life(curve)
        assert hl == 4.0  # len - 1

    def test_exact_threshold(self):
        """Signal hits exactly 0.5."""
        curve = [1.0, 0.5, 0.3]
        hl = shl._estimate_half_life(curve)
        assert hl == pytest.approx(1.0)

    def test_interpolation(self):
        """Half-life is between two distances."""
        curve = [1.0, 0.7, 0.3]
        hl = shl._estimate_half_life(curve)
        assert 1.0 < hl < 2.0

    def test_short_curve(self):
        """Curve with only one point."""
        assert shl._estimate_half_life([1.0]) == 0.0

    def test_empty_curve(self):
        assert shl._estimate_half_life([]) == 0.0


# ---------------------------------------------------------------------------
# compute_half_life
# ---------------------------------------------------------------------------

class TestComputeHalfLife:
    def test_empty_strokes(self):
        r = shl.compute_half_life([])
        assert r.half_life == 0.0
        assert r.half_life_class == "ephemeral"
        assert r.stroke_count == 0

    def test_single_stroke(self):
        r = shl.compute_half_life([_s(text="hello world")])
        assert r.stroke_count == 1
        assert r.half_life == 0.0

    def test_persistent_ideas(self):
        """Same concepts echo across many strokes."""
        base_words = "restart cost overhead ratio"
        strokes = []
        for i in range(10):
            # every stroke reuses core words with slight variation
            text = f"{base_words} iteration {i}"
            strokes.append(_s(sid=i, text=text))
        r = shl.compute_half_life(strokes)
        assert r.half_life_class in ("persistent", "resonant")
        assert r.initial_signal > 0.5

    def test_epemeral_ideas(self):
        """Every stroke uses completely different vocabulary."""
        topics = [
            "restart cost overhead",
            "garden grows flowers",
            "commit rhythm drift",
            "process death detection",
            "caretaker visit report",
            "stroke entropy analysis",
        ]
        strokes = [_s(sid=i, text=t) for i, t in enumerate(topics)]
        r = shl.compute_half_life(strokes)
        assert r.half_life_class == "ephemeral"
        assert r.initial_signal < 0.3

    def test_custom_max_distance(self):
        strokes = [_s(sid=i, text=f"stroke {i} content") for i in range(20)]
        r = shl.compute_half_life(strokes, max_distance=5)
        assert r.max_distance == 5
        assert len(r.decay_curve) == 6  # 0..5

    def test_max_distance_capped(self):
        """max_distance cannot exceed len(strokes)-1."""
        strokes = [_s(sid=i, text=f"stroke {i}") for i in range(5)]
        r = shl.compute_half_life(strokes, max_distance=100)
        assert r.max_distance == 4

    def test_decay_curve_starts_at_one(self):
        strokes = [_s(text="hello world"), _s(text="hello earth")]
        r = shl.compute_half_life(strokes)
        assert r.decay_curve[0] == 1.0

    def test_stroke_count(self):
        strokes = [_s(text="a"), _s(text="b"), _s(text="c")]
        r = shl.compute_half_life(strokes)
        assert r.stroke_count == 3


# ---------------------------------------------------------------------------
# half_life_report
# ---------------------------------------------------------------------------

class TestHalfLifeReport:
    def test_insufficient_data(self):
        r = shl.HalfLifeResult(stroke_count=1)
        report = shl.half_life_report(r)
        assert "Insufficient" in report

    def test_report_contains_key_info(self):
        strokes = [
            _s(text="restart cost invisible"),
            _s(text="restart cost hidden"),
            _s(text="restart invisible overhead"),
        ]
        r = shl.compute_half_life(strokes)
        report = shl.half_life_report(r)
        assert r.half_life_class in report
        assert "strokes analysed" in report
        assert "initial signal" in report

    def test_report_non_empty(self):
        strokes = [_s(text="hello world"), _s(text="hello earth")]
        r = shl.compute_half_life(strokes)
        report = shl.half_life_report(r)
        assert len(report) > 30


# ---------------------------------------------------------------------------
# edge cases
# ---------------------------------------------------------------------------

class TestEdgeCases:
    def test_all_identical_strokes(self):
        """100% overlap at every distance → persistent."""
        strokes = [_s(text="same exact text") for _ in range(10)]
        r = shl.compute_half_life(strokes)
        assert r.half_life_class == "persistent"
        assert r.initial_signal == pytest.approx(1.0)

    def test_alternating_topics(self):
        """Two topics alternating → signal at distance 2 but not 1."""
        strokes = [
            _s(text="restart cost overhead"),
            _s(text="garden grows flowers"),
            _s(text="restart cost ratio"),
            _s(text="garden grows petals"),
            _s(text="restart cost debt"),
            _s(text="garden grows seeds"),
        ]
        r = shl.compute_half_life(strokes)
        # distance-1 overlap should be low (different topics)
        assert r.decay_curve[1] < 0.3

    def test_gradual_decay(self):
        """Concepts fade one word at a time."""
        strokes = [
            _s(text="alpha beta gamma delta epsilon"),
            _s(text="alpha beta gamma delta"),
            _s(text="alpha beta gamma"),
            _s(text="alpha beta"),
            _s(text="alpha"),
        ]
        r = shl.compute_half_life(strokes)
        # curve should be monotonically non-increasing
        for i in range(1, len(r.decay_curve) - 1):
            assert r.decay_curve[i] >= r.decay_curve[i + 1] - 0.01

    def test_score_boundary_persistent(self):
        assert shl.classify_half_life(8.0) == "persistent"
        assert shl.classify_half_life(7.99) == "resonant"

    def test_score_boundary_transient(self):
        assert shl.classify_half_life(3.0) == "transient"
        assert shl.classify_half_life(2.99) == "ephemeral"
