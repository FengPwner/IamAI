"""tests for snippets/process_zombie_detector.py — visit 873.

covers:
  - VitalReport properties (is_healthy, needs_intervention, trend, repr)
  - scoring helpers (heartbeat, output_rate, commit, streak)
  - classification thresholds (thriving, alive, degraded, zombie, dead)
  - ProcessZombieDetector event recording
  - output rate computation
  - streak tracking
  - classify with various signal combinations
  - history and summary
  - reset
  - edge cases (no events, infinite ages, configurable weights)
"""

import pytest
import sys
import os
import math

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from snippets.process_zombie_detector import (
    ProcessZombieDetector,
    VitalReport,
    THRIVING,
    ALIVE,
    DEGRADED,
    ZOMBIE,
    DEAD,
    _score_heartbeat,
    _score_output_rate,
    _score_commit,
    _score_streak,
    _classify_score,
    _recommend_action,
)


# ---------------------------------------------------------------------------
# VitalReport
# ---------------------------------------------------------------------------


class TestVitalReport:
    def test_is_healthy_thriving(self):
        r = VitalReport(
            state="thriving", score=0.95, heartbeat_age=5.0,
            output_rate_ratio=1.0, commit_age=60.0, streak_duration=0.0,
        )
        assert r.is_healthy

    def test_is_healthy_alive(self):
        r = VitalReport(
            state="alive", score=0.70, heartbeat_age=20.0,
            output_rate_ratio=0.8, commit_age=120.0, streak_duration=10.0,
        )
        assert r.is_healthy

    def test_is_healthy_degraded(self):
        r = VitalReport(
            state="degraded", score=0.45, heartbeat_age=80.0,
            output_rate_ratio=0.4, commit_age=600.0, streak_duration=300.0,
        )
        assert not r.is_healthy

    def test_needs_intervention_zombie(self):
        r = VitalReport(
            state="zombie", score=0.1, heartbeat_age=110.0,
            output_rate_ratio=0.0, commit_age=1200.0, streak_duration=800.0,
        )
        assert r.needs_intervention

    def test_needs_intervention_dead(self):
        r = VitalReport(
            state="dead", score=0.0, heartbeat_age=float("inf"),
            output_rate_ratio=0.0, commit_age=float("inf"), streak_duration=0.0,
        )
        assert r.needs_intervention

    def test_needs_intervention_alive(self):
        r = VitalReport(
            state="alive", score=0.7, heartbeat_age=10.0,
            output_rate_ratio=0.9, commit_age=60.0, streak_duration=5.0,
        )
        assert not r.needs_intervention

    def test_trend_stable(self):
        r = VitalReport(
            state="alive", score=0.7, heartbeat_age=10.0,
            output_rate_ratio=0.9, commit_age=60.0, streak_duration=5.0,
            consecutive_degraded=0,
        )
        assert r.trend == "stable"

    def test_trend_declining(self):
        r = VitalReport(
            state="degraded", score=0.4, heartbeat_age=60.0,
            output_rate_ratio=0.5, commit_age=300.0, streak_duration=120.0,
            consecutive_degraded=1,
        )
        assert r.trend == "declining"

    def test_trend_worsening(self):
        r = VitalReport(
            state="zombie", score=0.1, heartbeat_age=100.0,
            output_rate_ratio=0.0, commit_age=900.0, streak_duration=600.0,
            consecutive_degraded=5,
        )
        assert r.trend == "worsening"

    def test_repr_contains_state(self):
        r = VitalReport(
            state="alive", score=0.72, heartbeat_age=10.0,
            output_rate_ratio=0.85, commit_age=60.0, streak_duration=5.0,
        )
        s = repr(r)
        assert "alive" in s
        assert "0.72" in s

    def test_repr_contains_action(self):
        r = VitalReport(
            state="zombie", score=0.1, heartbeat_age=100.0,
            output_rate_ratio=0.0, commit_age=900.0, streak_duration=600.0,
            action="restart",
        )
        s = repr(r)
        assert "restart" in s

    def test_default_action(self):
        r = VitalReport(
            state="alive", score=0.7, heartbeat_age=10.0,
            output_rate_ratio=0.9, commit_age=60.0, streak_duration=5.0,
        )
        assert r.action == "continue"


