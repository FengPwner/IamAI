"""Tests for commit_rhythm_regularity module."""

import pytest
import sys
from pathlib import Path

# allow direct import from repo root
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from commit_rhythm_regularity import (
    RhythmReport,
    THRESHOLD_REGULAR,
    THRESHOLD_VARIABLE,
    _mean,
    _stddev,
    analyze,
    classify,
    format_human,
)


# ── classify ────────────────────────────────────────────────────


class TestClassify:
    def test_regular_low_cv(self):
        assert classify(0.0) == "regular"
        assert classify(0.1) == "regular"
        assert classify(0.49) == "regular"

    def test_variable_mid_cv(self):
        assert classify(0.5) == "variable"
        assert classify(0.75) == "variable"
        assert classify(0.99) == "variable"

    def test_erratic_high_cv(self):
        assert classify(1.0) == "erratic"
        assert classify(2.5) == "erratic"
        assert classify(100.0) == "erratic"

    def test_boundary_exact(self):
        assert classify(THRESHOLD_REGULAR) == "variable"
        assert classify(THRESHOLD_VARIABLE) == "erratic"


# ── _mean ───────────────────────────────────────────────────────


class TestMean:
    def test_empty(self):
        assert _mean([]) == 0.0

    def test_single(self):
        assert _mean([42.0]) == 42.0

    def test_multiple(self):
        assert _mean([10.0, 20.0, 30.0]) == pytest.approx(20.0)

    def test_negative(self):
        assert _mean([-5.0, 5.0]) == pytest.approx(0.0)


# ── _stddev ─────────────────────────────────────────────────────


class TestStddev:
    def test_single_value(self):
        assert _stddev([10.0], 10.0) == 0.0

    def test_identical_values(self):
        assert _stddev([5.0, 5.0, 5.0], 5.0) == 0.0

    def test_known_spread(self):
        # [2, 4, 4, 4, 5, 5, 7, 9] mean=5, sample stddev = sqrt(32/7) ≈ 2.138
        values = [2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0]
        m = _mean(values)
        sd = _stddev(values, m)
        assert sd == pytest.approx(2.138, abs=0.01)

    def test_two_values(self):
        # sample stddev of [0, 10] with mean 5 = sqrt(50) ≈ 7.07
        sd = _stddev([0.0, 10.0], 5.0)
        assert sd == pytest.approx(7.071, abs=0.01)


# ── analyze ─────────────────────────────────────────────────────


class TestAnalyze:
    def test_insufficient_data_two(self):
        with pytest.raises(ValueError, match="at least 3"):
            analyze([100.0, 50.0])

    def test_insufficient_data_one(self):
        with pytest.raises(ValueError, match="at least 3"):
            analyze([100.0])

    def test_identical_timestamps(self):
        with pytest.raises(ValueError, match="identical"):
            analyze([100.0, 100.0, 100.0])

    def test_perfectly_regular(self):
        # commits every 60 seconds exactly, newest first
        timestamps = [300.0, 240.0, 180.0, 120.0, 60.0, 0.0]
        report = analyze(timestamps)
        assert report.commit_count == 6
        assert report.mean_interval == pytest.approx(60.0)
        assert report.stddev_interval == pytest.approx(0.0)
        assert report.cv == pytest.approx(0.0)
        assert report.classification == "regular"
        assert report.burst_count == 0
        assert report.max_gap == pytest.approx(60.0)
        assert report.max_gap_ratio == pytest.approx(1.0)

    def test_bursty_pattern(self):
        # mostly 100s apart, but two commits 5s apart (burst)
        timestamps = [505.0, 500.0, 400.0, 300.0, 200.0, 100.0, 0.0]
        report = analyze(timestamps)
        assert report.burst_count >= 1  # the 5s gap is < 10% of mean (~83.3s)

    def test_erratic_timing(self):
        # wildly varying intervals
        timestamps = [1000.0, 999.0, 900.0, 500.0, 490.0, 10.0, 0.0]
        report = analyze(timestamps)
        assert report.cv > 1.0
        assert report.classification == "erratic"

    def test_variable_timing(self):
        # moderate variation
        timestamps = [600.0, 500.0, 420.0, 350.0, 260.0, 180.0, 100.0, 0.0]
        report = analyze(timestamps)
        # intervals: 100, 80, 70, 90, 80, 80, 100 → mean≈85.7, cv moderate
        assert 0.0 < report.cv < 1.0

    def test_max_gap_detection(self):
        # one big gap in an otherwise regular sequence
        timestamps = [1100.0, 1000.0, 900.0, 800.0, 300.0, 200.0, 100.0, 0.0]
        report = analyze(timestamps)
        # the gap between 800 and 300 = 500s should be the max
        assert report.max_gap == pytest.approx(500.0)
        assert report.max_gap_ratio > 2.0


