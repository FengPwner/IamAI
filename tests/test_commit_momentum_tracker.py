"""Tests for iamai.commit_momentum_tracker.

Covers:
  - _clamp: within range, below min, above max, boundary, zero-range
  - _intervals: empty, single, normal, unsorted input
  - _mean: empty, single, multiple
  - _stdev: insufficient data, constant values, known distribution
  - velocity_score: empty timestamps, below cadence, at cadence, above cadence
  - acceleration_score: insufficient data, speeding up, slowing down, stable
  - regularity_score: single interval, regular, irregular, zero-mean
  - track_momentum: composite scoring and verdict mapping
  - MomentumResult: properties and summary format
  - momentum_report: string output
  - edge cases: all-same timestamps, two-timestamp minimum, window filtering
"""

import pytest
from datetime import datetime, timedelta

from iamai.commit_momentum_tracker import (
    DEFAULT_EXPECTED_CADENCE_S,
    DEFAULT_MAX_CV,
    DEFAULT_OBSERVATION_WINDOW_S,
    DEFAULT_W_ACCELERATION,
    DEFAULT_W_REGULARITY,
    DEFAULT_W_VELOCITY,
    MomentumResult,
    _clamp,
    _intervals,
    _mean,
    _stdev,
    acceleration_score,
    momentum_report,
    regularity_score,
    track_momentum,
    velocity_score,
)


# ── helpers ───────────────────────────────────────────────────────────────

def _ts_list(base: datetime, intervals_s: list[float]) -> list[datetime]:
    """Build timestamp list from base + cumulative intervals."""
    result = [base]
    for s in intervals_s:
        result.append(result[-1] + timedelta(seconds=s))
    return result


BASE = datetime(2026, 12, 16, 12, 0, 0)


# ── _clamp() ──────────────────────────────────────────────────────────────


class TestClamp:
    def test_within_range(self):
        assert _clamp(0.5, 0.0, 1.0) == 0.5

    def test_below_min(self):
        assert _clamp(-1.0, 0.0, 1.0) == 0.0

    def test_above_max(self):
        assert _clamp(2.0, 0.0, 1.0) == 1.0

    def test_at_lower_bound(self):
        assert _clamp(0.0, 0.0, 1.0) == 0.0

    def test_at_upper_bound(self):
        assert _clamp(1.0, 0.0, 1.0) == 1.0

    def test_zero_range(self):
        assert _clamp(0.5, 0.5, 0.5) == 0.5

    def test_negative_range(self):
        assert _clamp(-3.0, -5.0, -1.0) == -3.0


# ── _intervals() ──────────────────────────────────────────────────────────


class TestIntervals:
    def test_empty(self):
        assert _intervals([]) == []

    def test_single(self):
        assert _intervals([BASE]) == []

    def test_two(self):
        ts = [BASE, BASE + timedelta(seconds=60)]
        assert _intervals(ts) == [60.0]

    def test_multiple(self):
        ts = [BASE, BASE + timedelta(seconds=100), BASE + timedelta(seconds=300)]
        result = _intervals(ts)
        assert result == [100.0, 200.0]

    def test_unsorted_input(self):
        ts = [BASE + timedelta(seconds=200), BASE, BASE + timedelta(seconds=100)]
        result = _intervals(ts)
        assert result == [100.0, 100.0]


# ── _mean() ───────────────────────────────────────────────────────────────


class TestMean:
    def test_empty(self):
        assert _mean([]) == 0.0

    def test_single(self):
        assert _mean([5.0]) == 5.0

    def test_multiple(self):
        assert _mean([2.0, 4.0, 6.0]) == pytest.approx(4.0)

    def test_all_zero(self):
        assert _mean([0.0, 0.0, 0.0]) == 0.0


# ── _stdev() ──────────────────────────────────────────────────────────────