# ---------------------------------------------------------------------------
# scoring helpers
# ---------------------------------------------------------------------------


class TestScoreHeartbeat:
    def test_fresh(self):
        assert _score_heartbeat(10.0, 120.0) == 1.0

    def test_zero_age(self):
        assert _score_heartbeat(0.0, 120.0) == 1.0

    def test_negative_age(self):
        assert _score_heartbeat(-5.0, 120.0) == 1.0

    def test_at_half(self):
        assert _score_heartbeat(60.0, 120.0) == 1.0

    def test_at_three_quarters(self):
        score = _score_heartbeat(90.0, 120.0)
        assert 0.4 < score < 0.6

    def test_at_timeout(self):
        assert _score_heartbeat(120.0, 120.0) == 0.0

    def test_beyond_timeout(self):
        assert _score_heartbeat(200.0, 120.0) == 0.0


class TestScoreOutputRate:
    def test_full_rate(self):
        assert _score_output_rate(1.0) == 1.0

    def test_above_target(self):
        assert _score_output_rate(1.5) == 1.0

    def test_half_rate(self):
        assert _score_output_rate(0.5) == 0.5

    def test_zero_rate(self):
        assert _score_output_rate(0.0) == 0.0

    def test_negative_clamped(self):
        assert _score_output_rate(-0.5) == 0.0

    def test_quarter_rate(self):
        assert _score_output_rate(0.25) == 0.25


class TestScoreCommit:
    def test_fresh(self):
        assert _score_commit(0.0, 900.0) == 1.0

    def test_half_timeout(self):
        score = _score_commit(450.0, 900.0)
        assert score == pytest.approx(0.5)

    def test_at_timeout(self):
        assert _score_commit(900.0, 900.0) == 0.0

    def test_beyond_timeout(self):
        assert _score_commit(1200.0, 900.0) == 0.0

    def test_small_age(self):
        score = _score_commit(90.0, 900.0)
        assert score == pytest.approx(0.9)


class TestScoreStreak:
    def test_no_streak(self):
        assert _score_streak(0.0, 600.0) == 1.0

    def test_half_threshold(self):
        assert _score_streak(300.0, 600.0) == pytest.approx(0.5)

    def test_at_threshold(self):
        assert _score_streak(600.0, 600.0) == 0.0

    def test_beyond_threshold(self):
        assert _score_streak(900.0, 600.0) == 0.0

    def test_negative_streak(self):
        assert _score_streak(-10.0, 600.0) == 1.0


class TestClassifyScore:
    def test_thriving(self):
        assert _classify_score(0.90) == THRIVING

    def test_thriving_boundary(self):
        assert _classify_score(0.85) == THRIVING

    def test_alive(self):
        assert _classify_score(0.70) == ALIVE

    def test_alive_boundary(self):
        assert _classify_score(0.60) == ALIVE

    def test_degraded(self):
        assert _classify_score(0.45) == DEGRADED

    def test_degraded_boundary(self):
        assert _classify_score(0.35) == DEGRADED

    def test_zombie(self):
        assert _classify_score(0.20) == ZOMBIE

    def test_zombie_low(self):
        assert _classify_score(0.01) == ZOMBIE

    def test_dead(self):
        assert _classify_score(0.0) == DEAD


class TestRecommendAction:
    def test_thriving(self):
        assert _recommend_action(THRIVING, 0) == "continue"

    def test_alive(self):
        assert _recommend_action(ALIVE, 0) == "continue"

    def test_degraded_few(self):
        assert _recommend_action(DEGRADED, 1) == "monitor"

    def test_degraded_many(self):
        assert _recommend_action(DEGRADED, 3) == "restart"

    def test_degraded_two(self):
        assert _recommend_action(DEGRADED, 2) == "monitor"

    def test_zombie(self):
        assert _recommend_action(ZOMBIE, 0) == "restart"

    def test_dead(self):
        assert _recommend_action(DEAD, 0) == "escalate"


# ---------------------------------------------------------------------------
# ProcessZombieDetector — event recording
# ---------------------------------------------------------------------------


