"""Tests for iamai.rejection_rate_tracker.

Visit 912 (2026-12-20) — 22 tests covering:
- edge / empty input
- rejection ratio calculation
- streak tracking
- health classification
- alert dwell logic
- retention window pruning
- lifetime counters
- constructor validation
- batch recording
- reset behaviour
"""

from __future__ import annotations

import pytest

from iamai.rejection_rate_tracker import (
    DEFAULT_ALERT_DWELL_SECONDS,
    DEFAULT_CRITICAL_THRESHOLD,
    DEFAULT_RETENTION_SECONDS,
    DEFAULT_STREAK_LIMIT,
    DEFAULT_WARNING_THRESHOLD,
    RejectionRateTracker,
    RejectionReport,
)


# ── helpers ──────────────────────────────────────────────────────────────

BASE = 1_700_000_000.0  # fixed epoch for deterministic timestamps


def _record_pattern(tracker: RejectionRateTracker, pattern: str, interval: float = 15.0) -> None:
    """Record a string of 'p' (pass) and 'r' (reject) verdicts."""
    for i, ch in enumerate(pattern):
        verdict = "pass" if ch == "p" else "reject"
        tracker.record(verdict, timestamp=BASE + i * interval)


# ── empty / edge input ───────────────────────────────────────────────────

class TestEdgeInput:
    def test_empty_snapshot(self):
        t = RejectionRateTracker()
        s = t.snapshot(now=BASE)
        assert s.ratio == 0.0
        assert s.streak == 0
        assert s.health == "healthy"
        assert s.alert is False
        assert s.total_verdicts == 0
        assert s.total_rejections == 0

    def test_single_pass(self):
        t = RejectionRateTracker()
        t.record("pass", timestamp=BASE)
        s = t.snapshot(now=BASE)
        assert s.ratio == 0.0
        assert s.health == "healthy"

    def test_single_reject(self):
        t = RejectionRateTracker()
        t.record("reject", timestamp=BASE)
        s = t.snapshot(now=BASE)
        assert s.ratio == 1.0
        assert s.health == "critical"


# ── rejection ratio ──────────────────────────────────────────────────────

class TestRejectionRatio:
    def test_half_and_half(self):
        t = RejectionRateTracker()
        _record_pattern(t, "prprprpr")
        s = t.snapshot(now=BASE + 7 * 15)
        assert s.ratio == pytest.approx(0.5)

    def test_mostly_pass(self):
        t = RejectionRateTracker()
        _record_pattern(t, "ppppppppr")  # 1 reject in 9
        s = t.snapshot(now=BASE + 8 * 15)
        assert s.ratio == pytest.approx(1 / 9)

    def test_all_reject(self):
        t = RejectionRateTracker()
        _record_pattern(t, "rrrrrr")
        s = t.snapshot(now=BASE + 5 * 15)
        assert s.ratio == 1.0

    def test_ratio_updates_with_new_verdict(self):
        t = RejectionRateTracker()
        _record_pattern(t, "rrr")
        s1 = t.snapshot(now=BASE + 2 * 15)
        assert s1.ratio == 1.0
        t.record("pass", timestamp=BASE + 3 * 15)
        s2 = t.snapshot(now=BASE + 3 * 15)
        assert s2.ratio == pytest.approx(0.75)


# ── streak tracking ──────────────────────────────────────────────────────

class TestStreak:
    def test_current_streak(self):
        t = RejectionRateTracker()
        _record_pattern(t, "pprrr")
        s = t.snapshot(now=BASE + 4 * 15)
        assert s.streak == 3

    def test_streak_resets_on_pass(self):
        t = RejectionRateTracker()
        _record_pattern(t, "rrrppp")
        s = t.snapshot(now=BASE + 5 * 15)
        assert s.streak == 0

    def test_longest_streak(self):
        t = RejectionRateTracker()
        _record_pattern(t, "rrrrprr")  # 4 then 2
        s = t.snapshot(now=BASE + 6 * 15)
        assert s.longest_streak == 4

    def test_streak_breached(self):
        t = RejectionRateTracker(streak_limit=3)
        _record_pattern(t, "rrr")
        assert t.streak_breached is True

    def test_streak_not_breached(self):
        t = RejectionRateTracker(streak_limit=5)
        _record_pattern(t, "rrr")
        assert t.streak_breached is False