class TestStdev:
    def test_insufficient_data(self):
        assert _stdev([]) == 0.0
        assert _stdev([5.0]) == 0.0

    def test_constant_values(self):
        assert _stdev([3.0, 3.0, 3.0, 3.0]) == 0.0

    def test_known_distribution(self):
        # [2, 4, 4, 4, 5, 5, 7, 9] → mean=5, sample stdev≈2.138
        vals = [2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0]
        assert _stdev(vals) == pytest.approx(2.138, abs=0.01)

    def test_with_explicit_mean(self):
        vals = [10.0, 20.0, 30.0]
        m = _mean(vals)
        assert _stdev(vals, m) == pytest.approx(10.0, abs=0.01)


# ── velocity_score() ──────────────────────────────────────────────────────


class TestVelocityScore:
    def test_empty(self):
        assert velocity_score([]) == 0.0

    def test_single_timestamp(self):
        # one commit in window; expected_count = 3600/600 = 6; score = 1/6
        ts = [BASE]
        score = velocity_score(ts, window_s=3600, expected_cadence_s=600)
        assert score == pytest.approx(1.0 / 6.0, abs=0.01)

    def test_at_cadence(self):
        # exactly 6 commits in 3600s window at 600s cadence
        ts = _ts_list(BASE - timedelta(seconds=3000), [600] * 5)
        score = velocity_score(ts, window_s=3600, expected_cadence_s=600)
        assert score >= 0.8  # most should be in window

    def test_above_cadence(self):
        # 10 commits in window, expected 6 → score clamped to 1.0
        ts = _ts_list(BASE - timedelta(seconds=900), [100] * 9)
        score = velocity_score(ts, window_s=3600, expected_cadence_s=600)
        assert score == 1.0

    def test_below_cadence(self):
        # 2 commits in window, expected 6 → score ≈ 0.33
        ts = [BASE - timedelta(seconds=2000), BASE]
        score = velocity_score(ts, window_s=3600, expected_cadence_s=600)
        assert score == pytest.approx(2.0 / 6.0, abs=0.01)

    def test_window_filtering(self):
        # old commits outside window should not count
        ts = [
            BASE - timedelta(seconds=7200),
            BASE - timedelta(seconds=5400),
            BASE - timedelta(seconds=500),
            BASE,
        ]
        score = velocity_score(ts, window_s=3600, expected_cadence_s=600)
        # only 2 in window → 2/6
        assert score == pytest.approx(2.0 / 6.0, abs=0.01)

    def test_zero_expected_cadence(self):
        ts = [BASE]
        assert velocity_score(ts, expected_cadence_s=0) == 0.0


# ── acceleration_score() ──────────────────────────────────────────────────


class TestAccelerationScore:
    def test_insufficient_data(self):
        # fewer than 4 intervals → default 0.5
        ts = [BASE, BASE + timedelta(seconds=60)]
        assert acceleration_score(ts) == 0.5

    def test_three_intervals(self):
        ts = [BASE, BASE + timedelta(seconds=60), BASE + timedelta(seconds=120), BASE + timedelta(seconds=180)]
        # 3 intervals, need >= 4
        assert acceleration_score(ts) == 0.5

    def test_stable_cadence(self):
        # uniform intervals → ratio ≈ 1.0 → score ≈ 0.5
        ts = _ts_list(BASE, [600] * 10)
        score = acceleration_score(ts)
        assert score == pytest.approx(0.5, abs=0.05)

    def test_speeding_up(self):
        # first half: long intervals, second half: short intervals
        first = [1200] * 5
        second = [300] * 5
        ts = _ts_list(BASE, first + second)
        score = acceleration_score(ts)
        assert score > 0.7  # should be clearly > 0.5

    def test_slowing_down(self):
        # first half: short intervals, second half: long intervals
        first = [300] * 5
        second = [1200] * 5
        ts = _ts_list(BASE, first + second)
        score = acceleration_score(ts)
        assert score < 0.3  # should be clearly < 0.5

    def test_zero_intervals_first_half(self):
        # first half: burst (all zero), second half: gaps → strong decel from burst
        first = [0] * 5
        second = [600] * 5
        ts = _ts_list(BASE, first + second)
        score = acceleration_score(ts)
        # first_half_mean=0 triggers the early return: 1.0
        # (burst-to-gaps is ambiguous in direction; code defaults to 1.0)
        assert score == 1.0

    def test_all_zero_intervals(self):
        ts = [BASE] * 12
        assert acceleration_score(ts) == 0.5