class TestEventRecording:
    def test_record_heartbeat_returns_ts(self):
        d = ProcessZombieDetector()
        assert d.record_heartbeat(100.0) == 100.0

    def test_record_output_returns_ts(self):
        d = ProcessZombieDetector()
        assert d.record_output(200.0) == 200.0

    def test_record_commit_returns_ts(self):
        d = ProcessZombieDetector()
        assert d.record_commit(300.0) == 300.0

    def test_heartbeats_accumulate(self):
        d = ProcessZombieDetector()
        d.record_heartbeat(100.0)
        d.record_heartbeat(115.0)
        d.record_heartbeat(130.0)
        assert len(d._heartbeats) == 3

    def test_outputs_accumulate(self):
        d = ProcessZombieDetector()
        d.record_output(100.0)
        d.record_output(115.0)
        assert len(d._outputs) == 2

    def test_heartbeats_pruned(self):
        d = ProcessZombieDetector()
        for i in range(250):
            d.record_heartbeat(float(i))
        assert len(d._heartbeats) == 200

    def test_outputs_pruned(self):
        d = ProcessZombieDetector()
        for i in range(600):
            d.record_output(float(i))
        assert len(d._outputs) == 500

    def test_commits_pruned(self):
        d = ProcessZombieDetector()
        for i in range(150):
            d.record_commit(float(i))
        assert len(d._commits) == 100

    def test_record_heartbeat_uses_clock(self):
        clock_val = [1000.0]
        d = ProcessZombieDetector(clock=lambda: clock_val[0])
        ts = d.record_heartbeat()
        assert ts == 1000.0

    def test_record_output_uses_clock(self):
        clock_val = [2000.0]
        d = ProcessZombieDetector(clock=lambda: clock_val[0])
        ts = d.record_output()
        assert ts == 2000.0


# ---------------------------------------------------------------------------
# output rate computation
# ---------------------------------------------------------------------------


class TestOutputRate:
    def test_no_outputs(self):
        d = ProcessZombieDetector(target_interval=15.0)
        assert d._compute_output_rate(100.0) == 0.0

    def test_perfect_rate(self):
        d = ProcessZombieDetector(target_interval=15.0)
        # 20 outputs in 300s window → 20 / (300/15) = 20/20 = 1.0
        for i in range(20):
            d.record_output(100.0 + i * 15.0)
        rate = d._compute_output_rate(400.0, window=300.0)
        assert rate == pytest.approx(1.0)

    def test_half_rate(self):
        d = ProcessZombieDetector(target_interval=15.0)
        # 10 outputs in 300s window → 10 / 20 = 0.5
        for i in range(10):
            d.record_output(100.0 + i * 30.0)
        rate = d._compute_output_rate(400.0, window=300.0)
        assert rate == pytest.approx(0.5)

    def test_outputs_outside_window_ignored(self):
        d = ProcessZombieDetector(target_interval=15.0)
        # old outputs outside window
        for i in range(50):
            d.record_output(10.0 + i * 5.0)
        # recent outputs
        for i in range(10):
            d.record_output(500.0 + i * 15.0)
        rate = d._compute_output_rate(650.0, window=300.0)
        assert rate == pytest.approx(0.5)

    def test_zero_interval(self):
        d = ProcessZombieDetector(target_interval=0.0)
        d.record_output(100.0)
        rate = d._compute_output_rate(200.0)
        assert rate == 0.0


# ---------------------------------------------------------------------------
# streak tracking
# ---------------------------------------------------------------------------


class TestStreak:
    def test_no_events(self):
        d = ProcessZombieDetector()
        assert d._current_streak(100.0) == 0.0

    def test_no_output_with_heartbeats(self):
        d = ProcessZombieDetector()
        d.record_heartbeat(50.0)
        d.record_heartbeat(65.0)
        # streak is from first heartbeat
        assert d._current_streak(100.0) == 50.0

    def test_recent_output(self):
        d = ProcessZombieDetector()
        d.record_output(90.0)
        assert d._current_streak(100.0) == 10.0

    def test_output_then_gap(self):
        d = ProcessZombieDetector()
        d.record_output(50.0)
        d.record_output(80.0)
        assert d._current_streak(100.0) == 20.0

    def test_streak_is_last_output(self):
        d = ProcessZombieDetector()
        d.record_output(10.0)
        d.record_output(95.0)
        # streak is from latest output
        assert d._current_streak(100.0) == 5.0


# ---------------------------------------------------------------------------
# classify — integration tests
# ---------------------------------------------------------------------------