# ── health classification ────────────────────────────────────────────────

class TestHealth:
    def test_healthy(self):
        t = RejectionRateTracker()
        _record_pattern(t, "ppppppppp" + "r")  # 1/10
        s = t.snapshot(now=BASE + 9 * 15)
        assert s.health == "healthy"

    def test_warning(self):
        t = RejectionRateTracker(warning_threshold=0.20, critical_threshold=0.30)
        # 5 rejects in 20 = 25%
        _record_pattern(t, "ppppppppppppppp" + "rrrrr")
        s = t.snapshot(now=BASE + 19 * 15)
        assert s.health == "warning"

    def test_critical(self):
        t = RejectionRateTracker(warning_threshold=0.20, critical_threshold=0.30)
        _record_pattern(t, "rrrrrrrrrr")  # 100%
        s = t.snapshot(now=BASE + 9 * 15)
        assert s.health == "critical"

    def test_boundary_healthy_at_warning(self):
        # exactly at warning threshold → warning (>= check)
        t = RejectionRateTracker(warning_threshold=0.20, critical_threshold=0.30)
        # 2 in 10 = 20%
        _record_pattern(t, "pppppppp" + "rr")
        s = t.snapshot(now=BASE + 9 * 15)
        assert s.health == "warning"


# ── alert dwell logic ────────────────────────────────────────────────────

class TestAlert:
    def test_no_alert_below_warning(self):
        t = RejectionRateTracker(alert_dwell_seconds=60)
        t.record("pass", timestamp=BASE)
        s = t.snapshot(now=BASE)
        assert s.alert is False

    def test_no_alert_before_dwell(self):
        t = RejectionRateTracker(
            warning_threshold=0.10,
            critical_threshold=0.50,
            alert_dwell_seconds=3600,
        )
        # all rejects → ratio 1.0, above warning
        _record_pattern(t, "rrrr", interval=10)
        s = t.snapshot(now=BASE + 30)  # only 30s elapsed, dwell is 3600
        assert s.alert is False

    def test_alert_after_dwell(self):
        t = RejectionRateTracker(
            warning_threshold=0.10,
            critical_threshold=0.50,
            alert_dwell_seconds=100,
        )
        # first reject at BASE
        t.record("reject", timestamp=BASE)
        # snapshot 200s later — ratio still 1.0, dwell exceeded
        s = t.snapshot(now=BASE + 200)
        assert s.alert is True

    def test_alert_resets_when_ratio_drops(self):
        t = RejectionRateTracker(
            warning_threshold=0.10,
            critical_threshold=0.50,
            alert_dwell_seconds=100,
        )
        # reject, then long pause, then enough passes to drop below warning
        t.record("reject", timestamp=BASE)
        for i in range(1, 20):
            t.record("pass", timestamp=BASE + i * 10)
        # ratio now ~5.3% (1/19), well below warning
        s = t.snapshot(now=BASE + 19 * 10)
        assert s.alert is False
        assert s.first_above_warning is None


# ── retention / pruning ──────────────────────────────────────────────────

class TestRetention:
    def test_old_verdicts_pruned(self):
        t = RejectionRateTracker(retention_seconds=100)
        # record a reject at BASE
        t.record("reject", timestamp=BASE)
        # record 9 passes much later (BASE + 200..290)
        for i in range(9):
            t.record("pass", timestamp=BASE + 200 + i * 10)
        # the original reject at BASE is 200s+ old, beyond 100s retention
        s = t.snapshot(now=BASE + 280)
        assert s.total_verdicts == 9
        assert s.ratio == 0.0

    def test_recent_verdicts_kept(self):
        t = RejectionRateTracker(retention_seconds=1000)
        t.record("reject", timestamp=BASE)
        t.record("pass", timestamp=BASE + 50)
        s = t.snapshot(now=BASE + 50)
        assert s.total_verdicts == 2

    def test_window_seconds(self):
        t = RejectionRateTracker(retention_seconds=10000)
        _record_pattern(t, "ppppp", interval=30)
        s = t.snapshot(now=BASE + 4 * 30)
        assert s.window_seconds == pytest.approx(4 * 30)


