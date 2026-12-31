"""Tests for iamai.stroke_rhythm — cadence pattern classifier.

Covers:
  - Steady rhythm detection
  - Bursty rhythm detection
  - Gappy rhythm detection (anomalous gaps)
  - Stalled rhythm detection (last gap too long)
  - Sparse data handling (< 5 timestamps)
  - Health score mapping
  - Edge cases: single timestamp, empty list, clock skew
"""

from datetime import datetime, timezone, timedelta

import pytest

from iamai.stroke_rhythm import (
    classify_rhythm,
    rhythm_health_score,
    RHYTHM_STEADY,
    RHYTHM_BURSTY,
    RHYTHM_GAPPY,
    RHYTHM_STALLED,
    RHYTHM_SPARSE,
)


BASE = datetime(2026, 12, 31, 10, 0, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Steady rhythm
# ---------------------------------------------------------------------------

class TestSteadyRhythm:
    def test_perfectly_even_strokes(self):
        times = [BASE + timedelta(seconds=15 * i) for i in range(20)]
        result = classify_rhythm(times, expected_interval_s=15)
        assert result["rhythm"] == RHYTHM_STEADY
        assert result["median_gap_s"] == 15.0
        assert result["cv"] == 0.0

    def test_nearly_even_with_small_jitter(self):
        # Jitter of ±1s around 15s interval — should still be steady
        offsets = [0, 14, 30, 44, 60, 74, 90, 106, 120, 134]
        times = [BASE + timedelta(seconds=s) for s in offsets]
        result = classify_rhythm(times, expected_interval_s=15)
        assert result["rhythm"] == RHYTHM_STEADY
        assert result["stroke_count"] == 10

    def test_steady_reports_correct_gap_stats(self):
        times = [BASE + timedelta(seconds=10 * i) for i in range(10)]
        result = classify_rhythm(times, expected_interval_s=10)
        assert result["mean_gap_s"] == 10.0
        assert result["min_gap_s"] == 10.0
        assert result["max_gap_s"] == 10.0
        assert result["last_gap_s"] == 10.0
        assert result["anomalous_gaps"] == []


# ---------------------------------------------------------------------------
# Stalled rhythm
# ---------------------------------------------------------------------------

class TestStalledRhythm:
    def test_last_gap_doubles_expected(self):
        # 19 regular gaps + 1 very long gap at the end
        times = [BASE + timedelta(seconds=15 * i) for i in range(20)]
        times.append(BASE + timedelta(seconds=15 * 19 + 60))  # last gap = 60s
        result = classify_rhythm(times, expected_interval_s=15)
        assert result["rhythm"] == RHYTHM_STALLED
        assert result["last_gap_s"] == 60.0

    def test_stall_overrides_burstiness(self):
        # Even if the overall pattern is bursty, a stalled last gap wins
        times = [BASE]
        for i in range(1, 10):
            times.append(times[-1] + timedelta(seconds=5 if i % 2 else 25))
        # Add a huge final gap
        times.append(times[-1] + timedelta(seconds=60))
        result = classify_rhythm(times, expected_interval_s=15)
        assert result["rhythm"] == RHYTHM_STALLED

    def test_custom_stall_multiplier(self):
        times = [BASE + timedelta(seconds=15 * i) for i in range(10)]
        times.append(BASE + timedelta(seconds=15 * 9 + 40))  # gap = 40s
        # With default multiplier 2.0: 40 > 30 → stalled
        assert classify_rhythm(times)["rhythm"] == RHYTHM_STALLED
        # With multiplier 3.0: 40 < 45 → not stalled
        result = classify_rhythm(times, stall_multiplier=3.0)
        assert result["rhythm"] != RHYTHM_STALLED


# ---------------------------------------------------------------------------
# Bursty rhythm
# ---------------------------------------------------------------------------

class TestBurstyRhythm:
    def test_bursts_with_long_pauses(self):
        # Alternating: 1s gap, 40s gap, ... ending on a short gap
        # so the last gap does not trigger stall detection.
        times = [BASE]
        for i in range(20):
            gap = 1 if i % 2 == 0 else 40
            times.append(times[-1] + timedelta(seconds=gap))
        # End with a short gap so last_gap_s = 1 (not stalled)
        times.append(times[-1] + timedelta(seconds=1))
        # expected_interval_s=21 (mean gap), stall_multiplier*21=42 > 40 → no stall
        result = classify_rhythm(times, expected_interval_s=21)
        assert result["rhythm"] == RHYTHM_BURSTY
        assert result["cv"] > 0.8

    def test_bursty_has_high_variance(self):
        # Mix of very short and moderately long gaps
        gaps = [1, 2, 1, 30, 2, 1, 3, 25, 2, 1, 2, 28, 1, 3, 2, 26, 1, 2, 30, 2]
        times = [BASE]
        for g in gaps:
            times.append(times[-1] + timedelta(seconds=g))
        result = classify_rhythm(times, expected_interval_s=15)
        assert result["rhythm"] == RHYTHM_BURSTY


# ---------------------------------------------------------------------------
# Gappy rhythm
# ---------------------------------------------------------------------------

class TestGappyRhythm:
    def test_one_anomalous_gap_in_steady_stream(self):
        # Need enough steady gaps so one 120s outlier keeps CV < 0.8.
        # 89 × 15s + 1 × 120s = 90 gaps → CV ≈ 0.69.
        times = [BASE]
        for i in range(44):
            times.append(times[-1] + timedelta(seconds=15))
        times.append(times[-1] + timedelta(seconds=120))  # anomalous gap
        for i in range(45):
            times.append(times[-1] + timedelta(seconds=15))
        result = classify_rhythm(times, expected_interval_s=15)
        # CV should be < 0.8 (mostly steady), one gap is anomalous
        assert result["rhythm"] == RHYTHM_GAPPY, f"got {result['rhythm']} (cv={result['cv']})"
        assert len(result["anomalous_gaps"]) >= 1


# ---------------------------------------------------------------------------
# Sparse data
# ---------------------------------------------------------------------------

class TestSparseData:
    def test_empty_list(self):
        result = classify_rhythm([])
        assert result["rhythm"] == RHYTHM_SPARSE
        assert result["stroke_count"] == 0

    def test_single_timestamp(self):
        result = classify_rhythm([BASE])
        assert result["rhythm"] == RHYTHM_SPARSE
        assert result["stroke_count"] == 1

    def test_four_timestamps(self):
        times = [BASE + timedelta(seconds=15 * i) for i in range(4)]
        result = classify_rhythm(times)
        assert result["rhythm"] == RHYTHM_SPARSE

    def test_five_timestamps_is_enough(self):
        times = [BASE + timedelta(seconds=15 * i) for i in range(5)]
        result = classify_rhythm(times, expected_interval_s=15)
        assert result["rhythm"] != RHYTHM_SPARSE


# ---------------------------------------------------------------------------
# Health score
# ---------------------------------------------------------------------------

class TestHealthScore:
    def test_steady_is_perfect(self):
        times = [BASE + timedelta(seconds=15 * i) for i in range(20)]
        result = classify_rhythm(times, expected_interval_s=15)
        assert rhythm_health_score(result) == 1.0

    def test_stalled_is_low(self):
        times = [BASE + timedelta(seconds=15 * i) for i in range(20)]
        times.append(BASE + timedelta(seconds=15 * 19 + 60))
        result = classify_rhythm(times, expected_interval_s=15)
        assert rhythm_health_score(result) == 0.1

    def test_sparse_is_zero(self):
        result = classify_rhythm([BASE])
        assert rhythm_health_score(result) == 0.0

    def test_all_score_values(self):
        assert rhythm_health_score({"rhythm": RHYTHM_STEADY}) == 1.0
        assert rhythm_health_score({"rhythm": RHYTHM_GAPPY}) == 0.7
        assert rhythm_health_score({"rhythm": RHYTHM_BURSTY}) == 0.4
        assert rhythm_health_score({"rhythm": RHYTHM_STALLED}) == 0.1
        assert rhythm_health_score({"rhythm": RHYTHM_SPARSE}) == 0.0
        assert rhythm_health_score({}) == 0.0


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------

class TestEdgeCases:
    def test_clock_skew_backward_timestamps(self):
        # Timestamps going slightly backward (clock skew)
        times = [BASE + timedelta(seconds=15 * i + (1 if i % 2 else -1))
                 for i in range(10)]
        result = classify_rhythm(times, expected_interval_s=15)
        # Should not crash, gaps are abs()
        assert result["rhythm"] in (RHYTHM_STEADY, RHYTHM_GAPPY, RHYTHM_BURSTY)
        assert all(g >= 0 for g in result["gaps"])

    def test_all_same_timestamp(self):
        times = [BASE] * 10
        result = classify_rhythm(times, expected_interval_s=15)
        # All gaps = 0, mean = 0, cv = 0 → steady (but zero gaps)
        assert result["median_gap_s"] == 0.0
        assert result["rhythm"] in (RHYTHM_STEADY, RHYTHM_STALLED)

    def test_result_echoes_expected_interval(self):
        times = [BASE + timedelta(seconds=15 * i) for i in range(10)]
        result = classify_rhythm(times, expected_interval_s=42.0)
        assert result["expected_interval_s"] == 42.0