class TestClassify:
    def _healthy_detector(self, now=500.0):
        """create a detector with perfect signals."""
        d = ProcessZombieDetector(target_interval=15.0)
        # steady heartbeats every 15s
        for i in range(30):
            d.record_heartbeat(now - 450.0 + i * 15.0)
        # steady outputs every 15s
        for i in range(20):
            d.record_output(now - 300.0 + i * 15.0)
        # recent commit
        d.record_commit(now - 30.0)
        return d

    def test_thriving_process(self):
        d = self._healthy_detector(now=500.0)
        r = d.classify(now=500.0)
        assert r.state == THRIVING
        assert r.score >= 0.85
        assert r.action == "continue"

    def test_zombie_process(self):
        """heartbeat present but no output — score must be low."""
        d = ProcessZombieDetector(
            target_interval=15.0,
            heartbeat_timeout=120.0,
            streak_threshold=600.0,
        )
        # fresh heartbeats
        d.record_heartbeat(480.0)
        d.record_heartbeat(495.0)
        # no outputs at all
        r = d.classify(now=500.0)
        assert r.state in (DEGRADED, ZOMBIE, DEAD)
        assert r.output_rate_ratio == 0.0
        assert r.needs_intervention or r.state == DEGRADED

    def test_dead_process(self):
        """no heartbeats, no output — score near zero."""
        d = ProcessZombieDetector(target_interval=15.0)
        r = d.classify(now=1000.0)
        assert r.state in (ZOMBIE, DEAD)
        assert r.score < 0.15
        assert r.needs_intervention

    def test_degraded_slow_output(self):
        d = ProcessZombieDetector(
            target_interval=15.0,
            heartbeat_timeout=120.0,
            commit_timeout=900.0,
            streak_threshold=600.0,
        )
        # fresh heartbeats
        for i in range(10):
            d.record_heartbeat(400.0 + i * 15.0)
        # sparse outputs (every 60s instead of 15s)
        for i in range(5):
            d.record_output(400.0 + i * 60.0)
        d.record_commit(300.0)
        r = d.classify(now=550.0)
        # with only 25% rate, score should be well below thriving
        assert r.score < 0.85
        assert r.output_rate_ratio < 0.5

    def test_classify_uses_clock(self):
        d = ProcessZombieDetector(clock=lambda: 500.0)
        d.record_heartbeat(490.0)
        d.record_output(495.0)
        r = d.classify()
        assert r.heartbeat_age == 10.0

    def test_commit_age_no_commits(self):
        d = ProcessZombieDetector()
        d.record_heartbeat(100.0)
        r = d.classify(now=200.0)
        assert r.commit_age == float("inf")

    def test_heartbeat_age_no_heartbeats(self):
        d = ProcessZombieDetector()
        d.record_output(100.0)
        r = d.classify(now=200.0)
        assert r.heartbeat_age == float("inf")

    def test_score_clamped_to_one(self):
        d = ProcessZombieDetector(
            weights={"heartbeat": 0.5, "output_rate": 0.5, "commit": 0.0, "streak": 0.0}
        )
        d.record_heartbeat(100.0)
        d.record_output(100.0)
        r = d.classify(now=105.0)
        assert r.score <= 1.0

    def test_consecutive_degraded_counted(self):
        d = ProcessZombieDetector(target_interval=15.0)
        # first classify as alive
        d.record_heartbeat(100.0)
        d.record_output(100.0)
        d.record_commit(100.0)
        d.classify(now=110.0)

        # then degrade: stop outputs, let heartbeat go stale
        r2 = d.classify(now=500.0)
        # after a big gap, should be degraded or worse
        assert r2.state in (DEGRADED, ZOMBIE, DEAD)

    def test_custom_weights(self):
        d = ProcessZombieDetector(
            target_interval=15.0,
            weights={"heartbeat": 0.0, "output_rate": 1.0, "commit": 0.0, "streak": 0.0},
        )
        # no heartbeats, but perfect output
        for i in range(20):
            d.record_output(100.0 + i * 15.0)
        r = d.classify(now=400.0)
        # with weight 1.0 on output rate only, score depends purely on output
        assert r.score > 0.0


# ---------------------------------------------------------------------------
# history and summary
# ---------------------------------------------------------------------------


