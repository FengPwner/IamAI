"""Tests for backlog_growth_predictor — forecast uncommitted file thresholds."""

import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "iamai"))

import backlog_growth_predictor as bgp


# ---------------------------------------------------------------------------
# BacklogSample construction
# ---------------------------------------------------------------------------

class TestBacklogSampleConstruction:
    def test_basic(self):
        s = bgp.BacklogSample(timestamp=1000.0, count=5)
        assert s.timestamp == 1000.0
        assert s.count == 5

    def test_zero_count(self):
        s = bgp.BacklogSample(timestamp=0.0, count=0)
        assert s.count == 0

    def test_negative_count_raises(self):
        with pytest.raises(ValueError, match="non-negative"):
            bgp.BacklogSample(timestamp=0.0, count=-1)

    def test_large_count(self):
        s = bgp.BacklogSample(timestamp=0.0, count=10_000)
        assert s.count == 10_000

    def test_immutable(self):
        s = bgp.BacklogSample(timestamp=0.0, count=5)
        with pytest.raises(AttributeError):
            s.count = 10  # type: ignore[misc]


# ---------------------------------------------------------------------------
# GrowthEstimate
# ---------------------------------------------------------------------------

class TestGrowthEstimate:
    def test_growing(self):
        ge = bgp.GrowthEstimate(rate=0.5, intercept=2.0, r_squared=0.95, sample_count=10)
        assert ge.is_growing()
        assert not ge.is_shrinking()
        assert not ge.is_stable()

    def test_shrinking(self):
        ge = bgp.GrowthEstimate(rate=-0.3, intercept=10.0, r_squared=0.8, sample_count=5)
        assert not ge.is_growing()
        assert ge.is_shrinking()
        assert not ge.is_stable()

    def test_stable(self):
        ge = bgp.GrowthEstimate(rate=0.0, intercept=5.0, r_squared=1.0, sample_count=20)
        assert not ge.is_growing()
        assert not ge.is_shrinking()
        assert ge.is_stable()

    def test_stable_custom_tolerance(self):
        ge = bgp.GrowthEstimate(rate=0.0005, intercept=5.0, r_squared=1.0, sample_count=20)
        assert ge.is_stable(tolerance=0.001)
        assert not ge.is_stable(tolerance=0.0001)

    def test_current_estimate_non_negative(self):
        # Negative projection clamped to zero
        ge = bgp.GrowthEstimate(rate=-10.0, intercept=5.0, r_squared=0.5, sample_count=3)
        assert ge.current_estimate() == 0.0

    def test_current_estimate_positive(self):
        ge = bgp.GrowthEstimate(rate=1.0, intercept=2.0, r_squared=0.9, sample_count=5)
        # intercept + rate * sample_count = 2 + 1*5 = 7
        assert ge.current_estimate() == 7.0


# ---------------------------------------------------------------------------
# fit_growth
# ---------------------------------------------------------------------------

