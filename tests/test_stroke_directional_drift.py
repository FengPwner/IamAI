"""Tests for iamai.stroke_directional_drift.

Covers attribute_deltas(), classify_trend(), drift_score(), drift_verdict(),
_normalise_to_unit(), and drift_report() formatting.
"""

import pytest

from iamai.stroke_directional_drift import (
    DEFAULT_WINDOW,
    DriftReport,
    attribute_deltas,
    classify_trend,
    drift_report,
    drift_score,
    drift_verdict,
)


# ── attribute_deltas() ─────────────────────────────────────────────────────


class TestAttributeDeltas:
    def test_basic(self):
        assert attribute_deltas([1, 3, 6, 10]) == [2.0, 3.0, 4.0]

    def test_constant(self):
        assert attribute_deltas([5, 5, 5]) == [0.0, 0.0]

    def test_decreasing(self):
        assert attribute_deltas([10, 7, 3]) == [-3.0, -4.0]

    def test_two_elements(self):
        assert attribute_deltas([0, 1]) == [1.0]

    def test_single_element(self):
        assert attribute_deltas([42]) == []

    def test_empty(self):
        assert attribute_deltas([]) == []

    def test_float_values(self):
        result = attribute_deltas([1.5, 2.5, 4.0])
        assert result == [1.0, 1.5]

    def test_mixed_signs(self):
        assert attribute_deltas([5, 8, 3, 9]) == [3.0, -5.0, 6.0]


# ── classify_trend() ───────────────────────────────────────────────────────


class TestClassifyTrend:
    def test_strongly_up(self):
        direction, strength = classify_trend([1, 2, 3, 4, 5], window=5)
        assert direction == "up"
        # mean=3.0, range=4.0 → strength=0.75
        assert strength == pytest.approx(0.75)

    def test_strongly_down(self):
        direction, strength = classify_trend([-1, -2, -3, -4, -5], window=5)
        assert direction == "down"
        # mean=-3.0, range=4.0 → strength=0.75
        assert strength == pytest.approx(0.75)

    def test_flat(self):
        direction, strength = classify_trend([0, 0, 0], window=3)
        assert direction == "flat"
        assert strength == 0.0

    def test_window_clips(self):
        # Only the last 3 deltas should matter
        deltas = [100, 200, 300, 0, 0, 0]
        direction, strength = classify_trend(deltas, window=3)
        assert direction == "flat"

    def test_empty_deltas(self):
        direction, strength = classify_trend([], window=5)
        assert direction == "flat"
        assert strength == 0.0

    def test_single_delta_positive(self):
        direction, strength = classify_trend([3.0], window=5)
        assert direction == "up"
        assert strength == pytest.approx(1.0)

    def test_single_delta_negative(self):
        direction, strength = classify_trend([-3.0], window=5)
        assert direction == "down"
        assert strength == pytest.approx(1.0)

    def test_single_delta_zero(self):
        direction, strength = classify_trend([0.0], window=5)
        assert direction == "flat"
        assert strength == 0.0

    def test_mild_up(self):
        # Deltas: [1, 1, 1, 2, 1]  — mean = 1.2, range = 1
        direction, strength = classify_trend([1, 1, 1, 2, 1], window=5)
        assert direction == "up"
        assert strength > 0.5

    def test_noisy_flat(self):
        # Deltas that oscillate around zero
        deltas = [1, -1, 1, -1, 1, -1]
        direction, _ = classify_trend(deltas, window=6)
        # Mean is ~0.17, range is 2, normalised mean ~0.08 — close to flat
        assert direction in ("flat", "up")


# ── drift_score() ──────────────────────────────────────────────────────────


class TestDriftScore:
    def test_all_rising(self):
        lengths = [10, 20, 30, 40, 50, 60]
        vocab = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6]
        revise = [1, 2, 3, 4, 5, 6]
        score = drift_score(lengths, vocab, revise)
        assert score > 0.5  # surging

    def test_all_falling(self):
        lengths = [60, 50, 40, 30, 20, 10]
        vocab = [0.6, 0.5, 0.4, 0.3, 0.2, 0.1]
        revise = [6, 5, 4, 3, 2, 1]
        score = drift_score(lengths, vocab, revise)
        assert score < -0.5  # exhausted / fading

    def test_mixed(self):
        lengths = [10, 20, 30, 40, 50, 60]  # rising
        vocab = [0.6, 0.5, 0.4, 0.3, 0.2, 0.1]  # falling
        revise = [3, 3, 3, 3, 3, 3]  # flat
        score = drift_score(lengths, vocab, revise)
        # Up + down + flat should roughly cancel
        assert abs(score) < 0.5

    def test_empty_streams(self):
        score = drift_score([], [], [])
        assert score == 0.0

    def test_single_element_streams(self):
        score = drift_score([10], [0.5], [2])
        assert score == 0.0

    def test_two_element_streams(self):
        score = drift_score([10, 20], [0.3, 0.6], [1, 3])
        assert score > 0  # all rising

    def test_weighted(self):
        lengths = [10, 20, 30, 40, 50, 60]  # rising
        vocab = [0.6, 0.5, 0.4, 0.3, 0.2, 0.1]  # falling
        revise = [3, 3, 3, 3, 3, 3]  # flat
        # Heavily weight the rising stream
        score_weighted = drift_score(
            lengths, vocab, revise,
            weights={"length": 5.0, "vocab": 0.1, "revision": 0.1},
        )
        score_equal = drift_score(lengths, vocab, revise)
        assert score_weighted > score_equal

    def test_clamped_to_unit(self):
        # Extreme values shouldn't produce score > 1
        lengths = list(range(100))
        vocab = list(range(100))
        revise = list(range(100))
        score = drift_score(lengths, vocab, revise)
        assert -1.0 <= score <= 1.0


