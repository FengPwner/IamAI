"""Tests for iamai.process_resilience module."""

import pytest

from iamai.process_resilience import (
    ProcessResilience,
    cadence_variance,
    compute_intervals,
    detect_recovery,
    resilience_report,
    resilience_score,
    split_at_epoch,
    stability_index,
    stroke_rate,
    throughput_retention,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_strokes(start, interval, count, jitter=None):
    """Generate a sequence of stroke timestamps with optional jitter."""
    import random

    if jitter is not None:
        random.seed(42)
    times = []
    t = start
    for _ in range(count):
        times.append(t)
        delta = interval
        if jitter:
            delta += random.uniform(-jitter, jitter)
        t += max(0.1, delta)
    return times


@pytest.fixture
def clean_restart():
    """20 strokes at 15s, 120s gap, 30 strokes at 15s (no jitter)."""
    pre = _make_strokes(1000.0, 15.0, 20)
    post_start = pre[-1] + 120.0
    post = _make_strokes(post_start, 15.0, 30)
    return pre, post, pre[-1] + 60.0  # restart_epoch in the gap


@pytest.fixture
def jittery_restart():
    """20 clean strokes, 300s gap, 30 strokes with heavy jitter."""
    pre = _make_strokes(1000.0, 15.0, 20)
    post_start = pre[-1] + 300.0
    post = _make_strokes(post_start, 15.0, 30, jitter=10.0)
    return pre, post, pre[-1] + 150.0


@pytest.fixture
def fast_recovery():
    """10 strokes, 30s gap, 20 tight strokes."""
    pre = _make_strokes(1000.0, 15.0, 10)
    post_start = pre[-1] + 30.0
    post = _make_strokes(post_start, 15.0, 20, jitter=0.5)
    return pre, post, pre[-1] + 15.0


@pytest.fixture
def no_recovery():
    """10 strokes, 60s gap, 10 strokes with extreme jitter (never settles)."""
    pre = _make_strokes(1000.0, 15.0, 10)
    post_start = pre[-1] + 60.0
    post = _make_strokes(post_start, 15.0, 10, jitter=14.0)
    return pre, post, pre[-1] + 30.0


# ---------------------------------------------------------------------------
# compute_intervals
# ---------------------------------------------------------------------------


class TestComputeIntervals:
    def test_basic(self):
        assert compute_intervals([1.0, 2.0, 3.5]) == [1.0, 1.5]

    def test_empty(self):
        assert compute_intervals([]) == []

    def test_single(self):
        assert compute_intervals([5.0]) == []

    def test_drops_non_positive(self):
        assert compute_intervals([1.0, 1.0, 3.0]) == [2.0]

    def test_reverse_order_dropped(self):
        result = compute_intervals([5.0, 3.0, 7.0])
        assert result == [4.0]  # 3→5 dropped (negative), 3→7 kept


# ---------------------------------------------------------------------------
# split_at_epoch
# ---------------------------------------------------------------------------


class TestSplitAtEpoch:
    def test_basic_split(self):
        pre, post = split_at_epoch([1, 2, 3, 4, 5], 3.0)
        assert pre == [1, 2]
        assert post == [3, 4, 5]

    def test_all_before(self):
        pre, post = split_at_epoch([1, 2, 3], 10.0)
        assert pre == [1, 2, 3]
        assert post == []

    def test_all_after(self):
        pre, post = split_at_epoch([5, 6, 7], 1.0)
        assert pre == []
        assert post == [5, 6, 7]

    def test_empty(self):
        pre, post = split_at_epoch([], 5.0)
        assert pre == []
        assert post == []


# ---------------------------------------------------------------------------
# detect_recovery
# ---------------------------------------------------------------------------


class TestDetectRecovery:
    def test_clean_intervals(self):
        intervals = [15.0] * 10
        idx = detect_recovery(intervals, target=15.0, tolerance=0.20, hold=5)
        assert idx == 0  # recovered from the start

    def test_slow_settle(self):
        # first 4 out of band, then 5 in band
        intervals = [30.0, 30.0, 30.0, 30.0, 15.0, 15.0, 15.0, 15.0, 15.0]
        idx = detect_recovery(intervals, target=15.0, tolerance=0.20, hold=5)
        assert idx == 4

    def test_never_recovers(self):
        intervals = [30.0, 1.0, 30.0, 1.0, 30.0, 1.0]
        idx = detect_recovery(intervals, target=15.0, tolerance=0.20, hold=3)
        assert idx is None

    def test_invalid_tolerance(self):
        with pytest.raises(ValueError):
            detect_recovery([15.0], target=15.0, tolerance=0, hold=5)

    def test_invalid_hold(self):
        with pytest.raises(ValueError):
            detect_recovery([15.0], target=15.0, tolerance=0.2, hold=0)


# ---------------------------------------------------------------------------
# stroke_rate
# ---------------------------------------------------------------------------


class TestStrokeRate:
    def test_basic(self):
        assert stroke_rate([15.0, 15.0, 15.0]) == pytest.approx(3.0 / 45.0)

    def test_empty(self):
        assert stroke_rate([]) == 0.0

    def test_single(self):
        assert stroke_rate([10.0]) == pytest.approx(0.1)


# ---------------------------------------------------------------------------
# throughput_retention
# ---------------------------------------------------------------------------


class TestThroughputRetention:
    def test_equal_rates(self):
        assert throughput_retention(0.066, 0.066) == pytest.approx(1.0)

    def test_half_throughput(self):
        assert throughput_retention(0.1, 0.05) == pytest.approx(0.5)

    def test_double_throughput_capped(self):
        result = throughput_retention(0.05, 0.2)
        assert result <= 2.0

    def test_zero_pre_rate(self):
        assert throughput_retention(0.0, 0.1) == 1.0


# ---------------------------------------------------------------------------
# cadence_variance
# ---------------------------------------------------------------------------


class TestCadenceVariance:
    def test_constant(self):
        assert cadence_variance([15.0, 15.0, 15.0]) == 0.0

    def test_variable(self):
        result = cadence_variance([10.0, 20.0, 30.0])
        assert result > 0

    def test_too_few(self):
        assert cadence_variance([15.0]) == 0.0

    def test_empty(self):
        assert cadence_variance([]) == 0.0


# ---------------------------------------------------------------------------
# stability_index
# ---------------------------------------------------------------------------


class TestStabilityIndex:
    def test_equal_variance(self):
        assert stability_index(10.0, 10.0) == pytest.approx(1.0)

    def test_worse_after(self):
        result = stability_index(5.0, 20.0)
        assert result == pytest.approx(4.0)

    def test_better_after(self):
        result = stability_index(20.0, 5.0)
        assert result == pytest.approx(0.25)

    def test_zero_pre(self):
        assert stability_index(0.0, 5.0) == 1.0

    def test_capped(self):
        result = stability_index(1.0, 100.0)
        assert result <= 10.0


# ---------------------------------------------------------------------------
# resilience_score
# ---------------------------------------------------------------------------


class TestResilienceScore:
    def test_perfect(self):
        score = resilience_score(
            recovery_time=10.0,
            throughput_ret=1.0,
            stability_idx=1.0,
            observation_window=100.0,
        )
        assert 0.0 <= score <= 1.0
        assert score > 0.5  # should be high

    def test_no_recovery(self):
        score = resilience_score(
            recovery_time=None,
            throughput_ret=0.5,
            stability_idx=5.0,
            observation_window=100.0,
        )
        assert score < 0.4

    def test_bounds(self):
        score = resilience_score(0.0, 1.0, 1.0, 100.0)
        assert 0.0 <= score <= 1.0

    def test_zero_window(self):
        score = resilience_score(0.0, 1.0, 1.0, 0.0)
        assert 0.0 <= score <= 1.0


# ---------------------------------------------------------------------------
# ProcessResilience (integration)
# ---------------------------------------------------------------------------


class TestProcessResilience:
    def test_clean_restart(self, clean_restart):
        pre, post, restart_epoch = clean_restart
        all_ts = pre + post
        pr = ProcessResilience(target_interval=15.0)
        pr.ingest(all_ts, restart_epoch)
        report = pr.report()
        assert report.recovered is True
        assert report.throughput_retention == pytest.approx(1.0, abs=0.1)
        assert report.resilience_score > 0.5

    def test_jittery_restart(self, jittery_restart):
        pre, post, restart_epoch = jittery_restart
        all_ts = pre + post
        pr = ProcessResilience(target_interval=15.0, tolerance=0.20, hold=5)
        pr.ingest(all_ts, restart_epoch)
        report = pr.report()
        # may or may not recover depending on jitter
        assert 0.0 <= report.resilience_score <= 1.0
        assert report.pre_intervals == 19  # 20 strokes → 19 intervals
        assert report.post_intervals >= 0

    def test_fast_recovery(self, fast_recovery):
        pre, post, restart_epoch = fast_recovery
        all_ts = pre + post
        pr = ProcessResilience(target_interval=15.0, hold=3)
        pr.ingest(all_ts, restart_epoch)
        report = pr.report()
        assert report.recovered is True
        assert report.resilience_score > 0.5

    def test_no_recovery(self, no_recovery):
        pre, post, restart_epoch = no_recovery
        all_ts = pre + post
        pr = ProcessResilience(target_interval=15.0, hold=5)
        pr.ingest(all_ts, restart_epoch)
        report = pr.report()
        assert report.recovered is False
        assert report.resilience_score < 0.5

    def test_empty_post(self):
        pre = _make_strokes(1000.0, 15.0, 10)
        pr = ProcessResilience()
        pr.ingest(pre, 2000.0)  # restart after all strokes
        report = pr.report()
        assert report.recovered is False
        assert report.post_intervals == 0

    def test_report_as_dict(self, clean_restart):
        pre, post, restart_epoch = clean_restart
        pr = ProcessResilience()
        pr.ingest(pre + post, restart_epoch)
        d = pr.report().as_dict()
        assert "resilience_score" in d
        assert "recovery_time" in d
        assert "recovered" in d


# ---------------------------------------------------------------------------
# convenience function
# ---------------------------------------------------------------------------


class TestConvenience:
    def test_resilience_report(self, clean_restart):
        pre, post, restart_epoch = clean_restart
        d = resilience_report(pre + post, restart_epoch)
        assert isinstance(d, dict)
        assert d["recovered"] is True
