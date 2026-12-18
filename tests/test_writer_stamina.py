#!/usr/bin/env python3
"""Tests for writer_stamina.py — 52 tests covering run detection, classification,
scoring, stamina analysis, edge cases, and report formatting."""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "iamai"))

import writer_stamina as ws


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

EPOCH = datetime(2026, 12, 18, 0, 0, 0, tzinfo=timezone.utc)


def _ts(offset_seconds: float) -> datetime:
    """Return a timestamp at EPOCH + offset_seconds."""
    return EPOCH + timedelta(seconds=offset_seconds)


def _make_strokes(count: int, start_offset: float = 0, gap: float = 15.0) -> list:
    """Generate a list of evenly-spaced timestamps."""
    return [_ts(start_offset + i * gap) for i in range(count)]


# ---------------------------------------------------------------------------
# classify_run
# ---------------------------------------------------------------------------

class TestClassifyRun:
    def test_marathon_at_boundary(self):
        assert ws.classify_run(14400) == "marathon"

    def test_marathon_above(self):
        assert ws.classify_run(20000) == "marathon"

    def test_steady_upper(self):
        assert ws.classify_run(14399) == "steady"

    def test_steady_lower(self):
        assert ws.classify_run(3600) == "steady"

    def test_sprint_upper(self):
        assert ws.classify_run(3599) == "sprint"

    def test_sprint_lower(self):
        assert ws.classify_run(600) == "sprint"

    def test_fragile_upper(self):
        assert ws.classify_run(599) == "fragile"

    def test_fragile_at_zero(self):
        assert ws.classify_run(0) == "fragile"

    def test_negative(self):
        assert ws.classify_run(-100) == "fragile"


# ---------------------------------------------------------------------------
# CleanRun dataclass
# ---------------------------------------------------------------------------

class TestCleanRun:
    def _run(self, duration_s, stroke_count=10, gaps=None):
        start = EPOCH
        end = start + timedelta(seconds=duration_s)
        return ws.CleanRun(
            start=start, end=end, stroke_count=stroke_count,
            gaps=gaps or [15.0] * (stroke_count - 1),
        )

    def test_duration_seconds(self):
        r = self._run(3600)
        assert r.duration_seconds == 3600.0

    def test_duration_minutes(self):
        r = self._run(3600)
        assert r.duration_minutes == 60.0

    def test_duration_hours(self):
        r = self._run(7200)
        assert r.duration_hours == 2.0

    def test_mean_gap(self):
        r = self._run(300, gaps=[10.0, 20.0, 30.0])
        assert r.mean_gap == 20.0

    def test_mean_gap_empty(self):
        r = self._run(0, stroke_count=1, gaps=[])
        assert r.mean_gap == 0.0

    def test_max_gap(self):
        r = self._run(300, gaps=[10.0, 50.0, 30.0])
        assert r.max_gap == 50.0

    def test_max_gap_empty(self):
        r = self._run(0, stroke_count=1, gaps=[])
        assert r.max_gap == 0.0

    def test_classification_marathon(self):
        r = self._run(15000)
        assert r.classification == "marathon"

    def test_classification_fragile(self):
        r = self._run(100)
        assert r.classification == "fragile"


# ---------------------------------------------------------------------------
# split_into_runs
# ---------------------------------------------------------------------------