class TestFitGrowth:
    def test_no_samples(self):
        assert bgp.fit_growth([]) is None

    def test_single_sample(self):
        samples = [bgp.BacklogSample(timestamp=0, count=5)]
        assert bgp.fit_growth(samples) is None

    def test_two_samples_growing(self):
        samples = [
            bgp.BacklogSample(timestamp=0, count=2),
            bgp.BacklogSample(timestamp=600, count=8),
        ]
        est = bgp.fit_growth(samples)
        assert est is not None
        assert est.rate > 0
        assert est.sample_count == 2

    def test_two_samples_shrinking(self):
        samples = [
            bgp.BacklogSample(timestamp=0, count=10),
            bgp.BacklogSample(timestamp=600, count=3),
        ]
        est = bgp.fit_growth(samples)
        assert est is not None
        assert est.rate < 0

    def test_perfect_linear_fit(self):
        # y = 2x + 1 -> perfect R² = 1.0
        samples = [
            bgp.BacklogSample(timestamp=i * 600, count=2 * i + 1)
            for i in range(10)
        ]
        est = bgp.fit_growth(samples)
        assert est is not None
        assert abs(est.r_squared - 1.0) < 1e-9
        assert abs(est.rate - 2.0) < 1e-9

    def test_flat_counts(self):
        samples = [bgp.BacklogSample(timestamp=i * 600, count=5) for i in range(10)]
        est = bgp.fit_growth(samples)
        assert est is not None
        assert abs(est.rate) < 1e-9
        assert est.r_squared == 1.0  # flat line is a perfect fit for flat data

    def test_noisy_fit(self):
        # Add some noise; R² should be < 1 but > 0 for a clear trend
        counts = [3, 5, 4, 7, 8, 6, 9, 11, 10, 12]
        samples = [
            bgp.BacklogSample(timestamp=i * 600, count=c)
            for i, c in enumerate(counts)
        ]
        est = bgp.fit_growth(samples)
        assert est is not None
        assert est.rate > 0
        assert 0 < est.r_squared <= 1.0

    def test_rate_matches_slope(self):
        # y = 3x + 0
        samples = [bgp.BacklogSample(timestamp=i * 600, count=3 * i) for i in range(5)]
        est = bgp.fit_growth(samples)
        assert est is not None
        assert abs(est.rate - 3.0) < 1e-9
        assert abs(est.intercept) < 1e-9

    def test_intercept_matches_offset(self):
        # y = 0x + 7 (flat at 7)
        samples = [bgp.BacklogSample(timestamp=i * 600, count=7) for i in range(5)]
        est = bgp.fit_growth(samples)
        assert est is not None
        assert abs(est.intercept - 7.0) < 1e-9


# ---------------------------------------------------------------------------
# classify_urgency
# ---------------------------------------------------------------------------

class TestClassifyUrgency:
    def test_critical(self):
        assert bgp.classify_urgency(0) == "critical"
        assert bgp.classify_urgency(-100) == "critical"

    def test_urgent(self):
        assert bgp.classify_urgency(1) == "urgent"
        assert bgp.classify_urgency(299) == "urgent"
        assert bgp.classify_urgency(300) == "urgent"

    def test_warning(self):
        assert bgp.classify_urgency(301) == "warning"
        assert bgp.classify_urgency(1800) == "warning"

    def test_watchful(self):
        assert bgp.classify_urgency(1801) == "watchful"
        assert bgp.classify_urgency(7200) == "watchful"

    def test_calm(self):
        assert bgp.classify_urgency(7201) == "calm"
        assert bgp.classify_urgency(99999) == "calm"

    def test_custom_thresholds(self):
        assert bgp.classify_urgency(50, urgent=100) == "urgent"
        assert bgp.classify_urgency(150, urgent=100, warning=200) == "warning"
        assert bgp.classify_urgency(250, urgent=100, warning=200, calm=300) == "watchful"
        assert bgp.classify_urgency(350, urgent=100, warning=200, calm=300) == "calm"


# ---------------------------------------------------------------------------
# predict_crossing
# ---------------------------------------------------------------------------

class TestPredictCrossing:
    def test_not_growing(self):
        est = bgp.GrowthEstimate(rate=-0.5, intercept=10, r_squared=0.8, sample_count=5)
        pred = bgp.predict_crossing(est, threshold=20)
        assert pred.seconds_until is None
        assert pred.urgency == "calm"

    def test_already_crossed(self):
        est = bgp.GrowthEstimate(rate=1.0, intercept=5, r_squared=0.9, sample_count=10)
        pred = bgp.predict_crossing(est, threshold=5, current_count=5)
        assert pred.seconds_until == 0.0
        assert pred.urgency == "critical"

    def test_already_exceeded(self):
        est = bgp.GrowthEstimate(rate=1.0, intercept=5, r_squared=0.9, sample_count=10)
        pred = bgp.predict_crossing(est, threshold=3, current_count=10)
        assert pred.seconds_until == 0.0
        assert pred.urgency == "critical"

    def test_growing_crossing(self):
        est = bgp.GrowthEstimate(rate=1.0, intercept=2, r_squared=0.9, sample_count=10)
        pred = bgp.predict_crossing(
            est, threshold=20, current_count=10, seconds_per_sample=600
        )
        assert pred.seconds_until is not None
        # remaining = 10 files; rate_per_sec = 1/600; seconds = 10 / (1/600) = 6000
        assert abs(pred.seconds_until - 6000.0) < 1e-6
        assert pred.threshold == 20

    def test_zero_rate(self):
        est = bgp.GrowthEstimate(rate=0.0, intercept=5, r_squared=1.0, sample_count=10)
        pred = bgp.predict_crossing(est, threshold=10)
        assert pred.seconds_until is None

    def test_very_slow_growth(self):
        est = bgp.GrowthEstimate(rate=0.001, intercept=2, r_squared=0.5, sample_count=5)
        pred = bgp.predict_crossing(
            est, threshold=100, current_count=2, seconds_per_sample=600
        )
        assert pred.seconds_until is not None
        assert pred.seconds_until > 0