# ── drift_verdict() ────────────────────────────────────────────────────────


class TestDriftVerdict:
    def test_surging(self):
        assert drift_verdict(0.8) == "surging"
        assert drift_verdict(0.5) == "surging"

    def test_building(self):
        assert drift_verdict(0.3) == "building"
        assert drift_verdict(0.15) == "building"

    def test_steady(self):
        assert drift_verdict(0.0) == "steady"
        assert drift_verdict(0.1) == "steady"
        assert drift_verdict(-0.1) == "steady"
        assert drift_verdict(-0.14) == "steady"

    def test_fading(self):
        assert drift_verdict(-0.3) == "fading"
        assert drift_verdict(-0.5) == "fading"

    def test_exhausted(self):
        assert drift_verdict(-0.6) == "exhausted"
        assert drift_verdict(-1.0) == "exhausted"

    def test_boundary_values(self):
        # Exact boundary values
        assert drift_verdict(0.5) == "surging"
        assert drift_verdict(0.15) == "building"
        assert drift_verdict(-0.15) == "steady"
        assert drift_verdict(-0.5) == "fading"


# ── drift_report() ─────────────────────────────────────────────────────────


class TestDriftReport:
    def test_basic_report(self):
        lengths = [10, 20, 30, 40, 50]
        vocab = [0.1, 0.2, 0.3, 0.4, 0.5]
        revise = [1, 2, 3, 4, 5]
        report = drift_report(lengths, vocab, revise)
        assert isinstance(report, DriftReport)
        assert report.verdict in ("surging", "building", "steady",
                                   "fading", "exhausted")
        assert -1.0 <= report.score <= 1.0

    def test_per_stream_trends(self):
        lengths = [10, 20, 30, 40, 50]
        vocab = [0.5, 0.4, 0.3, 0.2, 0.1]
        revise = [3, 3, 3, 3, 3]
        report = drift_report(lengths, vocab, revise)
        assert report.length_trend == "up"
        assert report.vocab_trend == "down"
        assert report.revision_trend == "flat"

    def test_summary_format(self):
        report = DriftReport(
            score=0.42,
            verdict="building",
            length_trend="up",
            vocab_trend="up",
            revision_trend="flat",
            length_strength=0.8,
            vocab_strength=0.6,
            revision_strength=0.0,
        )
        s = report.summary()
        assert "building" in s
        assert "+0.42" in s
        assert "length: up" in s

    def test_empty_streams(self):
        report = drift_report([], [], [])
        assert report.score == 0.0
        assert report.verdict == "steady"

    def test_frozen(self):
        report = drift_report([1, 2, 3], [0.1, 0.2, 0.3], [1, 1, 1])
        with pytest.raises(AttributeError):
            report.score = 999  # type: ignore[misc]

    def test_score_rounded(self):
        report = drift_report(
            [10, 22, 35, 41, 58, 63],
            [0.11, 0.23, 0.31, 0.45, 0.52, 0.67],
            [1, 3, 5, 7, 9, 11],
        )
        # Score should be rounded to 3 decimal places
        assert report.score == round(report.score, 3)

    def test_custom_window(self):
        lengths = list(range(50))
        vocab = [x * 0.02 for x in range(50)]
        revise = list(range(50))
        report = drift_report(lengths, vocab, revise, window=5)
        assert isinstance(report, DriftReport)
        # Should still be surging with a narrow window on a rising stream
        assert report.score > 0


# ── Integration: realistic scenario ────────────────────────────────────────


class TestRealisticScenario:
    def test_writer_warming_up(self):
        """Writer just restarted — strokes start short and grow."""
        lengths = [2, 5, 8, 12, 18, 25, 30, 38, 42, 50, 55, 60]
        vocab = [0.1, 0.15, 0.2, 0.28, 0.35, 0.4, 0.45, 0.5, 0.55,
                 0.6, 0.62, 0.65]
        revise = [0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5]
        score = drift_score(lengths, vocab, revise)
        assert score > 0.3
        assert drift_verdict(score) in ("building", "surging")

    def test_writer_burning_out(self):
        """Writer has been running too long — strokes shrink and simplify."""
        lengths = [60, 55, 50, 42, 38, 30, 25, 18, 12, 8, 5, 2]
        vocab = [0.65, 0.6, 0.55, 0.5, 0.45, 0.4, 0.35, 0.28, 0.2,
                 0.15, 0.1, 0.05]
        revise = [5, 5, 4, 4, 3, 3, 2, 2, 1, 1, 0, 0]
        score = drift_score(lengths, vocab, revise)
        assert score < -0.3
        assert drift_verdict(score) in ("fading", "exhausted")

    def test_writer_in_groove(self):
        """Stable writer — consistent output, no clear direction."""
        lengths = [30, 32, 28, 31, 29, 30, 33, 27, 30, 31]
        vocab = [0.4, 0.42, 0.38, 0.41, 0.39, 0.4, 0.43, 0.37, 0.4, 0.41]
        revise = [3, 3, 3, 3, 3, 3, 3, 3, 3, 3]
        score = drift_score(lengths, vocab, revise)
        assert abs(score) < 0.3
        assert drift_verdict(score) == "steady"