class TestSplitIntoRuns:
    def test_empty(self):
        assert ws.split_into_runs([]) == []

    def test_single_timestamp(self):
        result = ws.split_into_runs([EPOCH])
        assert result == []  # need at least 2 strokes

    def test_two_close_timestamps(self):
        ts = [_ts(0), _ts(15)]
        runs = ws.split_into_runs(ts, gap_threshold_s=300)
        assert len(runs) == 1
        assert runs[0].stroke_count == 2

    def test_single_run_no_disruption(self):
        ts = _make_strokes(20, gap=15.0)
        runs = ws.split_into_runs(ts, gap_threshold_s=300)
        assert len(runs) == 1
        assert runs[0].stroke_count == 20

    def test_two_runs_one_gap(self):
        ts = _make_strokes(10, gap=15.0) + _make_strokes(10, start_offset=600, gap=15.0)
        runs = ws.split_into_runs(ts, gap_threshold_s=300)
        assert len(runs) == 2
        assert runs[0].stroke_count == 10
        assert runs[1].stroke_count == 10

    def test_three_runs(self):
        r1 = _make_strokes(5, start_offset=0, gap=15.0)
        r2 = _make_strokes(5, start_offset=400, gap=15.0)
        r3 = _make_strokes(5, start_offset=800, gap=15.0)
        runs = ws.split_into_runs(r1 + r2 + r3, gap_threshold_s=300)
        assert len(runs) == 3

    def test_unsorted_input_gets_sorted(self):
        ts = [_ts(100), _ts(0), _ts(50), _ts(150)]
        runs = ws.split_into_runs(ts, gap_threshold_s=300)
        assert len(runs) == 1
        assert runs[0].stroke_count == 4

    def test_gap_exactly_at_threshold(self):
        ts = [_ts(0), _ts(15), _ts(315), _ts(330)]
        runs = ws.split_into_runs(ts, gap_threshold_s=300)
        # gap of exactly 300 is NOT > 300, so should be one run
        assert len(runs) == 1

    def test_gap_just_over_threshold(self):
        ts = [_ts(0), _ts(15), _ts(316), _ts(331)]
        runs = ws.split_into_runs(ts, gap_threshold_s=300)
        assert len(runs) == 2

    def test_naive_timestamps_treated_as_utc(self):
        base = datetime(2026, 12, 18, 0, 0, 0)
        ts = [base + timedelta(seconds=i * 15) for i in range(5)]
        runs = ws.split_into_runs(ts, gap_threshold_s=300)
        assert len(runs) == 1

    def test_large_gap_splits(self):
        ts = [_ts(0), _ts(15), _ts(30), _ts(1000), _ts(1015), _ts(1030)]
        runs = ws.split_into_runs(ts, gap_threshold_s=300)
        assert len(runs) == 2

    def test_trailing_single_stroke_ignored(self):
        # Last "run" has only 1 stroke after a big gap — should be ignored
        ts = _make_strokes(5, gap=15.0) + [_ts(1000)]
        runs = ws.split_into_runs(ts, gap_threshold_s=300)
        assert len(runs) == 1
        assert runs[0].stroke_count == 5


# ---------------------------------------------------------------------------
# compute_score
# ---------------------------------------------------------------------------

class TestComputeScore:
    def test_no_runs(self):
        assert ws.compute_score([]) == 0.0

    def test_single_long_run(self):
        runs = [ws.CleanRun(
            start=EPOCH, end=EPOCH + timedelta(hours=5),
            stroke_count=1000, gaps=[15.0] * 999,
        )]
        score = ws.compute_score(runs)
        # duration_score = min(300/240, 1.0) = 1.0
        # fragility_score = 1.0 (no fragile runs)
        # consistency_score = 0.5 (single run)
        # total = 0.4*1.0 + 0.35*1.0 + 0.25*0.5 = 0.875
        assert abs(score - 0.875) < 0.01

    def test_all_fragile_runs(self):
        runs = []
        for i in range(5):
            start = EPOCH + timedelta(hours=i)
            end = start + timedelta(minutes=3)
            runs.append(ws.CleanRun(
                start=start, end=end, stroke_count=12,
                gaps=[15.0] * 11,
            ))
        score = ws.compute_score(runs)
        # All fragile → fragility_score = 0
        # Median duration = 3 min → duration_score = 3/240 ≈ 0.0125
        # All same duration → consistency = 1.0
        # total = 0.4*0.0125 + 0.35*0.0 + 0.25*1.0 ≈ 0.255
        assert score < 0.3

    def test_mixed_runs(self):
        runs = [
            ws.CleanRun(
                start=EPOCH, end=EPOCH + timedelta(hours=2),
                stroke_count=400, gaps=[15.0] * 399,
            ),
            ws.CleanRun(
                start=EPOCH + timedelta(hours=3),
                end=EPOCH + timedelta(hours=5),
                stroke_count=400, gaps=[15.0] * 399,
            ),
        ]
        score = ws.compute_score(runs)
        assert 0.5 < score < 1.0

    def test_score_bounded_zero_to_one(self):
        runs = [ws.CleanRun(
            start=EPOCH, end=EPOCH + timedelta(hours=10),
            stroke_count=2000, gaps=[15.0] * 1999,
        )]
        score = ws.compute_score(runs)
        assert 0.0 <= score <= 1.0


# ---------------------------------------------------------------------------
# classify_stamina
# ---------------------------------------------------------------------------

class TestClassifyStamina:
    def test_iron_at_boundary(self):
        assert ws.classify_stamina(0.8) == "iron"

    def test_iron_above(self):
        assert ws.classify_stamina(0.95) == "iron"

    def test_fit_upper(self):
        assert ws.classify_stamina(0.79) == "fit"

    def test_fit_lower(self):
        assert ws.classify_stamina(0.5) == "fit"

    def test_tired_upper(self):
        assert ws.classify_stamina(0.49) == "tired"

    def test_tired_lower(self):
        assert ws.classify_stamina(0.3) == "tired"

    def test_exhausted_upper(self):
        assert ws.classify_stamina(0.29) == "exhausted"

    def test_exhausted_zero(self):
        assert ws.classify_stamina(0.0) == "exhausted"


