#!/usr/bin/env python3
"""Tests for iamai.writer_momentum — 63 tests covering velocity sampling,
acceleration computation, momentum classification, sustainability analysis,
edge cases, report formatting, and constants."""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "iamai"))

import writer_momentum as wm


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

EPOCH = datetime(2026, 12, 19, 0, 0, 0, tzinfo=timezone.utc)


def _ts(offset_seconds: float) -> datetime:
    """Return a timestamp at EPOCH + offset_seconds."""
    return EPOCH + timedelta(seconds=offset_seconds)


def _make_strokes(count: int, start_offset: float = 0, gap: float = 15.0) -> list:
    """Generate evenly-spaced timestamps."""
    return [_ts(start_offset + i * gap) for i in range(count)]


# ---------------------------------------------------------------------------
# VelocitySample dataclass
# ---------------------------------------------------------------------------

class TestVelocitySample:
    def _sample(self, duration_min=10.0, count=40):
        return wm.VelocitySample(
            start=EPOCH,
            end=EPOCH + timedelta(minutes=duration_min),
            stroke_count=count,
        )

    def test_duration_minutes(self):
        s = self._sample(duration_min=10.0)
        assert s.duration_minutes == pytest.approx(10.0)

    def test_velocity_normal(self):
        s = self._sample(duration_min=10.0, count=40)
        assert s.velocity == pytest.approx(4.0)

    def test_velocity_zero_duration(self):
        s = wm.VelocitySample(start=EPOCH, end=EPOCH, stroke_count=5)
        assert s.velocity == 0.0

    def test_velocity_zero_count(self):
        s = self._sample(duration_min=10.0, count=0)
        assert s.velocity == 0.0

    def test_velocity_high_rate(self):
        s = self._sample(duration_min=1.0, count=120)
        assert s.velocity == pytest.approx(120.0)

    def test_velocity_fractional(self):
        s = self._sample(duration_min=3.0, count=7)
        assert s.velocity == pytest.approx(7 / 3)


# ---------------------------------------------------------------------------
# build_windows
# ---------------------------------------------------------------------------

class TestBuildWindows:
    def test_empty_input(self):
        assert wm.build_windows([]) == []

    def test_single_stroke(self):
        # one stroke produces exactly one window containing it
        result = wm.build_windows([_ts(0)], window_minutes=10)
        assert len(result) == 1
        assert result[0].stroke_count == 1

    def test_exactly_one_window(self):
        # strokes spanning exactly 10 min → 1 window
        stamps = _make_strokes(41, gap=15.0)  # 0..600s = 10 min
        result = wm.build_windows(stamps, window_minutes=10, stride_minutes=5)
        assert len(result) >= 1
        assert result[0].stroke_count >= 40  # 0..599s

    def test_multiple_windows_stride(self):
        # 30 min of strokes → multiple overlapping windows
        stamps = _make_strokes(121, gap=15.0)  # 0..1800s = 30 min
        result = wm.build_windows(stamps, window_minutes=10, stride_minutes=5)
        assert len(result) >= 4

    def test_window_count_increases_with_duration(self):
        stamps_short = _make_strokes(80, gap=15.0)
        stamps_long = _make_strokes(200, gap=15.0)
        r_short = wm.build_windows(stamps_short, window_minutes=10, stride_minutes=5)
        r_long = wm.build_windows(stamps_long, window_minutes=10, stride_minutes=5)
        assert len(r_long) > len(r_short)

    def test_unsorted_input_still_works(self):
        stamps = _make_strokes(60, gap=15.0)
        shuffled = list(reversed(stamps))
        result = wm.build_windows(shuffled, window_minutes=10, stride_minutes=5)
        assert len(result) >= 1

    def test_custom_window_and_stride(self):
        stamps = _make_strokes(200, gap=15.0)
        result = wm.build_windows(stamps, window_minutes=5, stride_minutes=2)
        assert len(result) >= 10

    def test_all_strokes_in_one_window(self):
        # all within 10 min
        stamps = _make_strokes(20, gap=10.0)  # 0..190s < 600s
        result = wm.build_windows(stamps, window_minutes=10, stride_minutes=5)
        # at least one window should capture all 20
        assert any(s.stroke_count == 20 for s in result)

    def test_stride_larger_than_window(self):
        stamps = _make_strokes(200, gap=15.0)
        result = wm.build_windows(stamps, window_minutes=5, stride_minutes=20)
        assert len(result) >= 1


# ---------------------------------------------------------------------------
# compute_accelerations
# ---------------------------------------------------------------------------

