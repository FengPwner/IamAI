"""stroke_recovery_index — measure how well the writer recovers after a disruption.

A disruption is any event that breaks the writer's normal cadence: a process
restart, a git lock conflict, a container reclaim, a network outage, or simply
an unexplained silence.  The restart_friction_index measures the *cost* of the
event itself; this module measures the *quality of recovery* afterward — did
the writer snap back to full rhythm, limp along at reduced capacity, or stall
again before settling?

The recovery index is built from four signals:

1. **time_to_first_stroke** — seconds from disruption end to the first new
   content stroke (not catch-up / admin).  Fast recovery means the writer
   loop is healthy and the pipeline is warm.

2. **cadence_restoration** — ratio of the post-recovery stroke rate to the
   pre-disruption baseline, measured over a configurable window.  1.0 means
   full restoration; values above 1.0 indicate compensatory bursts (which
   carry their own risk).

3. **second_stall_probability** — whether the writer stalled *again* within
   the observation window after the initial recovery.  A writer that recovers
   and immediately stalls is not truly recovered.

4. **content_quality_retention** — whether the post-recovery strokes maintain
   vocabulary diversity and avoid template recycling.  Recovery that produces
   only low-effort placeholder strokes is cosmetic, not functional.

These are combined into a recovery score in [0, 1]:

    recovery = w_time * norm(time) + w_cadence * cadence
             + w_stability * (1 - second_stall)
             + w_quality * quality_retention

Default weights: (0.25, 0.30, 0.25, 0.20).

Recovery grades:

============  ========================================================
grade         meaning
============  ========================================================
rapid         score ≥ 0.85 — writer snapped back almost instantly
gradual       0.65 ≤ score < 0.85 — took a while but fully recovered
sluggish      0.40 ≤ score < 0.65 — partial recovery, lingering effects
stalled       score < 0.40 — recovery failed or writer stalled again
============  ========================================================

The trend over a sliding window of recovery events:

- **accelerating** — recovery is getting faster over time
- **stable** — recovery quality is roughly constant
- **degrading** — recovery is getting slower (the system is becoming brittle)

Usage::

    from iamai.stroke_recovery_index import (
        recovery_score, recovery_profile, recovery_report,
    )

    events = [
        {
            "disruption_type": "restart",
            "disruption_end": "2026-12-17T10:00:00+00:00",
            "first_stroke_at": "2026-12-17T10:00:45+00:00",
            "pre_strokes_per_min": 4.0,
            "post_strokes_per_min": 3.8,
            "second_stall": False,
            "vocabulary_retention": 0.92,
        },
    ]
    for ev in events:
        print(recovery_score(ev))
"""

from __future__ import annotations

import statistics
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_EXPECTED_CADENCE = 15  # seconds between strokes
DEFAULT_OBSERVATION_WINDOW = 600  # seconds to watch after recovery
DEFAULT_WINDOW_SIZE = 5  # events per sliding window for trend

WEIGHT_TIME = 0.25
WEIGHT_CADENCE = 0.30
WEIGHT_STABILITY = 0.25
WEIGHT_QUALITY = 0.20

# Normalisation: time_to_first_stroke above this many seconds → norm = 0.0
FIRST_STROKE_CAP = 300  # 5 minutes is the worst-case for first stroke

# Cadence restoration above this is considered overcompensating
OVERCOMPENSATION_THRESHOLD = 1.25


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------


def _parse_iso(s: str) -> datetime:
    """Parse an ISO-8601 timestamp to a timezone-aware datetime."""
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    return datetime.fromisoformat(s)


# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------


def _norm_first_stroke(seconds: float) -> float:
    """Normalise time-to-first-stroke into [0, 1].

    0 seconds → 1.0 (instant recovery).
    FIRST_STROKE_CAP or more → 0.0.
    """
    if seconds <= 0:
        return 1.0
    clamped = min(seconds, FIRST_STROKE_CAP)
    return 1.0 - (clamped / FIRST_STROKE_CAP)


def _norm_cadence(ratio: float) -> float:
    """Normalise cadence restoration ratio into [0, 1].

    1.0 → 1.0 (perfect restoration).
    0.0 → 0.0 (no output at all).
    Values > OVERCOMPENSATION_THRESHOLD are penalised slightly.
    """
    if ratio <= 0.0:
        return 0.0
    if ratio > OVERCOMPENSATION_THRESHOLD:
        # Penalise overcompensation: each 0.1 above threshold costs 0.05
        overshoot = ratio - OVERCOMPENSATION_THRESHOLD
        penalty = min(overshoot * 0.5, 0.3)
        return max(0.0, 1.0 - penalty)
    return min(ratio, 1.0)


def _norm_quality(retention: float) -> float:
    """Normalise vocabulary quality retention into [0, 1]."""
    return max(0.0, min(1.0, retention))


# ---------------------------------------------------------------------------
# Core scoring
# ---------------------------------------------------------------------------