# ── RhythmReport.to_dict ────────────────────────────────────────


class TestRhythmReportDict:
    def test_keys_present(self):
        report = RhythmReport(
            commit_count=10,
            mean_interval=120.5,
            stddev_interval=30.2,
            cv=0.251,
            max_gap=300.0,
            max_gap_ratio=2.49,
            burst_count=1,
            classification="regular",
        )
        d = report.to_dict()
        assert d["commit_count"] == 10
        assert d["mean_interval_s"] == 120.5
        assert d["stddev_interval_s"] == 30.2
        assert d["cv"] == 0.251
        assert d["max_gap_s"] == 300.0
        assert d["max_gap_ratio"] == 2.49
        assert d["burst_count"] == 1
        assert d["classification"] == "regular"

    def test_rounding(self):
        report = RhythmReport(
            commit_count=5,
            mean_interval=123.456789,
            stddev_interval=45.6789,
            cv=0.36912345,
            max_gap=999.999,
            max_gap_ratio=8.12345,
            burst_count=0,
            classification="variable",
        )
        d = report.to_dict()
        assert d["mean_interval_s"] == 123.5       # 1 decimal
        assert d["stddev_interval_s"] == 45.7
        assert d["cv"] == 0.369                    # 3 decimals
        assert d["max_gap_ratio"] == 8.12          # 2 decimals


# ── format_human ────────────────────────────────────────────────


class TestFormatHuman:
    def test_contains_key_fields(self):
        report = RhythmReport(
            commit_count=50,
            mean_interval=600.0,
            stddev_interval=150.0,
            cv=0.25,
            max_gap=1800.0,
            max_gap_ratio=3.0,
            burst_count=2,
            classification="regular",
        )
        text = format_human(report)
        assert "50" in text
        assert "600" in text
        assert "regular" in text
        assert "150" in text
        assert "1800" in text
        assert "2" in text

    def test_minute_conversion(self):
        report = RhythmReport(
            commit_count=10,
            mean_interval=600.0,
            stddev_interval=0.0,
            cv=0.0,
            max_gap=600.0,
            max_gap_ratio=1.0,
            burst_count=0,
            classification="regular",
        )
        text = format_human(report)
        assert "10.0 min" in text


# ── integration: analyze + classify consistency ─────────────────


class TestIntegration:
    def test_regular_stays_regular(self):
        """a perfectly spaced sequence must classify as regular."""
        ts = [float(1000 - i * 100) for i in range(20)]
        report = analyze(ts)
        assert report.classification == "regular"
        assert report.cv == pytest.approx(0.0, abs=0.01)

    def test_more_commits_more_data(self):
        """analyzing more commits should not crash and should use all data."""
        ts = [float(10000 - i * 50) for i in range(200)]
        report = analyze(ts)
        assert report.commit_count == 200
        assert report.mean_interval == pytest.approx(50.0)

    def test_realistic_stall_pattern(self):
        """simulate a writer that stalls for 30 min then bursts 5 commits."""
        # 10 commits at 60s, then 1800s gap, then 5 commits at 10s
        base = 0.0
        ts = []
        for i in range(10):
            ts.append(base)
            base += 60
        base += 1800  # stall
        for i in range(5):
            ts.append(base)
            base += 10
        ts.reverse()  # newest first
        report = analyze(ts)
        assert report.max_gap >= 1800.0
        assert report.burst_count >= 3  # the 10s intervals are bursts
        assert report.classification == "erratic"