# ── lifetime counters ────────────────────────────────────────────────────

class TestLifetime:
    def test_lifetime_total_not_pruned(self):
        t = RejectionRateTracker(retention_seconds=1)
        for i in range(50):
            t.record("pass", timestamp=BASE + i)
        assert t.lifetime_total == 50
        # snapshot after retention expires most
        s = t.snapshot(now=BASE + 100)
        assert s.total_verdicts < 50  # pruned
        assert t.lifetime_total == 50  # not pruned

    def test_lifetime_rejections(self):
        t = RejectionRateTracker(retention_seconds=1)
        for i in range(10):
            t.record("reject", timestamp=BASE + i)
        for i in range(10):
            t.record("pass", timestamp=BASE + 100 + i)
        assert t.lifetime_rejections == 10


# ── batch recording ──────────────────────────────────────────────────────

class TestBatchRecording:
    def test_record_batch(self):
        t = RejectionRateTracker()
        t.record_batch(
            ["pass", "reject", "pass", "reject", "reject"],
            base_timestamp=BASE,
            interval=10,
        )
        s = t.snapshot(now=BASE + 40)
        assert s.total_verdicts == 5
        assert s.total_rejections == 3
        assert s.ratio == pytest.approx(0.6)
        assert s.streak == 2  # last two are rejects


# ── reset ────────────────────────────────────────────────────────────────

class TestReset:
    def test_reset_clears_everything(self):
        t = RejectionRateTracker()
        _record_pattern(t, "rrrrr")
        assert t.lifetime_total == 5
        t.reset()
        s = t.snapshot(now=BASE + 60)
        assert s.total_verdicts == 0
        assert s.streak == 0
        assert s.ratio == 0.0
        # lifetime counters also reset? no — reset clears window only.
        # Actually, our implementation does clear _current_streak and
        # _longest_streak but NOT _total_ever and _rejections_ever.
        # Let's verify:
        assert t.lifetime_total == 5  # preserved
        assert t.lifetime_rejections == 5  # preserved

    def test_reset_allows_fresh_start(self):
        t = RejectionRateTracker()
        _record_pattern(t, "rrrrr")
        t.reset()
        _record_pattern(t, "ppppp", )
        s = t.snapshot(now=BASE + 200)
        assert s.total_verdicts == 5
        assert s.ratio == 0.0
        assert s.health == "healthy"


# ── constructor validation ───────────────────────────────────────────────

class TestConstructor:
    def test_warning_must_be_less_than_critical(self):
        with pytest.raises(ValueError, match="warning_threshold"):
            RejectionRateTracker(warning_threshold=0.5, critical_threshold=0.3)

    def test_warning_equal_critical_rejected(self):
        with pytest.raises(ValueError, match="warning_threshold"):
            RejectionRateTracker(warning_threshold=0.3, critical_threshold=0.3)

    def test_negative_retention_rejected(self):
        with pytest.raises(ValueError, match="retention_seconds"):
            RejectionRateTracker(retention_seconds=-1)

    def test_negative_dwell_rejected(self):
        with pytest.raises(ValueError, match="alert_dwell_seconds"):
            RejectionRateTracker(alert_dwell_seconds=-10)

    def test_invalid_verdict_rejected(self):
        t = RejectionRateTracker()
        with pytest.raises(ValueError, match="verdict"):
            t.record("maybe", timestamp=BASE)

    def test_out_of_range_threshold(self):
        with pytest.raises(ValueError, match="warning_threshold"):
            RejectionRateTracker(warning_threshold=1.5, critical_threshold=2.0)
