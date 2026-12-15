"""tests for tools/restart_signal_decay.py"""

import sys
from pathlib import Path
from datetime import datetime, timezone, timedelta

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from restart_signal_decay import (
    RestartEvent,
    _temporal_density_score,
    _recovery_quality_score,
    _root_cause_score,
    _interpret,
    _compute_trend,
    score_events,
)


# ── temporal density ──────────────────────────────────────────


def test_temporal_density_first_event():
    """first event in window (no gap) → assume isolated → high score."""
    score = _temporal_density_score(None, [])
    assert score == 0.85


def test_temporal_density_very_short_gap():
    """7-minute gap → same cluster → very low score."""
    score = _temporal_density_score(7, [7, 120, 300])
    assert score == 0.10


def test_temporal_density_short_gap():
    """20-minute gap → still clustered."""
    score = _temporal_density_score(20, [20, 120, 300])
    assert score == 0.25


def test_temporal_density_moderate_gap():
    """45-minute gap → moderate."""
    score = _temporal_density_score(45, [45, 120, 300])
    assert score == 0.45


def test_temporal_density_long_gap():
    """2-hour gap → likely isolated."""
    score = _temporal_density_score(120, [120, 300, 720])
    assert score == 0.65


def test_temporal_density_very_long_gap():
    """6-hour gap → clearly isolated."""
    score = _temporal_density_score(360, [360, 720])
    assert score == 0.80


def test_temporal_density_extreme_gap():
    """24-hour gap → extremely isolated."""
    score = _temporal_density_score(1440, [1440])
    assert score == 0.95


# ── recovery quality ──────────────────────────────────────────


def test_recovery_quality_unknown_last_event():
    """last event (no next gap) → neutral."""
    score = _recovery_quality_score(60, None)
    assert score == 0.60


def test_recovery_quality_rapid_refailure():
    """next restart in 5 minutes → restart didn't help."""
    score = _recovery_quality_score(120, 5)
    assert score == 0.08


def test_recovery_quality_short_run():
    """system ran 20 minutes → low quality."""
    score = _recovery_quality_score(120, 20)
    assert score == 0.20


def test_recovery_quality_moderate_run():
    """system ran 45 minutes → moderate."""
    score = _recovery_quality_score(120, 45)
    assert score == 0.40


def test_recovery_quality_good_run():
    """system ran 2 hours → decent recovery."""
    score = _recovery_quality_score(120, 120)
    assert score == 0.60


def test_recovery_quality_excellent_run():
    """system ran 6 hours → strong recovery."""
    score = _recovery_quality_score(120, 360)
    assert score == 0.80


def test_recovery_quality_outstanding_run():
    """system ran 18 hours → very strong."""
    score = _recovery_quality_score(120, 1080)
    assert score == 0.92


# ── root cause diversity ─────────────────────────────────────


def test_root_cause_single_event():
    """only one message → neutral score."""
    score = _root_cause_score("process restart", ["process restart"], self_index=0)
    assert score == 0.50


def test_root_cause_identical_messages():
    """all messages are the same → high similarity → low score."""
    msgs = [
        "catch-up: commit pending changes before process restart",
        "catch-up: commit pending changes before process restart",
        "catch-up: commit pending changes before process restart",
    ]
    score = _root_cause_score(msgs[0], msgs, self_index=0)
    assert score < 0.30


def test_root_cause_diverse_messages():
    """different messages → low similarity → higher score."""
    msgs = [
        "catch-up: commit pending changes before process restart",
        "add post-restart recovery scorer with tests",
        "ssh key mismatch causing push failure",
    ]
    score = _root_cause_score(msgs[0], msgs)
    assert score > 0.40


# ── interpretation ────────────────────────────────────────────


def test_interpret_high_score():
    assert _interpret(0.80, 360) == "isolated anomaly"


def test_interpret_moderate_score():
    assert _interpret(0.60, 120) == "moderate signal"


def test_interpret_low_score_short_gap():
    result = _interpret(0.20, 30)
    assert "noise" in result


def test_interpret_very_low_score():
    assert "noise" in _interpret(0.08, 5)


# ── trend computation ─────────────────────────────────────────


def test_trend_declining():
    """first half high, second half low → declining."""
    scores = [0.9, 0.8, 0.7, 0.3, 0.2, 0.1]
    assert _compute_trend(scores) == "declining"


def test_trend_increasing():
    """first half low, second half high → increasing."""
    scores = [0.1, 0.2, 0.3, 0.7, 0.8, 0.9]
    assert _compute_trend(scores) == "increasing"


def test_trend_stable():
    """scores are roughly the same → stable."""
    scores = [0.5, 0.55, 0.50, 0.48, 0.52, 0.50]
    assert _compute_trend(scores) == "stable"


def test_trend_insufficient_data():
    """fewer than 3 scores → insufficient."""
    assert _compute_trend([0.5, 0.6]) == "insufficient data"
    assert _compute_trend([0.5]) == "insufficient data"


# ── score_events integration ─────────────────────────────────


def _make_events(gaps_minutes):
    """Create a list of RestartEvent with given inter-event gaps."""
    base = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
    events = [RestartEvent(sha="abc000", timestamp=base, message="recovery")]
    cumulative = 0
    for i, gap in enumerate(gaps_minutes):
        cumulative += gap
        ts = base + timedelta(minutes=cumulative)
        events.append(RestartEvent(
            sha=f"abc{i+1:03d}",
            timestamp=ts,
            message="catch-up: commit pending changes before process restart",
        ))
    return events


def test_score_events_empty():
    report = score_events([])
    assert report.total_events == 0
    assert report.mean_score == 0.0
    assert report.trend == "unknown"


def test_score_events_single():
    events = [RestartEvent(
        sha="abc001",
        timestamp=datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc),
        message="recovery",
    )]
    report = score_events(events)
    assert report.total_events == 1
    assert len(report.events) == 1


def test_score_events_clustered():
    """rapid restarts (5 min apart) → low scores → noise verdict."""
    events = _make_events([5, 5, 5, 5])
    report = score_events(events)
    assert report.total_events == 5
    assert report.mean_score < 0.50


def test_score_events_spread_out():
    """restarts 6 hours apart → higher scores."""
    events = _make_events([360, 360, 360, 360])
    report = score_events(events)
    assert report.total_events == 5
    assert report.mean_score > 0.50


def test_score_events_mixed_pattern():
    """some clustered, some spread → mixed scores."""
    events = _make_events([5, 360, 5, 360])
    report = score_events(events)
    assert report.total_events == 5
    # mixed pattern: mean should be moderate
    assert 0.20 < report.mean_score < 0.80
