#!/usr/bin/env python3
"""Tests for restart_amnesia_score module — 38 tests covering:

1. Data class construction and validation (8 tests)
2. Band classification (5 tests)
3. Sub-score computation: survival, warmup, repeat (9 tests)
4. Full score_restart integration (10 tests)
5. format_sample output (3 tests)
6. Edge cases: infinite warmup, zero survival, missing strokes (3 tests)
"""

import math
import sys
import os
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from iamai.restart_amnesia_score import (
    AmnesiaConfig,
    AmnesiaSample,
    RestartEvent,
    classify_band,
    format_sample,
    score_restart,
    _compute_survival_score,
    _compute_warmup_score,
    _compute_repeat_score,
    _find_warmup_secs,
)


# =========================================================================
# 1. Data class construction and validation
# =========================================================================

class TestRestartEvent:
    def test_minimal_construction(self):
        e = RestartEvent(pid=100, started_at=1000.0)
        assert e.pid == 100
        assert e.started_at == 1000.0
        assert e.stopped_at is None
        assert e.reason == "unknown"

    def test_full_construction(self):
        e = RestartEvent(pid=200, started_at=1000.0, stopped_at=1500.0, reason="oom")
        assert e.stopped_at == 1500.0
        assert e.reason == "oom"

    def test_frozen(self):
        e = RestartEvent(pid=1, started_at=0.0)
        with pytest.raises(AttributeError):
            e.pid = 2

    def test_survival_secs_stopped(self):
        e = RestartEvent(pid=1, started_at=1000.0, stopped_at=1060.0)
        assert e.survival_secs() == 60.0

    def test_survival_secs_still_running(self):
        e = RestartEvent(pid=1, started_at=1000.0)
        assert e.survival_secs(now=1100.0) == 100.0

    def test_survival_secs_zero_when_now_equals_start(self):
        e = RestartEvent(pid=1, started_at=1000.0)
        assert e.survival_secs(now=1000.0) == 0.0

    def test_survival_secs_negative_clamped(self):
        e = RestartEvent(pid=1, started_at=1000.0, stopped_at=900.0)
        assert e.survival_secs() == 0.0


class TestAmnesiaConfig:
    def test_defaults(self):
        c = AmnesiaConfig()
        assert c.settled_threshold == 1800.0
        assert c.warmup_grace == 60.0
        assert c.repeat_window == 600.0
        assert c.survival_weight == 0.50
        assert c.warmup_weight == 0.30
        assert c.repeat_weight == 0.20

    def test_custom(self):
        c = AmnesiaConfig(settled_threshold=3600, warmup_grace=120)
        assert c.settled_threshold == 3600
        assert c.warmup_grace == 120

    def test_frozen(self):
        c = AmnesiaConfig()
        with pytest.raises(AttributeError):
            c.settled_threshold = 999


# =========================================================================
# 2. Band classification
# =========================================================================

class TestClassifyBand:
    def test_settled(self):
        assert classify_band(100) == "settled"
        assert classify_band(80) == "settled"

    def test_recovered(self):
        assert classify_band(79.99) == "recovered"
        assert classify_band(60) == "recovered"

    def test_fragile(self):
        assert classify_band(59) == "fragile"
        assert classify_band(40) == "fragile"

    def test_amnesiac(self):
        assert classify_band(39) == "amnesiac"
        assert classify_band(20) == "amnesiac"

    def test_crashed(self):
        assert classify_band(19) == "crashed"
        assert classify_band(0) == "crashed"


# =========================================================================
# 3. Sub-score computation
# =========================================================================

class TestSurvivalScore:
    def test_fully_settled(self):
        cfg = AmnesiaConfig(settled_threshold=1800)
        assert _compute_survival_score(1800, cfg) == 100.0

    def test_half_settled(self):
        cfg = AmnesiaConfig(settled_threshold=1800)
        assert _compute_survival_score(900, cfg) == pytest.approx(50.0)

    def test_over_settled_capped(self):
        cfg = AmnesiaConfig(settled_threshold=1800)
        assert _compute_survival_score(3600, cfg) == 100.0

    def test_zero_survival(self):
        cfg = AmnesiaConfig()
        assert _compute_survival_score(0, cfg) == 0.0