# ---------------------------------------------------------------------------
# analyse (integration)
# ---------------------------------------------------------------------------

class TestAnalyse:
    def test_empty(self):
        result = ws.analyse([])
        assert result.total_strokes == 0
        assert result.run_count == 0
        assert result.score == 0.0
        assert result.stamina_class == "exhausted"

    def test_healthy_writer(self):
        # 2 hours of continuous writing
        ts = _make_strokes(480, gap=15.0)
        result = ws.analyse(ts)
        assert result.total_strokes == 480
        assert result.run_count == 1
        assert result.longest_run.duration_hours == pytest.approx(2.0, abs=0.01)
        assert result.stamina_class in ("fit", "iron")

    def test_stalled_writer(self):
        # Multiple short bursts separated by long gaps
        all_ts = []
        for i in range(6):
            chunk = _make_strokes(10, start_offset=i * 600, gap=15.0)
            all_ts.extend(chunk)
        result = ws.analyse(all_ts, gap_threshold_s=300)
        assert result.run_count >= 2
        assert result.fragile_ratio > 0

    def test_unsorted_input(self):
        ts = _make_strokes(20, gap=15.0)
        ts.reverse()
        result = ws.analyse(ts)
        assert result.total_strokes == 20
        assert result.run_count == 1

    def test_median_run_minutes(self):
        ts = _make_strokes(100, gap=15.0) + _make_strokes(100, start_offset=3000, gap=15.0)
        result = ws.analyse(ts, gap_threshold_s=300)
        assert result.median_run_minutes > 0

    def test_longest_shortest(self):
        r1 = _make_strokes(50, start_offset=0, gap=15.0)
        r2 = _make_strokes(100, start_offset=2000, gap=15.0)
        result = ws.analyse(r1 + r2, gap_threshold_s=300)
        assert result.longest_run.stroke_count == 100
        assert result.shortest_run.stroke_count == 50

    def test_fragile_count(self):
        # One long run + two fragile runs
        ts = (
            _make_strokes(200, start_offset=0, gap=15.0)
            + _make_strokes(3, start_offset=5000, gap=15.0)
            + _make_strokes(3, start_offset=6000, gap=15.0)
        )
        result = ws.analyse(ts, gap_threshold_s=300)
        assert result.fragile_count >= 1


# ---------------------------------------------------------------------------
# stamina_report
# ---------------------------------------------------------------------------

class TestStaminaReport:
    def test_empty_result(self):
        result = ws.StaminaResult(
            runs=[], gap_threshold_s=300, total_strokes=0,
            score=0.0, stamina_class="exhausted",
        )
        report = ws.stamina_report(result)
        assert "exhausted" in report
        assert "0.00" in report
        assert "0 runs" in report

    def test_normal_result(self):
        runs = [ws.CleanRun(
            start=EPOCH, end=EPOCH + timedelta(hours=2),
            stroke_count=480, gaps=[15.0] * 479,
        )]
        result = ws.StaminaResult(
            runs=runs, gap_threshold_s=300, total_strokes=480,
            score=0.75, stamina_class="fit",
        )
        report = ws.stamina_report(result)
        assert "fit" in report
        assert "480 strokes" in report
        assert "2.0h" in report

    def test_report_has_fragile_ratio(self):
        result = ws.StaminaResult(
            runs=[], gap_threshold_s=300, total_strokes=0,
            score=0.0, stamina_class="exhausted",
        )
        report = ws.stamina_report(result)
        assert "fragile" in report


# ---------------------------------------------------------------------------
# StaminaResult properties
# ---------------------------------------------------------------------------

class TestStaminaResultProperties:
    def test_run_count(self):
        r = ws.StaminaResult(runs=[], gap_threshold_s=300, total_strokes=0,
                             score=0.0, stamina_class="exhausted")
        assert r.run_count == 0

    def test_longest_run_none(self):
        r = ws.StaminaResult(runs=[], gap_threshold_s=300, total_strokes=0,
                             score=0.0, stamina_class="exhausted")
        assert r.longest_run is None

    def test_shortest_run_none(self):
        r = ws.StaminaResult(runs=[], gap_threshold_s=300, total_strokes=0,
                             score=0.0, stamina_class="exhausted")
        assert r.shortest_run is None

    def test_median_run_minutes_empty(self):
        r = ws.StaminaResult(runs=[], gap_threshold_s=300, total_strokes=0,
                             score=0.0, stamina_class="exhausted")
        assert r.median_run_minutes == 0.0

    def test_fragile_ratio_empty(self):
        r = ws.StaminaResult(runs=[], gap_threshold_s=300, total_strokes=0,
                             score=0.0, stamina_class="exhausted")
        assert r.fragile_ratio == 0.0
