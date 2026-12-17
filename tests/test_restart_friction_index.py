"""Tests for iamai.restart_friction_index — restart overhead quantification."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from iamai.restart_friction_index import (  # noqa: E402
    compare_periods,
    friction_grade,
    friction_profile,
    friction_report,
    friction_score,
    friction_trend,
    grade_breakdown,
    needs_attention,
    normalise_burst,
    normalise_gap,
    throughput_loss,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def make_event(gap=30, catchup=0, content=10, pre_rate=4.0, post_rate=4.0):
    """Helper to build a restart event dict."""
    return {
        "gap_seconds": gap,
        "catchup_commits": catchup,
        "content_commits": content,
        "pre_strokes_per_min": pre_rate,
        "post_strokes_per_min": post_rate,
    }


# ---------------------------------------------------------------------------
# normalise_gap
# ---------------------------------------------------------------------------


class TestNormaliseGap:
    def test_zero_gap(self):
        assert normalise_gap(0) == 0.0

    def test_one_cadence(self):
        assert normalise_gap(15) == pytest.approx(0.1)

    def test_five_cadence(self):
        assert normalise_gap(75) == pytest.approx(0.5)

    def test_ten_cadence_capped(self):
        assert normalise_gap(150) == 1.0

    def test_beyond_cap(self):
        assert normalise_gap(1500) == 1.0

    def test_negative_clipped(self):
        assert normalise_gap(-10) == 0.0

    def test_custom_cadence(self):
        assert normalise_gap(60, expected_cadence=60) == pytest.approx(0.1)

    def test_zero_cadence(self):
        assert normalise_gap(100, expected_cadence=0) == 0.0

    def test_large_cadence(self):
        result = normalise_gap(300, expected_cadence=300)
        assert result == pytest.approx(0.1)


# ---------------------------------------------------------------------------
# normalise_burst
# ---------------------------------------------------------------------------


class TestNormaliseBurst:
    def test_no_catchup(self):
        assert normalise_burst(0, 10) == 0.0

    def test_half_catchup(self):
        assert normalise_burst(5, 5) == pytest.approx(0.5)

    def test_all_catchup(self):
        assert normalise_burst(10, 0) == 1.0

    def test_no_commits(self):
        assert normalise_burst(0, 0) == 0.0

    def test_beyond_cap(self):
        # burst ratio can't exceed 1.0 since catchup/(catchup+content) ≤ 1
        assert normalise_burst(100, 0) == 1.0


# ---------------------------------------------------------------------------
# throughput_loss
# ---------------------------------------------------------------------------


class TestThroughputLoss:
    def test_no_loss(self):
        assert throughput_loss(4.0, 4.0) == 0.0

    def test_half_loss(self):
        assert throughput_loss(4.0, 2.0) == pytest.approx(0.5)

    def test_total_loss(self):
        assert throughput_loss(4.0, 0.0) == 1.0

    def test_negative_post_clipped(self):
        assert throughput_loss(4.0, -1.0) == 1.0

    def test_zero_pre(self):
        assert throughput_loss(0.0, 4.0) == 0.0

    def test_improvement_clipped(self):
        # post > pre means negative loss, clipped to 0
        assert throughput_loss(4.0, 8.0) == 0.0


# ---------------------------------------------------------------------------
# friction_score
# ---------------------------------------------------------------------------


class TestFrictionScore:
    def test_perfect_restart(self):
        """No gap, no catchup, same throughput → score 0."""
        ev = make_event(gap=0, catchup=0, content=10, pre_rate=4.0, post_rate=4.0)
        assert friction_score(ev) == 0.0

    def test_terrible_restart(self):
        """Max gap, all catchup, zero throughput → score near 1."""
        ev = make_event(gap=1500, catchup=10, content=0, pre_rate=4.0, post_rate=0.0)
        score = friction_score(ev)
        assert score >= 0.9

    def test_mild_disruption(self):
        ev = make_event(gap=30, catchup=1, content=9, pre_rate=4.0, post_rate=3.5)
        score = friction_score(ev)
        assert 0.0 < score < 0.3

    def test_custom_weights(self):
        ev = make_event(gap=150, catchup=0, content=10, pre_rate=4.0, post_rate=4.0)
        # gap-only should give ~1.0 since gap is 10× cadence
        score = friction_score(ev, w_gap=1.0, w_burst=0.0, w_throughput=0.0)
        assert score == pytest.approx(1.0)

    def test_zero_weights(self):
        ev = make_event()
        assert friction_score(ev, w_gap=0, w_burst=0, w_throughput=0) == 0.0

    def test_missing_keys(self):
        """Missing keys should default to 0, not crash."""
        score = friction_score({})
        assert score == 0.0


# ---------------------------------------------------------------------------
# friction_grade
# ---------------------------------------------------------------------------


class TestFrictionGrade:
    def test_negligible_zero(self):
        assert friction_grade(0.0) == "negligible"

    def test_negligible_boundary(self):
        assert friction_grade(0.09) == "negligible"

    def test_noticeable_low(self):
        assert friction_grade(0.10) == "noticeable"

    def test_noticeable_high(self):
        assert friction_grade(0.24) == "noticeable"

    def test_costly_low(self):
        assert friction_grade(0.25) == "costly"

    def test_costly_high(self):
        assert friction_grade(0.49) == "costly"

    def test_painful_low(self):
        assert friction_grade(0.50) == "painful"

    def test_painful_max(self):
        assert friction_grade(1.0) == "painful"

    def test_negative_treated_as_negligible(self):
        assert friction_grade(-0.5) == "negligible"


# ---------------------------------------------------------------------------
# needs_attention
# ---------------------------------------------------------------------------


class TestNeedsAttention:
    def test_below_threshold(self):
        assert needs_attention(0.0) is False

    def test_just_below(self):
        assert needs_attention(0.24) is False

    def test_at_threshold(self):
        assert needs_attention(0.25) is True

    def test_above_threshold(self):
        assert needs_attention(0.80) is True


# ---------------------------------------------------------------------------
# friction_trend
# ---------------------------------------------------------------------------


class TestFrictionTrend:
    def test_improving(self):
        assert friction_trend([0.5, 0.4, 0.3, 0.2, 0.1]) == "improving"

    def test_degrading(self):
        assert friction_trend([0.1, 0.2, 0.3, 0.4, 0.5]) == "degrading"

    def test_stable(self):
        assert friction_trend([0.2, 0.2, 0.2, 0.2, 0.2]) == "stable"

    def test_single_value(self):
        assert friction_trend([0.3]) == "stable"

    def test_empty(self):
        assert friction_trend([]) == "stable"

    def test_two_values_improving(self):
        assert friction_trend([0.5, 0.1]) == "improving"

    def test_two_values_degrading(self):
        assert friction_trend([0.1, 0.5]) == "degrading"

    def test_gentle_improving(self):
        assert friction_trend([0.30, 0.28, 0.25, 0.22, 0.18]) == "improving"

    def test_noisy_stable(self):
        # Small oscillations around 0.2 should be "stable"
        assert friction_trend([0.20, 0.21, 0.19, 0.20, 0.21]) == "stable"


# ---------------------------------------------------------------------------
# friction_profile
# ---------------------------------------------------------------------------


class TestFrictionProfile:
    def test_single_event(self):
        events = [make_event(gap=0)]
        profile = friction_profile(events)
        assert len(profile["scores"]) == 1
        assert profile["scores"][0] == 0.0
        assert profile["overall_grade"] == "negligible"
        assert profile["trend"] == "stable"

    def test_multiple_events(self):
        events = [
            make_event(gap=30, pre_rate=4.0, post_rate=3.8),
            make_event(gap=60, catchup=2, content=8, pre_rate=4.0, post_rate=3.0),
            make_event(gap=120, catchup=4, content=6, pre_rate=4.0, post_rate=2.0),
        ]
        profile = friction_profile(events, window_size=2)
        assert len(profile["scores"]) == 3
        assert len(profile["windowed_means"]) == 3
        assert len(profile["windowed_grades"]) == 3
        assert profile["overall_mean"] > 0

    def test_windowed_smoothing(self):
        events = [make_event(gap=15 * i) for i in range(10)]
        profile = friction_profile(events, window_size=3)
        # Windowed means should be smoother than raw scores
        raw_variance = max(profile["scores"]) - min(profile["scores"])
        window_variance = max(profile["windowed_means"]) - min(profile["windowed_means"])
        assert window_variance <= raw_variance + 0.001

    def test_empty_events(self):
        profile = friction_profile([])
        assert profile["scores"] == []
        assert profile["overall_mean"] == 0.0
        assert profile["trend"] == "stable"


# ---------------------------------------------------------------------------
# grade_breakdown
# ---------------------------------------------------------------------------


class TestGradeBreakdown:
    def test_all_negligible(self):
        events = [make_event(gap=0) for _ in range(5)]
        bd = grade_breakdown(events)
        assert bd["negligible"] == 5
        assert bd["noticeable"] == 0
        assert bd["costly"] == 0
        assert bd["painful"] == 0

    def test_mixed(self):
        events = [
            make_event(gap=0),
            make_event(gap=150, catchup=5, content=5, pre_rate=4.0, post_rate=1.0),
        ]
        bd = grade_breakdown(events)
        assert bd["negligible"] == 1
        assert bd["painful"] == 1

    def test_empty(self):
        bd = grade_breakdown([])
        assert sum(bd.values()) == 0


# ---------------------------------------------------------------------------
# compare_periods
# ---------------------------------------------------------------------------


class TestComparePeriods:
    def test_improved(self):
        early = [make_event(gap=300, catchup=5, content=5, pre_rate=4.0, post_rate=1.0)]
        late = [make_event(gap=15, catchup=0, content=10, pre_rate=4.0, post_rate=3.9)]
        result = compare_periods(early, late)
        assert result["verdict"] == "improved"
        assert result["delta"] < 0

    def test_degraded(self):
        early = [make_event(gap=15, catchup=0, content=10, pre_rate=4.0, post_rate=3.9)]
        late = [make_event(gap=300, catchup=5, content=5, pre_rate=4.0, post_rate=1.0)]
        result = compare_periods(early, late)
        assert result["verdict"] == "degraded"
        assert result["delta"] > 0

    def test_unchanged(self):
        events = [make_event(gap=30, pre_rate=4.0, post_rate=3.8)]
        result = compare_periods(events, events)
        assert result["verdict"] == "unchanged"
        assert result["delta"] == 0.0

    def test_empty_periods(self):
        result = compare_periods([], [])
        assert result["early_mean"] == 0.0
        assert result["late_mean"] == 0.0
        assert result["verdict"] == "unchanged"


# ---------------------------------------------------------------------------
# friction_report
# ---------------------------------------------------------------------------


class TestFrictionReport:
    def test_basic_report(self):
        events = [make_event(gap=60, catchup=1, content=9, pre_rate=4.0, post_rate=3.5)]
        report = friction_report(events)
        assert "restart friction analysis" in report
        assert "1 restarts" in report
        assert "overall:" in report
        assert "trend:" in report
        assert "grade breakdown:" in report

    def test_report_with_attention_needed(self):
        events = [
            make_event(gap=300, catchup=5, content=5, pre_rate=4.0, post_rate=1.0),
        ]
        report = friction_report(events)
        assert "need attention" in report or "painful" in report

    def test_report_multiple(self):
        events = [
            make_event(gap=30),
            make_event(gap=60, catchup=1, content=9),
            make_event(gap=120, catchup=3, content=7),
        ]
        report = friction_report(events, window_size=2)
        assert "3 restarts" in report
        assert "windowed means:" in report

    def test_empty_report(self):
        report = friction_report([])
        assert "0 restarts" in report