class TestWarmupScore:
    def test_instant_warmup(self):
        cfg = AmnesiaConfig(warmup_grace=60)
        assert _compute_warmup_score(0, cfg) == 100.0

    def test_within_grace(self):
        cfg = AmnesiaConfig(warmup_grace=60)
        assert _compute_warmup_score(30, cfg) == 100.0

    def test_at_grace_boundary(self):
        cfg = AmnesiaConfig(warmup_grace=60)
        assert _compute_warmup_score(60, cfg) == 100.0

    def test_overshoot_half(self):
        cfg = AmnesiaConfig(warmup_grace=60)
        # 30s overshoot out of 60s grace → 50%
        assert _compute_warmup_score(90, cfg) == pytest.approx(50.0)

    def test_overshoot_full(self):
        cfg = AmnesiaConfig(warmup_grace=60)
        # 60s overshoot → score 0
        assert _compute_warmup_score(120, cfg) == pytest.approx(0.0)


class TestRepeatScore:
    def test_no_repeat(self):
        assert _compute_repeat_score(False) == 100.0

    def test_repeat(self):
        assert _compute_repeat_score(True) == 0.0


# =========================================================================
# 4. Full score_restart integration
# =========================================================================

class TestScoreRestart:
    def test_healthy_long_running(self):
        """Process alive for 1 hour, fast warmup, no repeat → settled."""
        ev = RestartEvent(pid=100, started_at=1000.0)
        strokes = [1010.0, 1025.0, 1040.0]
        s = score_restart(ev, strokes_after=strokes, now=4600.0)
        assert s.score >= 80
        assert s.band == "settled"
        assert s.repeated_failure is False

    def test_quick_death_same_reason(self):
        """Dies in 30s, same reason recurs → crashed."""
        ev = RestartEvent(pid=100, started_at=1000.0, stopped_at=1030.0, reason="oom")
        nxt = RestartEvent(pid=101, started_at=1040.0, reason="oom")
        s = score_restart(ev, next_event=nxt)
        assert s.score < 20
        assert s.band == "crashed"
        assert s.repeated_failure is True

    def test_quick_death_different_reason(self):
        """Dies in 30s but different reason → no repeat penalty."""
        ev = RestartEvent(pid=100, started_at=1000.0, stopped_at=1030.0, reason="oom")
        nxt = RestartEvent(pid=101, started_at=1040.0, reason="reclaimed")
        s = score_restart(ev, next_event=nxt)
        assert s.repeated_failure is False
        assert s.repeat_score == 100.0

    def test_slow_warmup_penalized(self):
        """Process survives but takes 180s for first stroke."""
        ev = RestartEvent(pid=100, started_at=1000.0)
        strokes = [1180.0]  # 180s after start
        s = score_restart(ev, strokes_after=strokes, now=2800.0)
        assert s.warmup_score < 100

    def test_no_strokes_inf_warmup(self):
        """Process alive but no strokes ever → warmup_score 0."""
        ev = RestartEvent(pid=100, started_at=1000.0)
        s = score_restart(ev, strokes_after=None, now=2800.0)
        assert s.warmup_secs == float("inf")
        assert s.warmup_score == 0.0

    def test_repeat_outside_window_not_flagged(self):
        """Same reason but outside repeat_window → not flagged."""
        cfg = AmnesiaConfig(repeat_window=600)
        ev = RestartEvent(pid=100, started_at=1000.0, stopped_at=1300.0, reason="oom")
        nxt = RestartEvent(pid=101, started_at=1700.0, reason="oom")
        # gap = 700s > 600s window
        s = score_restart(ev, next_event=nxt, config=cfg)
        assert s.repeated_failure is False

    def test_custom_weights(self):
        """Custom config weights are respected."""
        cfg = AmnesiaConfig(
            survival_weight=1.0, warmup_weight=0.0, repeat_weight=0.0
        )
        ev = RestartEvent(pid=100, started_at=1000.0)
        s = score_restart(ev, now=2800.0, config=cfg)
        # With only survival counted, 1800s/1800s = 100%
        assert s.score == 100.0

    def test_sample_fields(self):
        """All expected fields are populated."""
        ev = RestartEvent(pid=42, started_at=1000.0, stopped_at=1600.0, reason="reclaimed")
        s = score_restart(ev, strokes_after=[1015.0], now=2000.0)
        assert s.pid == 42
        assert s.reason == "reclaimed"
        assert isinstance(s.score, float)
        assert isinstance(s.band, str)
        assert 0 <= s.score <= 100

    def test_empty_strokes_list(self):
        """Empty list treated same as None for warmup."""
        ev = RestartEvent(pid=1, started_at=1000.0)
        s = score_restart(ev, strokes_after=[], now=2000.0)
        assert s.warmup_secs == float("inf")


