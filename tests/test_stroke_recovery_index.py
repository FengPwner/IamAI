"""Tests for iamai.stroke_recovery_index — post-disruption recovery measurement."""

from __future__ import annotations

import pytest

from iamai.stroke_recovery_index import (
    DEFAULT_EXPECTED_CADENCE,
    DEFAULT_OBSERVATION_WINDOW,
    DEFAULT_WINDOW_SIZE,
    FIRST_STROKE_CAP,
    OVERCOMPENSATION_THRESHOLD,
    WEIGHT_CADENCE,
    WEIGHT_QUALITY,
    WEIGHT_STABILITY,
    WEIGHT_TIME,
    _norm_cadence,
    _norm_first_stroke,
    _norm_quality,
    _parse_iso,
    detect_disruptions,
    grade,
    recovery_profile,
    recovery_report,
    recovery_score,
    recovery_trend,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_event(
    disruption_type: str = "restart",
    disruption_end: str = "2026-12-17T10:00:00+00:00",
    first_stroke_at: str = "2026-12-17T10:00:30+00:00",
    pre_strokes_per_min: float = 4.0,
    post_strokes_per_min: float = 4.0,
    second_stall: bool = False,
    vocabulary_retention: float = 1.0,
) -> dict:
    return {
        "disruption_type": disruption_type,
        "disruption_end": disruption_end,
        "first_stroke_at": first_stroke_at,
        "pre_strokes_per_min": pre_strokes_per_min,
        "post_strokes_per_min": post_strokes_per_min,
        "second_stall": second_stall,
        "vocabulary_retention": vocabulary_retention,
    }


# ---------------------------------------------------------------------------
# _parse_iso
# ---------------------------------------------------------------------------


class TestParseIso:
    def test_standard_iso(self):
        dt = _parse_iso("2026-12-17T10:00:00+00:00")
        assert dt.year == 2026
        assert dt.month == 12
        assert dt.day == 17

    def test_z_suffix(self):
        dt = _parse_iso("2026-12-17T10:00:00Z")
        assert dt.tzinfo is not None

    def test_timezone_offset(self):
        dt = _parse_iso("2026-12-17T18:00:00+08:00")
        assert dt.hour == 18


# ---------------------------------------------------------------------------
# Normalisation helpers
# ---------------------------------------------------------------------------


class TestNormFirstStroke:
    def test_zero_gap_is_perfect(self):
        assert _norm_first_stroke(0) == 1.0

    def test_negative_gap_is_perfect(self):
        assert _norm_first_stroke(-5) == 1.0

    def test_full_cap_is_zero(self):
        assert _norm_first_stroke(FIRST_STROKE_CAP) == 0.0

    def test_above_cap_is_zero(self):
        assert _norm_first_stroke(FIRST_STROKE_CAP + 100) == 0.0

    def test_half_cap(self):
        expected = 1.0 - (FIRST_STROKE_CAP / 2) / FIRST_STROKE_CAP
        assert abs(_norm_first_stroke(FIRST_STROKE_CAP / 2) - expected) < 0.001

    def test_small_gap_high_score(self):
        score = _norm_first_stroke(10)
        assert score > 0.9


class TestNormCadence:
    def test_zero_rate(self):
        assert _norm_cadence(0.0) == 0.0

    def test_negative_rate(self):
        assert _norm_cadence(-0.5) == 0.0

    def test_perfect_restoration(self):
        assert _norm_cadence(1.0) == 1.0

    def test_half_rate(self):
        assert _norm_cadence(0.5) == 0.5

    def test_overcompensation_penalised(self):
        score = _norm_cadence(OVERCOMPENSATION_THRESHOLD + 0.2)
        assert score < 1.0

    def test_just_below_threshold_not_penalised(self):
        score = _norm_cadence(OVERCOMPENSATION_THRESHOLD - 0.01)
        assert score > 0.9

    def test_extreme_overcompensation_bounded(self):
        score = _norm_cadence(100.0)
        assert score >= 0.0


class TestNormQuality:
    def test_perfect_retention(self):
        assert _norm_quality(1.0) == 1.0

    def test_zero_retention(self):
        assert _norm_quality(0.0) == 0.0

    def test_negative_clamped(self):
        assert _norm_quality(-0.5) == 0.0

    def test_above_one_clamped(self):
        assert _norm_quality(1.5) == 1.0

    def test_partial_retention(self):
        assert _norm_quality(0.75) == 0.75


# ---------------------------------------------------------------------------
# recovery_score
# ---------------------------------------------------------------------------


class TestRecoveryScore:
    def test_perfect_recovery(self):
        event = _make_event(
            first_stroke_at="2026-12-17T10:00:00+00:00",
            post_strokes_per_min=4.0,
            second_stall=False,
            vocabulary_retention=1.0,
        )
        score = recovery_score(event)
        assert score >= 0.95

    def test_failed_recovery_second_stall(self):
        event = _make_event(
            first_stroke_at="2026-12-17T10:05:00+00:00",
            post_strokes_per_min=0.5,
            second_stall=True,
            vocabulary_retention=0.3,
        )
        score = recovery_score(event)
        assert score < 0.40

    def test_slow_but_steady(self):
        event = _make_event(
            first_stroke_at="2026-12-17T10:02:00+00:00",
            post_strokes_per_min=3.5,
            second_stall=False,
            vocabulary_retention=0.85,
        )
        score = recovery_score(event)
        assert 0.40 <= score <= 0.85

    def test_score_bounded_zero_one(self):
        for gap_sec in [0, 30, 120, 300, 600]:
            for rate in [0.1, 1.0, 2.0, 5.0]:
                event = _make_event(
                    first_stroke_at=f"2026-12-17T10:{gap_sec // 60:02d}:{gap_sec % 60:02d}+00:00",
                    post_strokes_per_min=rate,
                    second_stall=gap_sec > 200,
                    vocabulary_retention=0.5,
                )
                score = recovery_score(event)
                assert 0.0 <= score <= 1.0, f"score {score} out of range for gap={gap_sec}, rate={rate}"

    def test_pre_rate_zero_does_not_crash(self):
        event = _make_event(pre_strokes_per_min=0.0)
        score = recovery_score(event)
        assert 0.0 <= score <= 1.0

    def test_missing_vocabulary_retention_defaults_to_one(self):
        event = _make_event()
        del event["vocabulary_retention"]
        score = recovery_score(event)
        assert 0.0 <= score <= 1.0


# ---------------------------------------------------------------------------
# grade
# ---------------------------------------------------------------------------


class TestGrade:
    def test_rapid(self):
        assert grade(0.85) == "rapid"
        assert grade(1.0) == "rapid"

    def test_gradual(self):
        assert grade(0.65) == "gradual"
        assert grade(0.84) == "gradual"

    def test_sluggish(self):
        assert grade(0.40) == "sluggish"
        assert grade(0.64) == "sluggish"

    def test_stalled(self):
        assert grade(0.39) == "stalled"
        assert grade(0.0) == "stalled"


# ---------------------------------------------------------------------------
# recovery_profile
# ---------------------------------------------------------------------------


class TestRecoveryProfile:
    def test_profile_keys(self):
        event = _make_event()
        profile = recovery_profile(event)
        expected_keys = {
            "score", "grade", "time_to_first_stroke",
            "cadence_ratio", "second_stall",
            "vocabulary_retention", "disruption_type",
        }
        assert set(profile.keys()) == expected_keys

    def test_profile_time_to_first_stroke(self):
        event = _make_event(
            disruption_end="2026-12-17T10:00:00+00:00",
            first_stroke_at="2026-12-17T10:00:45+00:00",
        )
        profile = recovery_profile(event)
        assert profile["time_to_first_stroke"] == 45.0

    def test_profile_cadence_ratio(self):
        event = _make_event(
            pre_strokes_per_min=4.0,
            post_strokes_per_min=3.2,
        )
        profile = recovery_profile(event)
        assert abs(profile["cadence_ratio"] - 0.8) < 0.001

    def test_profile_disruption_type(self):
        event = _make_event(disruption_type="lock_conflict")
        profile = recovery_profile(event)
        assert profile["disruption_type"] == "lock_conflict"


# ---------------------------------------------------------------------------
# recovery_trend
# ---------------------------------------------------------------------------


class TestRecoveryTrend:
    def test_empty_scores(self):
        assert recovery_trend([]) == "stable"

    def test_single_score(self):
        assert recovery_trend([0.8]) == "stable"

    def test_accelerating(self):
        scores = [0.3, 0.4, 0.5, 0.7, 0.9]
        assert recovery_trend(scores) == "accelerating"

    def test_degrading(self):
        scores = [0.9, 0.85, 0.7, 0.5, 0.3]
        assert recovery_trend(scores) == "degrading"

    def test_stable(self):
        scores = [0.75, 0.76, 0.74, 0.75, 0.75]
        assert recovery_trend(scores) == "stable"

    def test_window_limits_lookback(self):
        scores = [0.1, 0.2, 0.3, 0.9, 0.95, 0.95, 0.95]
        # With default window=5, only last 5 matter: [0.3, 0.9, 0.95, 0.95, 0.95]
        trend = recovery_trend(scores, window=5)
        assert trend in ("accelerating", "stable", "degrading")


# ---------------------------------------------------------------------------
# recovery_report
# ---------------------------------------------------------------------------


class TestRecoveryReport:
    def test_empty_events(self):
        report = recovery_report([])
        assert report["count"] == 0
        assert report["mean_score"] == 0.0
        assert report["trend"] == "stable"
        assert report["profiles"] == []

    def test_single_event(self):
        events = [_make_event()]
        report = recovery_report(events)
        assert report["count"] == 1
        assert len(report["profiles"]) == 1
        assert "grades" in report

    def test_multiple_events_aggregate(self):
        events = [
            _make_event(
                first_stroke_at="2026-12-17T10:00:05+00:00",
                second_stall=False,
            ),
            _make_event(
                disruption_end="2026-12-17T11:00:00+00:00",
                first_stroke_at="2026-12-17T11:05:00+00:00",
                post_strokes_per_min=0.5,
                second_stall=True,
                vocabulary_retention=0.3,
            ),
        ]
        report = recovery_report(events)
        assert report["count"] == 2
        assert report["mean_score"] > 0.0
        assert report["median_score"] > 0.0

    def test_grades_populated(self):
        events = [
            _make_event(),  # Should be rapid or gradual
        ]
        report = recovery_report(events)
        assert len(report["grades"]) >= 1

    def test_report_has_trend(self):
        events = [_make_event() for _ in range(3)]
        report = recovery_report(events)
        assert report["trend"] in ("accelerating", "stable", "degrading")


# ---------------------------------------------------------------------------
# detect_disruptions
# ---------------------------------------------------------------------------


class TestDetectDisruptions:
    def test_no_timestamps(self):
        assert detect_disruptions([]) == []

    def test_single_timestamp(self):
        assert detect_disruptions(["2026-12-17T10:00:00+00:00"]) == []

    def test_regular_cadence_no_disruption(self):
        timestamps = [
            "2026-12-17T10:00:00+00:00",
            "2026-12-17T10:00:15+00:00",
            "2026-12-17T10:00:30+00:00",
            "2026-12-17T10:00:45+00:00",
        ]
        assert detect_disruptions(timestamps) == []

    def test_one_gap_detected(self):
        timestamps = [
            "2026-12-17T10:00:00+00:00",
            "2026-12-17T10:00:15+00:00",
            "2026-12-17T10:05:00+00:00",  # 285s gap
            "2026-12-17T10:05:15+00:00",
        ]
        disruptions = detect_disruptions(timestamps)
        assert len(disruptions) == 1
        assert disruptions[0]["disruption_start"] == "2026-12-17T10:00:15+00:00"
        assert disruptions[0]["disruption_end"] == "2026-12-17T10:05:00+00:00"
        assert float(disruptions[0]["gap_seconds"]) == 285.0

    def test_multiple_gaps(self):
        timestamps = [
            "2026-12-17T10:00:00+00:00",
            "2026-12-17T10:10:00+00:00",  # 600s gap
            "2026-12-17T10:10:15+00:00",
            "2026-12-17T10:20:00+00:00",  # 585s gap
            "2026-12-17T10:20:15+00:00",
        ]
        disruptions = detect_disruptions(timestamps)
        assert len(disruptions) == 2

    def test_custom_stall_multiplier(self):
        timestamps = [
            "2026-12-17T10:00:00+00:00",
            "2026-12-17T10:00:20+00:00",  # 20s gap
            "2026-12-17T10:00:35+00:00",
        ]
        # With multiplier 2.0 and cadence 15s: threshold = 30s → no disruption
        assert detect_disruptions(timestamps, stall_multiplier=2.0) == []
        # With multiplier 1.0 and cadence 15s: threshold = 15s → one disruption
        disruptions = detect_disruptions(timestamps, stall_multiplier=1.0)
        assert len(disruptions) == 1

    def test_custom_expected_interval(self):
        timestamps = [
            "2026-12-17T10:00:00+00:00",
            "2026-12-17T10:02:00+00:00",  # 120s gap
        ]
        # With expected interval of 60s, multiplier 3.0: threshold = 180s → no disruption
        assert detect_disruptions(timestamps, expected_interval=60.0, stall_multiplier=3.0) == []
        # With expected interval of 30s, multiplier 3.0: threshold = 90s → disruption
        disruptions = detect_disruptions(timestamps, expected_interval=30.0, stall_multiplier=3.0)
        assert len(disruptions) == 1


# ---------------------------------------------------------------------------
# Integration: end-to-end scenario
# ---------------------------------------------------------------------------


class TestEndToEnd:
    def test_full_workflow(self):
        """Simulate a disruption → recovery → report cycle."""
        # Step 1: detect disruptions from stroke timestamps
        timestamps = [
            "2026-12-17T10:00:00+00:00",
            "2026-12-17T10:00:15+00:00",
            "2026-12-17T10:00:30+00:00",
            "2026-12-17T10:08:00+00:00",  # gap of 450s
            "2026-12-17T10:08:20+00:00",
            "2026-12-17T10:08:35+00:00",
        ]
        disruptions = detect_disruptions(timestamps)
        assert len(disruptions) == 1

        # Step 2: build recovery events from detected disruptions
        events = [
            {
                "disruption_type": "reclaim",
                "disruption_end": disruptions[0]["disruption_end"],
                "first_stroke_at": timestamps[4],  # first stroke after gap
                "pre_strokes_per_min": 4.0,
                "post_strokes_per_min": 3.8,
                "second_stall": False,
                "vocabulary_retention": 0.91,
            }
        ]

        # Step 3: generate report
        report = recovery_report(events)
        assert report["count"] == 1
        assert report["profiles"][0]["grade"] in ("rapid", "gradual", "sluggish", "stalled")
        assert report["trend"] == "stable"  # single event → stable

    def test_trend_across_multiple_restarts(self):
        """Verify trend detection over a series of recovery events."""
        events = [
            _make_event(
                disruption_end=f"2026-12-17T{10 + i}:00:00+00:00",
                first_stroke_at=f"2026-12-17T{10 + i}:{max(0, 5 - i):02d}:00+00:00",
                post_strokes_per_min=2.0 + i * 0.5,
                second_stall=(i == 0),
                vocabulary_retention=0.5 + i * 0.1,
            )
            for i in range(5)
        ]
        report = recovery_report(events)
        assert report["count"] == 5
        # Recovery should be improving over time
        assert report["trend"] in ("accelerating", "stable")

    def test_weights_sum_to_one(self):
        total = WEIGHT_TIME + WEIGHT_CADENCE + WEIGHT_STABILITY + WEIGHT_QUALITY
        assert abs(total - 1.0) < 0.001

    def test_all_constants_positive(self):
        assert DEFAULT_EXPECTED_CADENCE > 0
        assert DEFAULT_OBSERVATION_WINDOW > 0
        assert DEFAULT_WINDOW_SIZE > 0
        assert FIRST_STROKE_CAP > 0
        assert OVERCOMPENSATION_THRESHOLD > 1.0