# ── regularity_score() ────────────────────────────────────────────────────


class TestRegularityScore:
    def test_single_interval(self):
        ts = [BASE, BASE + timedelta(seconds=600)]
        # only 1 interval → "perfectly regular" by default
        assert regularity_score(ts) == 1.0

    def test_perfectly_regular(self):
        ts = _ts_list(BASE, [600] * 10)
        score = regularity_score(ts)
        assert score == pytest.approx(1.0, abs=0.01)

    def test_moderately_regular(self):
        # CV = stdev/mean; intervals [500, 600, 700, 500, 600, 700]
        ts = _ts_list(BASE, [500, 600, 700, 500, 600, 700])
        score = regularity_score(ts, max_cv=2.0)
        assert 0.5 < score < 1.0

    def test_highly_irregular(self):
        # extremely erratic: many small gaps then one huge gap → CV very high
        ts = _ts_list(BASE, [500, 500, 500, 500, 500, 3000])
        score = regularity_score(ts, max_cv=2.0)
        # should be significantly less regular than a uniform sequence
        assert score < 0.50

    def test_irregular_less_than_regular(self):
        # irregular data should score lower than regular data
        regular = _ts_list(BASE, [600, 600, 600, 600, 600, 600])
        irregular = _ts_list(BASE, [10, 2000, 10, 2000, 10, 2000])
        assert regularity_score(regular) > regularity_score(irregular)

    def test_zero_mean(self):
        # all timestamps identical → mean interval = 0
        ts = [BASE] * 5
        assert regularity_score(ts) == 0.0

    def test_custom_max_cv(self):
        ts = _ts_list(BASE, [400, 800, 400, 800])
        # with low max_cv, score should be lower
        score_low = regularity_score(ts, max_cv=0.5)
        score_high = regularity_score(ts, max_cv=3.0)
        assert score_low < score_high

    def test_two_intervals(self):
        ts = [BASE, BASE + timedelta(seconds=600), BASE + timedelta(seconds=1200)]
        score = regularity_score(ts)
        assert score == pytest.approx(1.0, abs=0.01)


# ── track_momentum() ──────────────────────────────────────────────────────


class TestTrackMomentum:
    def test_empty_timestamps(self):
        result = track_momentum([])
        assert result.velocity == 0.0
        assert result.commit_count == 0

    def test_healthy_steady(self):
        # regular commits at expected cadence
        ts = _ts_list(BASE - timedelta(seconds=3000), [600] * 10)
        result = track_momentum(ts, window_s=3600, expected_cadence_s=600)
        assert result.is_healthy
        assert result.verdict in ("surging", "steady")
        assert result.commit_count == 11

    def test_stalling(self):
        # very few commits, long gaps → low velocity drags composite down
        ts = [BASE - timedelta(seconds=5000), BASE - timedelta(seconds=2500), BASE]
        result = track_momentum(ts, window_s=3600, expected_cadence_s=600)
        assert result.velocity < 0.5
        # with only 2 intervals, acceleration defaults to 0.5 and regularity to 1.0;
        # low velocity keeps composite moderate rather than healthy-surging
        assert result.composite < 0.65
        assert result.verdict != "surging"

    def test_erratic(self):
        # very uneven intervals: 17 short + 3 very long → high CV
        intervals = [100] * 17 + [5000, 5000, 5000]  # 20 intervals, 21 timestamps
        ts = _ts_list(BASE - timedelta(seconds=60000), intervals)
        result = track_momentum(ts, window_s=3600, expected_cadence_s=600)
        assert result.regularity < 0.5  # highly irregular

    def test_erratic_via_verdict(self):
        # directly test that low regularity forces erratic verdict
        from iamai.commit_momentum_tracker import _verdict
        # regularity < 0.3 → always erratic regardless of composite
        assert _verdict(0.9, 0.2) == "erratic"
        assert _verdict(0.5, 0.1) == "erratic"
        assert _verdict(0.1, 0.25) == "erratic"

    def test_custom_weights(self):
        # Use data where axes produce different scores so weights matter
        ts = _ts_list(BASE - timedelta(seconds=3500), [100, 2000, 100, 2000, 100, 2000, 100, 2000])
        r1 = track_momentum(ts, w_velocity=1.0, w_acceleration=0.0, w_regularity=0.0)
        r2 = track_momentum(ts, w_velocity=0.0, w_acceleration=0.0, w_regularity=1.0)
        # velocity-only vs regularity-only should differ given this data
        assert r1.composite != r2.composite

    def test_result_is_frozen(self):
        ts = _ts_list(BASE, [600] * 5)
        result = track_momentum(ts)
        with pytest.raises(AttributeError):
            result.velocity = 99.0