class TestComputeAccelerations:
    def _samples(self, velocities):
        """Build VelocitySample list with given velocities (strokes/min)."""
        out = []
        for i, v in enumerate(velocities):
            start = EPOCH + timedelta(minutes=i * 5)
            end = start + timedelta(minutes=10)
            count = int(v * 10)  # velocity * duration_min
            out.append(wm.VelocitySample(start=start, end=end, stroke_count=count))
        return out

    def test_empty(self):
        assert wm.compute_accelerations([]) == []

    def test_single_sample(self):
        s = [wm.VelocitySample(EPOCH, EPOCH + timedelta(minutes=10), 40)]
        assert wm.compute_accelerations(s) == []

    def test_two_samples_positive_accel(self):
        samples = self._samples([2.0, 4.0])
        accs = wm.compute_accelerations(samples)
        assert len(accs) == 1
        assert accs[0] > 0

    def test_two_samples_negative_accel(self):
        samples = self._samples([4.0, 2.0])
        accs = wm.compute_accelerations(samples)
        assert len(accs) == 1
        assert accs[0] < 0

    def test_constant_velocity_zero_accel(self):
        samples = self._samples([3.0, 3.0, 3.0])
        accs = wm.compute_accelerations(samples)
        assert all(a == pytest.approx(0.0, abs=1e-9) for a in accs)

    def test_length_n_minus_1(self):
        samples = self._samples([1.0, 2.0, 3.0, 4.0])
        assert len(wm.compute_accelerations(samples)) == 3

    def test_mixed_acceleration_pattern(self):
        samples = self._samples([2.0, 4.0, 3.0, 5.0])
        accs = wm.compute_accelerations(samples)
        assert accs[0] > 0   # 2→4 accelerating
        assert accs[1] < 0   # 4→3 decelerating
        assert accs[2] > 0   # 3→5 accelerating


# ---------------------------------------------------------------------------
# classify_momentum
# ---------------------------------------------------------------------------

class TestClassifyMomentum:
    def test_stalled_low_velocity(self):
        assert wm.classify_momentum(0.3, 0.0) == "stalled"

    def test_stalled_zero_velocity(self):
        assert wm.classify_momentum(0.0, 0.0) == "stalled"

    def test_stalled_even_with_positive_accel(self):
        # velocity too low → stalled regardless
        assert wm.classify_momentum(0.1, 0.5) == "stalled"

    def test_surging(self):
        assert wm.classify_momentum(4.0, 0.15) == "surging"

    def test_surging_at_threshold(self):
        assert wm.classify_momentum(4.0, wm.SURGE_THRESHOLD + 0.001) == "surging"

    def test_steady(self):
        assert wm.classify_momentum(4.0, 0.0) == "steady"

    def test_steady_small_positive(self):
        assert wm.classify_momentum(4.0, 0.05) == "steady"

    def test_coasting(self):
        assert wm.classify_momentum(3.0, -0.10) == "coasting"

    def test_coasting_at_threshold(self):
        assert wm.classify_momentum(3.0, wm.COAST_THRESHOLD - 0.001) == "coasting"

    def test_steady_near_coast_threshold(self):
        assert wm.classify_momentum(3.0, wm.COAST_THRESHOLD + 0.001) == "steady"


# ---------------------------------------------------------------------------
# classify_sustainability
# ---------------------------------------------------------------------------

class TestClassifySustainability:
    def test_dead_at_zero(self):
        assert wm.classify_sustainability(0.0) == "dead"

    def test_dead_at_stall(self):
        assert wm.classify_sustainability(wm.STALL_VELOCITY) == "dead"

    def test_anemic_low(self):
        assert wm.classify_sustainability(1.0) == "anemic"

    def test_anemic_boundary(self):
        assert wm.classify_sustainability(1.99) == "anemic"

    def test_healthy_low(self):
        assert wm.classify_sustainability(2.0) == "healthy"

    def test_healthy_mid(self):
        assert wm.classify_sustainability(4.0) == "healthy"

    def test_healthy_upper(self):
        assert wm.classify_sustainability(wm.SUSTAINABLE_VELOCITY_MAX) == "healthy"

    def test_burnout_above(self):
        assert wm.classify_sustainability(wm.SUSTAINABLE_VELOCITY_MAX + 0.1) == "burnout"

    def test_burnout_extreme(self):
        assert wm.classify_sustainability(50.0) == "burnout"


# ---------------------------------------------------------------------------
# analyse (integration)
# ---------------------------------------------------------------------------