def recovery_score(event: Dict[str, Any]) -> float:
    """Compute the recovery score for a single disruption event.

    Parameters
    ----------
    event : dict
        Must contain:
        - disruption_end (str): ISO timestamp of when disruption ended
        - first_stroke_at (str): ISO timestamp of first post-recovery stroke
        - pre_strokes_per_min (float): baseline rate before disruption
        - post_strokes_per_min (float): rate after recovery
        - second_stall (bool): did the writer stall again within window?
        - vocabulary_retention (float): 0–1 ratio of vocab diversity retained

    Returns
    -------
    float in [0, 1]
    """
    # Time to first stroke
    t_end = _parse_iso(event["disruption_end"])
    t_first = _parse_iso(event["first_stroke_at"])
    gap = (t_first - t_end).total_seconds()

    time_norm = _norm_first_stroke(gap)
    cadence_norm = _norm_cadence(
        event["post_strokes_per_min"] / max(event["pre_strokes_per_min"], 0.001)
    )
    stability = 0.0 if event["second_stall"] else 1.0
    quality_norm = _norm_quality(event.get("vocabulary_retention", 1.0))

    score = (
        WEIGHT_TIME * time_norm
        + WEIGHT_CADENCE * cadence_norm
        + WEIGHT_STABILITY * stability
        + WEIGHT_QUALITY * quality_norm
    )
    return round(max(0.0, min(1.0, score)), 4)


# ---------------------------------------------------------------------------
# Grading
# ---------------------------------------------------------------------------


def grade(score: float) -> str:
    """Classify a recovery score into a human-readable grade."""
    if score >= 0.85:
        return "rapid"
    if score >= 0.65:
        return "gradual"
    if score >= 0.40:
        return "sluggish"
    return "stalled"


# ---------------------------------------------------------------------------
# Profile and report
# ---------------------------------------------------------------------------


def recovery_profile(event: Dict[str, Any]) -> Dict[str, Any]:
    """Compute a full recovery profile for one event.

    Returns a dict with the score, grade, and individual component scores.
    """
    t_end = _parse_iso(event["disruption_end"])
    t_first = _parse_iso(event["first_stroke_at"])
    gap = (t_first - t_end).total_seconds()

    ratio = event["post_strokes_per_min"] / max(event["pre_strokes_per_min"], 0.001)

    return {
        "score": recovery_score(event),
        "grade": grade(recovery_score(event)),
        "time_to_first_stroke": round(gap, 1),
        "cadence_ratio": round(ratio, 3),
        "second_stall": event["second_stall"],
        "vocabulary_retention": event.get("vocabulary_retention", 1.0),
        "disruption_type": event.get("disruption_type", "unknown"),
    }


def recovery_trend(
    scores: Sequence[float],
    window: int = DEFAULT_WINDOW_SIZE,
) -> str:
    """Classify the trend of recovery scores over a sliding window.

    Returns one of: 'accelerating', 'stable', 'degrading'.
    """
    if len(scores) < 2:
        return "stable"

    recent = list(scores[-window:])
    if len(recent) < 2:
        return "stable"

    mid = len(recent) // 2
    first_half = statistics.mean(recent[:mid]) if mid > 0 else recent[0]
    second_half = statistics.mean(recent[mid:]) if mid < len(recent) else recent[-1]

    delta = second_half - first_half
    if delta > 0.05:
        return "accelerating"
    if delta < -0.05:
        return "degrading"
    return "stable"


def recovery_report(events: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Generate a summary report across multiple recovery events.

    Returns
    -------
    dict with:
        - count: number of events
        - mean_score: average recovery score
        - median_score: median recovery score
        - grades: dict of grade → count
        - trend: overall trend classification
        - profiles: list of individual profiles
    """
    if not events:
        return {
            "count": 0,
            "mean_score": 0.0,
            "median_score": 0.0,
            "grades": {},
            "trend": "stable",
            "profiles": [],
        }

    profiles = [recovery_profile(e) for e in events]
    scores = [p["score"] for p in profiles]

    grade_counts: Dict[str, int] = {}
    for p in profiles:
        g = p["grade"]
        grade_counts[g] = grade_counts.get(g, 0) + 1

    return {
        "count": len(events),
        "mean_score": round(statistics.mean(scores), 4),
        "median_score": round(statistics.median(scores), 4),
        "grades": grade_counts,
        "trend": recovery_trend(scores),
        "profiles": profiles,
    }


# ---------------------------------------------------------------------------
# Convenience: detect disruptions from stroke timestamps
# ---------------------------------------------------------------------------


def detect_disruptions(
    timestamps: Sequence[str],
    expected_interval: float = DEFAULT_EXPECTED_CADENCE,
    stall_multiplier: float = 3.0,
) -> List[Dict[str, str]]:
    """Scan a sequence of stroke timestamps and identify disruption gaps.

    A gap longer than `expected_interval * stall_multiplier` is considered
    a disruption.

    Returns a list of dicts with 'disruption_start', 'disruption_end',
    and 'gap_seconds'.
    """
    if len(timestamps) < 2:
        return []

    threshold = expected_interval * stall_multiplier
    disruptions: List[Dict[str, str]] = []

    for i in range(1, len(timestamps)):
        t_prev = _parse_iso(timestamps[i - 1])
        t_curr = _parse_iso(timestamps[i])
        gap = (t_curr - t_prev).total_seconds()

        if gap > threshold:
            disruptions.append({
                "disruption_start": timestamps[i - 1],
                "disruption_end": timestamps[i],
                "gap_seconds": str(round(gap, 1)),
            })

    return disruptions