# ---------------------------------------------------------------------------
# Prediction
# ---------------------------------------------------------------------------

class TestPrediction:
    def test_is_imminent_true(self):
        p = bgp.Prediction(threshold=10, seconds_until=120, urgency="urgent")
        assert p.is_imminent(horizon=300)

    def test_is_imminent_false(self):
        p = bgp.Prediction(threshold=50, seconds_until=7200, urgency="watchful")
        assert not p.is_imminent(horizon=300)

    def test_is_imminent_none(self):
        p = bgp.Prediction(threshold=10, seconds_until=None, urgency="calm")
        assert not p.is_imminent()

    def test_exact_horizon_boundary(self):
        p = bgp.Prediction(threshold=10, seconds_until=300, urgency="urgent")
        assert p.is_imminent(horizon=300)


# ---------------------------------------------------------------------------
# PredictorConfig
# ---------------------------------------------------------------------------

class TestPredictorConfig:
    def test_defaults(self):
        cfg = bgp.PredictorConfig()
        assert cfg.max_samples == 60
        assert cfg.min_samples_for_fit == 3
        assert cfg.thresholds == (10, 20, 50)

    def test_custom(self):
        cfg = bgp.PredictorConfig(
            max_samples=10,
            min_samples_for_fit=2,
            thresholds=(5, 15),
            urgent_seconds=60,
        )
        assert cfg.max_samples == 10
        assert cfg.thresholds == (5, 15)
        assert cfg.urgent_seconds == 60


# ---------------------------------------------------------------------------
# BacklogPredictor — stateful tracker
# ---------------------------------------------------------------------------

class TestBacklogPredictor:
    def test_empty_forecast(self):
        pred = bgp.BacklogPredictor()
        forecasts = pred.forecast()
        assert len(forecasts) == 3  # default thresholds: 10, 20, 50
        for f in forecasts:
            assert f.urgency == "unknown"
            assert f.seconds_until is None

    def test_observe_and_count(self):
        pred = bgp.BacklogPredictor()
        pred.observe(timestamp=0, count=3)
        assert pred.sample_count == 1
        assert pred.last_count == 3

    def test_enough_samples_for_fit(self):
        pred = bgp.BacklogPredictor()
        for i in range(5):
            pred.observe(timestamp=i * 600, count=i * 2 + 1)
        est = pred.growth_estimate()
        assert est is not None
        assert est.rate > 0
        assert est.sample_count == 5

    def test_forecast_with_growth(self):
        pred = bgp.BacklogPredictor()
        for i in range(5):
            pred.observe(timestamp=i * 600, count=i * 2 + 1)
        forecasts = pred.forecast()
        assert len(forecasts) == 3
        # At least the threshold=10 should have a finite prediction since
        # current count is ~9 (last sample i=4 → count=9)
        growing = [f for f in forecasts if f.seconds_until is not None]
        assert len(growing) >= 1

    def test_forecast_with_shrinking(self):
        pred = bgp.BacklogPredictor()
        for i in range(5):
            pred.observe(timestamp=i * 600, count=20 - i * 3)
        forecasts = pred.forecast()
        # All should be calm (no crossing predicted)
        for f in forecasts:
            assert f.seconds_until is None

    def test_sample_window_limit(self):
        cfg = bgp.PredictorConfig(max_samples=5)
        pred = bgp.BacklogPredictor(config=cfg)
        for i in range(20):
            pred.observe(timestamp=i * 600, count=i)
        assert pred.sample_count == 5

    def test_most_urgent(self):
        pred = bgp.BacklogPredictor()
        # Linear growth: count = i
        for i in range(10):
            pred.observe(timestamp=i * 600, count=i * 2)
        most = pred.most_urgent()
        # The smallest threshold (10) should be crossed first
        assert most is not None
        assert most.threshold == 10

    def test_most_urgent_none_when_calm(self):
        pred = bgp.BacklogPredictor()
        for i in range(5):
            pred.observe(timestamp=i * 600, count=2)  # flat at 2
        most = pred.most_urgent()
        assert most is None

    def test_summary_not_enough_data(self):
        pred = bgp.BacklogPredictor()
        assert "not enough data" in pred.summary()

    def test_summary_growing(self):
        pred = bgp.BacklogPredictor()
        for i in range(5):
            pred.observe(timestamp=i * 600, count=i * 3)
        s = pred.summary()
        assert "growing" in s

    def test_summary_shrinking(self):
        pred = bgp.BacklogPredictor()
        for i in range(5):
            pred.observe(timestamp=i * 600, count=20 - i * 4)
        s = pred.summary()
        assert "shrinking" in s

    def test_clear(self):
        pred = bgp.BacklogPredictor()
        pred.observe(timestamp=0, count=5)
        pred.observe(timestamp=600, count=10)
        pred.clear()
        assert pred.sample_count == 0
        assert pred.last_count == 0

    def test_observe_default_timestamp(self):
        pred = bgp.BacklogPredictor()
        before = time.time()
        sample = pred.observe(count=5)
        after = time.time()
        assert before <= sample.timestamp <= after

    def test_custom_thresholds(self):
        cfg = bgp.PredictorConfig(thresholds=(5, 100))
        pred = bgp.BacklogPredictor(config=cfg)
        forecasts = pred.forecast()
        assert len(forecasts) == 2
        assert forecasts[0].threshold == 5
        assert forecasts[1].threshold == 100