# =========================================================================
# 5. format_sample
# =========================================================================

class TestFormatSample:
    def test_basic_format(self):
        s = AmnesiaSample(
            pid=100, score=85.0, survival_score=100.0,
            warmup_score=70.0, repeat_score=100.0,
            survival_secs=1900.0, warmup_secs=18.0,
            repeated_failure=False, band="settled", reason="reclaimed",
        )
        out = format_sample(s)
        assert "pid 100" in out
        assert "settled" in out
        assert "85.0" in out
        assert "no repeat" in out

    def test_repeat_shown(self):
        s = AmnesiaSample(
            pid=200, score=10.0, survival_score=5.0,
            warmup_score=0.0, repeat_score=0.0,
            survival_secs=30.0, warmup_secs=float("inf"),
            repeated_failure=True, band="crashed", reason="oom",
        )
        out = format_sample(s)
        assert "repeat!" in out
        assert "none" in out  # warmup shown as "none"

    def test_contains_band_and_score(self):
        s = AmnesiaSample(
            pid=1, score=65.5, survival_score=70.0,
            warmup_score=60.0, repeat_score=100.0,
            survival_secs=1200.0, warmup_secs=25.0,
            repeated_failure=False, band="recovered", reason="unknown",
        )
        out = format_sample(s)
        assert "recovered" in out
        assert "65.5" in out


# =========================================================================
# 6. Edge cases
# =========================================================================

class TestEdgeCases:
    def test_zero_survival_with_next_event(self):
        """Process that started and immediately died."""
        ev = RestartEvent(pid=1, started_at=1000.0, stopped_at=1000.0)
        nxt = RestartEvent(pid=2, started_at=1001.0, reason="unknown")
        s = score_restart(ev, next_event=nxt)
        assert s.survival_secs == 0.0
        assert s.survival_score == 0.0

    def test_strokes_before_restart_ignored(self):
        """Strokes timestamped before the restart are skipped."""
        ev = RestartEvent(pid=1, started_at=1000.0)
        strokes = [500.0, 800.0]  # all before restart
        s = score_restart(ev, strokes_after=strokes, now=2000.0)
        assert s.warmup_secs == float("inf")

    def test_weight_normalization_not_required(self):
        """Weights don't have to sum to 1.0 (user's choice)."""
        cfg = AmnesiaConfig(
            survival_weight=0.3, warmup_weight=0.3, repeat_weight=0.3
        )
        ev = RestartEvent(pid=1, started_at=1000.0)
        s = score_restart(ev, strokes_after=[1005.0], now=3000.0, config=cfg)
        # With 0.3 * 100 + 0.3 * 100 + 0.3 * 100 = 90, not 100
        assert s.score == pytest.approx(90.0, abs=1.0)