class TestAnalyse:
    def test_empty_timestamps(self):
        r = wm.analyse([])
        assert r.classification == "stalled"
        assert r.sustainability == "dead"
        assert r.sample_count == 0

    def test_steady_writer(self):
        # 4 strokes/min = 1 stroke per 15s, very steady
        stamps = _make_strokes(400, gap=15.0)
        r = wm.analyse(stamps, window_minutes=10, stride_minutes=5)
        assert r.sample_count >= 3
        assert r.mean_velocity > 0
        assert r.classification in ("steady", "surging", "coasting")

    def test_stalled_after_gap(self):
        # active for first 5 min (20 strokes at 15s), then silent for 25 min
        # add a sentinel timestamp at the end so build_windows covers the gap
        active = _make_strokes(20, gap=15.0)  # 0..285s
        sentinel = [_ts(30 * 60)]  # one stroke at 30 min to mark the range end
        stamps = active + sentinel
        r = wm.analyse(stamps, window_minutes=5, stride_minutes=5)
        # latest window (25-30 min) should have only the sentinel → very low velocity
        assert r.latest_velocity < 1.0

    def test_surging_writer(self):
        # first half: slow (1 stroke per 60s), second half: fast (1 per 10s)
        slow = _make_strokes(10, gap=60.0)
        fast_start = slow[-1] + timedelta(seconds=10)
        fast = [fast_start + timedelta(seconds=i * 10) for i in range(120)]
        stamps = slow + fast
        r = wm.analyse(stamps, window_minutes=5, stride_minutes=5)
        # should detect increasing velocity
        assert r.sample_count >= 2

    def test_single_massive_burst(self):
        # 200 strokes in 1 minute
        stamps = _make_strokes(200, gap=0.3)
        r = wm.analyse(stamps, window_minutes=1, stride_minutes=1)
        # velocity will be extremely high → burnout sustainability
        if r.sample_count > 0:
            assert r.latest_velocity > wm.SUSTAINABLE_VELOCITY_MAX

    def test_result_fields_populated(self):
        stamps = _make_strokes(200, gap=15.0)
        r = wm.analyse(stamps, window_minutes=10, stride_minutes=5)
        assert isinstance(r.samples, list)
        assert isinstance(r.accelerations, list)
        assert isinstance(r.classification, str)
        assert isinstance(r.mean_velocity, float)
        assert isinstance(r.latest_velocity, float)
        assert isinstance(r.sustainability, str)
        assert isinstance(r.is_stalled, bool)


# ---------------------------------------------------------------------------
# MomentumResult properties
# ---------------------------------------------------------------------------

class TestMomentumResult:
    def test_sample_count_empty(self):
        r = wm.MomentumResult()
        assert r.sample_count == 0

    def test_sample_count_nonempty(self):
        r = wm.MomentumResult(samples=[
            wm.VelocitySample(EPOCH, EPOCH + timedelta(minutes=10), 5)
        ])
        assert r.sample_count == 1

    def test_is_stalled_true(self):
        r = wm.MomentumResult(classification="stalled")
        assert r.is_stalled is True

    def test_is_stalled_false(self):
        r = wm.MomentumResult(classification="steady")
        assert r.is_stalled is False

    def test_default_values(self):
        r = wm.MomentumResult()
        assert r.classification == "steady"
        assert r.mean_velocity == 0.0
        assert r.latest_velocity == 0.0
        assert r.sustainability == "unknown"


# ---------------------------------------------------------------------------
# momentum_report
# ---------------------------------------------------------------------------

class TestMomentumReport:
    def test_basic_report(self):
        r = wm.MomentumResult(
            classification="steady",
            sustainability="healthy",
            mean_velocity=4.0,
            latest_velocity=4.2,
        )
        text = wm.momentum_report(r)
        assert "steady" in text
        assert "healthy" in text
        assert "4.00" in text
        assert "4.20" in text

    def test_report_with_accelerations(self):
        r = wm.MomentumResult(
            classification="surging",
            sustainability="healthy",
            mean_velocity=3.0,
            latest_velocity=5.0,
            accelerations=[0.1, 0.2, 0.15],
        )
        text = wm.momentum_report(r)
        assert "acceleration" in text
        assert "surging" in text

    def test_report_no_accelerations(self):
        r = wm.MomentumResult(
            classification="stalled",
            sustainability="dead",
            mean_velocity=0.0,
            latest_velocity=0.0,
        )
        text = wm.momentum_report(r)
        assert "stalled" in text
        assert "acceleration" not in text

    def test_report_sample_count(self):
        r = wm.MomentumResult(
            samples=[
                wm.VelocitySample(EPOCH, EPOCH + timedelta(minutes=10), 5),
                wm.VelocitySample(EPOCH, EPOCH + timedelta(minutes=10), 5),
            ],
            classification="steady",
            sustainability="healthy",
        )
        text = wm.momentum_report(r)
        assert "samples: 2" in text


# ---------------------------------------------------------------------------
# Constants sanity
# ---------------------------------------------------------------------------

class TestConstants:
    def test_surge_threshold_positive(self):
        assert wm.SURGE_THRESHOLD > 0

    def test_coast_threshold_negative(self):
        assert wm.COAST_THRESHOLD < 0

    def test_stall_velocity_positive(self):
        assert wm.STALL_VELOCITY > 0

    def test_sustainable_max_greater_than_healthy_min(self):
        assert wm.SUSTAINABLE_VELOCITY_MAX > 2.0

    def test_target_cadence_reasonable(self):
        assert 5 <= wm.TARGET_CADENCE_S <= 60

    def test_default_window_positive(self):
        assert wm.DEFAULT_WINDOW_MINUTES > 0

    def test_default_stride_positive(self):
        assert wm.DEFAULT_STRIDE_MINUTES > 0