# ---------------------------------------------------------------------------
# Integration: end-to-end scenario
# ---------------------------------------------------------------------------

class TestIntegration:
    def test_writer_batch_scenario(self):
        """Simulate a writer producing strokes faster than batch commits."""
        pred = bgp.BacklogPredictor()

        # Simulate: every 10 minutes the pending count grows by ~3 files
        # (writer makes 3 strokes, batch commits every 10 min but is slow)
        observations = [
            (0, 2),
            (600, 5),
            (1200, 8),
            (1800, 11),
            (2400, 14),
            (3000, 17),
        ]
        for ts, cnt in observations:
            pred.observe(timestamp=ts, count=cnt)

        forecasts = pred.forecast()
        # threshold 10 should already be crossed (current = 17)
        t10 = next(f for f in forecasts if f.threshold == 10)
        assert t10.seconds_until == 0.0
        assert t10.urgency == "critical"

        # threshold 20 should be reachable in the near future
        t20 = next(f for f in forecasts if f.threshold == 20)
        assert t20.seconds_until is not None
        assert t20.seconds_until > 0

        # threshold 50 should be further out
        t50 = next(f for f in forecasts if f.threshold == 50)
        assert t50.seconds_until is not None
        if t20.seconds_until is not None:
            assert t50.seconds_until > t20.seconds_until

    def test_batch_catches_up(self):
        """After a commit, backlog drops — growth becomes negative."""
        pred = bgp.BacklogPredictor()
        observations = [
            (0, 2),
            (600, 5),
            (1200, 8),
            (1800, 2),   # batch committed, dropped to 2
            (2400, 5),
            (3000, 8),
            (3600, 2),   # another batch commit
        ]
        for ts, cnt in observations:
            pred.observe(timestamp=ts, count=cnt)

        est = pred.growth_estimate()
        assert est is not None
        # Sawtooth pattern: rate should be near zero over full window
        # (growth and drops cancel out)
        assert abs(est.rate) < 1.5  # not a clean trend

    def test_predictor_after_clear(self):
        """After clearing, predictor resets cleanly."""
        pred = bgp.BacklogPredictor()
        for i in range(10):
            pred.observe(timestamp=i * 600, count=i * 5)
        pred.clear()
        assert pred.sample_count == 0
        forecasts = pred.forecast()
        for f in forecasts:
            assert f.urgency == "unknown"