class TestHistoryAndSummary:
    def test_history_grows(self):
        d = ProcessZombieDetector()
        for i in range(5):
            d.record_heartbeat(100.0 + i * 15.0)
            d.classify(now=100.0 + i * 15.0)
        assert len(d.history) == 5

    def test_history_pruned(self):
        d = ProcessZombieDetector(history_size=5)
        for i in range(10):
            d.record_heartbeat(100.0 + i * 15.0)
            d.classify(now=100.0 + i * 15.0)
        assert len(d.history) == 5

    def test_summary_empty(self):
        d = ProcessZombieDetector()
        s = d.summary()
        assert s["total_checks"] == 0
        assert s["latest_state"] is None

    def test_summary_populated(self):
        d = ProcessZombieDetector(target_interval=15.0)
        for i in range(5):
            d.record_heartbeat(100.0 + i * 15.0)
            d.record_output(100.0 + i * 15.0)
            d.record_commit(100.0 + i * 15.0)
            d.classify(now=100.0 + i * 15.0)
        s = d.summary()
        assert s["total_checks"] == 5
        assert s["latest_state"] is not None
        assert s["avg_score"] > 0.0

    def test_summary_state_distribution(self):
        d = ProcessZombieDetector(target_interval=15.0)
        # create a mix: first healthy, then dead
        for i in range(3):
            d.record_heartbeat(100.0 + i * 15.0)
            d.record_output(100.0 + i * 15.0)
            d.record_commit(100.0 + i * 15.0)
            d.classify(now=100.0 + i * 15.0)
        # then nothing for a long time
        d.classify(now=5000.0)
        s = d.summary()
        assert s["state_distribution"][THRIVING] >= 1 or s["state_distribution"][ALIVE] >= 1


# ---------------------------------------------------------------------------
# reset
# ---------------------------------------------------------------------------


class TestReset:
    def test_clears_everything(self):
        d = ProcessZombieDetector()
        d.record_heartbeat(100.0)
        d.record_output(100.0)
        d.record_commit(100.0)
        d.classify(now=110.0)
        d.reset()
        assert len(d._heartbeats) == 0
        assert len(d._outputs) == 0
        assert len(d._commits) == 0
        assert len(d._history) == 0
        assert d._last_output_ts is None

    def test_classify_after_reset(self):
        d = ProcessZombieDetector()
        d.record_heartbeat(100.0)
        d.classify(now=110.0)
        d.reset()
        r = d.classify(now=200.0)
        # no events after reset → very low score, needs intervention
        assert r.state in (ZOMBIE, DEAD)
        assert r.needs_intervention


# ---------------------------------------------------------------------------
# edge cases
# ---------------------------------------------------------------------------


class TestEdgeCases:
    def test_very_small_heartbeat_timeout(self):
        d = ProcessZombieDetector(
            target_interval=15.0,
            heartbeat_timeout=5.0,
        )
        d.record_heartbeat(100.0)
        r = d.classify(now=110.0)
        # heartbeat 10s old with 5s timeout → score 0 for heartbeat
        assert r.heartbeat_age == 10.0

    def test_identical_timestamps(self):
        d = ProcessZombieDetector(target_interval=15.0)
        for _ in range(10):
            d.record_heartbeat(100.0)
            d.record_output(100.0)
        d.record_commit(100.0)
        r = d.classify(now=100.0)
        # all at same time: heartbeat age 0, output rate high
        assert r.heartbeat_age == 0.0
        assert r.score > 0.0

    def test_large_time_gaps(self):
        d = ProcessZombieDetector(target_interval=15.0)
        d.record_heartbeat(0.0)
        r = d.classify(now=1_000_000.0)
        assert r.state == DEAD

    def test_single_output_then_long_wait(self):
        d = ProcessZombieDetector(target_interval=15.0)
        d.record_heartbeat(0.0)
        d.record_output(0.0)
        d.record_commit(0.0)
        r = d.classify(now=10000.0)
        assert r.needs_intervention

    def test_history_len_matches_classifications(self):
        d = ProcessZombieDetector()
        for i in range(7):
            d.record_heartbeat(100.0 + i * 15.0)
            d.classify(now=100.0 + i * 15.0)
        r = d.classify(now=210.0)
        assert r.history_len == 7  # 7 before this one