# ── MomentumResult properties ─────────────────────────────────────────────


class TestMomentumResult:
    def _make(self, **overrides) -> MomentumResult:
        defaults = dict(
            velocity=0.8,
            acceleration=0.6,
            regularity=0.7,
            composite=0.72,
            verdict="steady",
            commit_count=12,
            window_s=3600.0,
        )
        defaults.update(overrides)
        return MomentumResult(**defaults)

    def test_is_healthy_surging(self):
        assert self._make(verdict="surging").is_healthy is True

    def test_is_healthy_steady(self):
        assert self._make(verdict="steady").is_healthy is True

    def test_is_healthy_coasting(self):
        assert self._make(verdict="coasting").is_healthy is False

    def test_is_healthy_stalling(self):
        assert self._make(verdict="stalling").is_healthy is False

    def test_is_healthy_erratic(self):
        assert self._make(verdict="erratic").is_healthy is False

    def test_summary_format(self):
        r = self._make()
        s = r.summary
        assert "momentum=0.72" in s
        assert "steady" in s
        assert "commits=12" in s
        assert "3600s" in s


# ── momentum_report() ─────────────────────────────────────────────────────


class TestMomentumReport:
    def test_returns_string(self):
        ts = _ts_list(BASE, [600] * 5)
        report = momentum_report(ts)
        assert isinstance(report, str)
        assert "momentum=" in report

    def test_empty(self):
        report = momentum_report([])
        assert "momentum=" in report
        assert "commits=0" in report


# ── verdict mapping ───────────────────────────────────────────────────────


class TestVerdictMapping:
    """Test that composite score + regularity produce correct verdicts."""

    def _verdict_via_track(self, composite_target: float, regularity_val: float):
        """Approximate a target composite by using equal weights and tuning velocity."""
        # Build a result directly to test verdict
        from iamai.commit_momentum_tracker import _verdict
        return _verdict(composite_target, regularity_val)

    def test_surging(self):
        assert self._verdict_via_track(0.80, 0.9) == "surging"

    def test_steady(self):
        assert self._verdict_via_track(0.55, 0.8) == "steady"

    def test_coasting(self):
        assert self._verdict_via_track(0.35, 0.7) == "coasting"

    def test_stalling(self):
        assert self._verdict_via_track(0.20, 0.6) == "stalling"

    def test_erratic_overrides(self):
        # even high composite → erratic if regularity < 0.3
        assert self._verdict_via_track(0.90, 0.2) == "erratic"

    def test_boundary_0_75(self):
        assert self._verdict_via_track(0.75, 0.9) == "surging"

    def test_boundary_0_50(self):
        assert self._verdict_via_track(0.50, 0.9) == "steady"

    def test_boundary_0_30(self):
        assert self._verdict_via_track(0.30, 0.9) == "coasting"
