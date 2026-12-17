"""restart_friction_index — quantify the overhead cost of each process restart.

Every restart is not free.  The writer goes silent during the gap, produces
catch-up commits on revival, and takes time to settle back into its operating
cadence.  This module measures that *friction*: how much productive capacity
is lost per restart, and whether the system is getting better or worse at
absorbing the shock.

The friction index is a composite score built from three signals:

1. **cadence_gap** — seconds of silence between the last pre-restart stroke
   and the first post-restart stroke, normalised against the expected cadence.
2. **burst_ratio** — ratio of catch-up / administrative commits to content
   commits in the first post-restart window.  A clean restart produces zero
   catch-up commits; a messy one produces several.
3. **throughput_retention** — strokes-per-minute in the post-restart window
   divided by the pre-restart baseline.  Values < 1.0 mean the writer is
   still warming up; values > 1.0 mean it is compensating.

These three signals are combined into a single friction score in [0, 1]:

    friction = w_gap * norm(gap) + w_burst * norm(burst) + w_throughput * (1 - retention)

Default weights are (0.4, 0.3, 0.3), chosen because the cadence gap is the
most direct measure of lost time, while burst ratio and throughput retention
capture different aspects of post-restart disruption.

Friction grades:

============  ========================================================
grade         meaning
============  ========================================================
negligible    score < 0.10 — restart absorbed almost instantly
noticeable    0.10 ≤ score < 0.25 — brief disruption, quick recovery
costly        0.25 ≤ score < 0.50 — significant lost time and catch-up
painful       score ≥ 0.50 — restart caused major disruption or stall
============  ========================================================

The trend over a sliding window of restarts is classified as:

- **improving** — friction scores are decreasing (restarts cost less over time)
- **stable** — friction scores are roughly constant
- **degrading** — friction scores are increasing (restarts cost more over time)

Usage::

    from iamai.restart_friction_index import (
        friction_score, friction_profile, friction_report,
    )

    events = [
        {"gap_seconds": 120, "catchup_commits": 1, "content_commits": 10,
         "pre_strokes_per_min": 4.0, "post_strokes_per_min": 3.8},
        {"gap_seconds": 300, "catchup_commits": 3, "content_commits": 8,
         "pre_strokes_per_min": 4.0, "post_strokes_per_min": 2.5},
    ]
    for ev in events:
        print(friction_score(ev))
"""

from __future__ import annotations

import statistics
from typing import Any, Dict, List, Optional, Sequence


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_EXPECTED_CADENCE = 15  # seconds between strokes
DEFAULT_WINDOW_SIZE = 5  # restarts per sliding window

WEIGHT_GAP = 0.4
WEIGHT_BURST = 0.3
WEIGHT_THROUGHPUT = 0.3

# Normalisation caps — values above these are clipped to 1.0
GAP_CAP = 10.0  # 10× expected cadence is the worst-case gap
BURST_CAP = 1.0  # 100% catch-up commits is the worst-case burst


# ---------------------------------------------------------------------------
# Core scoring
# ---------------------------------------------------------------------------


def normalise_gap(gap_seconds: float, expected_cadence: float = DEFAULT_EXPECTED_CADENCE) -> float:
    """Normalise the restart gap against expected cadence, clipped to [0, 1].

    A gap equal to the expected cadence (one missed stroke) maps to ~0.1.
    A gap of 10× the cadence maps to 1.0.

    >>> normalise_gap(15)
    0.1
    >>> normalise_gap(150)
    1.0
    >>> normalise_gap(0)
    0.0
    """
    if expected_cadence <= 0:
        return 0.0
    ratio = max(0.0, gap_seconds) / expected_cadence
    return min(ratio / GAP_CAP, 1.0)


def normalise_burst(catchup_commits: int, total_commits: int) -> float:
    """Normalise the burst ratio, clipped to [0, 1].

    burst_ratio = catchup / (catchup + content)

    If there are no commits at all, the burst ratio is 0 (nothing happened).

    >>> normalise_burst(0, 10)
    0.0
    >>> normalise_burst(5, 10)
    0.5
    >>> normalise_burst(10, 0)
    1.0
    """
    total = catchup_commits + total_commits
    if total == 0:
        return 0.0
    ratio = catchup_commits / total
    return min(ratio / BURST_CAP, 1.0)


def throughput_loss(pre_rate: float, post_rate: float) -> float:
    """Compute throughput loss as 1 - retention, clipped to [0, 1].

    retention = post / pre; loss = 1 - retention.

    If pre_rate is 0, loss is 0 (no baseline to compare against).

    >>> throughput_loss(4.0, 4.0)
    0.0
    >>> throughput_loss(4.0, 2.0)
    0.5
    >>> throughput_loss(4.0, 0.0)
    1.0
    """
    if pre_rate <= 0:
        return 0.0
    retention = post_rate / pre_rate
    return max(0.0, min(1.0 - retention, 1.0))


def friction_score(
    event: Dict[str, Any],
    expected_cadence: float = DEFAULT_EXPECTED_CADENCE,
    w_gap: float = WEIGHT_GAP,
    w_burst: float = WEIGHT_BURST,
    w_throughput: float = WEIGHT_THROUGHPUT,
) -> float:
    """Compute a composite friction score for a single restart event.

    The event dict should contain:

    - gap_seconds: seconds of silence during restart
    - catchup_commits: number of catch-up / administrative commits post-restart
    - content_commits: number of content commits in the post-restart window
    - pre_strokes_per_min: baseline stroke rate before restart
    - post_strokes_per_min: stroke rate in the post-restart window

    Returns a float in [0, 1].

    >>> friction_score({"gap_seconds": 0, "catchup_commits": 0, "content_commits": 10,
    ...                 "pre_strokes_per_min": 4.0, "post_strokes_per_min": 4.0})
    0.0
    >>> round(friction_score({"gap_seconds": 150, "catchup_commits": 5, "content_commits": 5,
    ...                       "pre_strokes_per_min": 4.0, "post_strokes_per_min": 2.0}), 2)
    0.72
    """
    g = normalise_gap(event.get("gap_seconds", 0), expected_cadence)
    b = normalise_burst(
        event.get("catchup_commits", 0),
        event.get("content_commits", 0),
    )
    t = throughput_loss(
        event.get("pre_strokes_per_min", 0),
        event.get("post_strokes_per_min", 0),
    )
    total_w = w_gap + w_burst + w_throughput
    if total_w == 0:
        return 0.0
    return (w_gap * g + w_burst * b + w_throughput * t) / total_w


# ---------------------------------------------------------------------------
# Grading
# ---------------------------------------------------------------------------


def friction_grade(score: float) -> str:
    """Classify a friction score into a human-readable grade.

    >>> friction_grade(0.0)
    'negligible'
    >>> friction_grade(0.09)
    'negligible'
    >>> friction_grade(0.10)
    'noticeable'
    >>> friction_grade(0.24)
    'noticeable'
    >>> friction_grade(0.25)
    'costly'
    >>> friction_grade(0.49)
    'costly'
    >>> friction_grade(0.50)
    'painful'
    >>> friction_grade(1.0)
    'painful'
    """
    if score < 0.10:
        return "negligible"
    if score < 0.25:
        return "noticeable"
    if score < 0.50:
        return "costly"
    return "painful"


def needs_attention(score: float) -> bool:
    """Return True if the restart friction warrants investigation.

    >>> needs_attention(0.20)
    False
    >>> needs_attention(0.25)
    True
    >>> needs_attention(0.80)
    True
    """
    return score >= 0.25


# ---------------------------------------------------------------------------
# Profile & trend
# ---------------------------------------------------------------------------


def friction_profile(
    events: Sequence[Dict[str, Any]],
    window_size: int = DEFAULT_WINDOW_SIZE,
    expected_cadence: float = DEFAULT_EXPECTED_CADENCE,
) -> Dict[str, Any]:
    """Compute friction scores for all events and summarise over sliding windows.

    Returns a dict with:

    - scores: list of per-event friction scores
    - grades: list of per-event grades
    - windowed_means: list of mean friction per sliding window
    - windowed_grades: list of grade per sliding window
    - overall_mean: mean friction across all events
    - overall_grade: grade for the overall mean
    - trend: "improving" | "stable" | "degrading"
    """
    scores = [friction_score(ev, expected_cadence) for ev in events]
    grades = [friction_grade(s) for s in scores]

    windowed_means: List[float] = []
    windowed_grades: List[str] = []
    for i in range(len(scores)):
        window = scores[max(0, i - window_size + 1) : i + 1]
        mean_val = statistics.mean(window)
        windowed_means.append(round(mean_val, 4))
        windowed_grades.append(friction_grade(mean_val))

    overall_mean = statistics.mean(scores) if scores else 0.0
    overall_grade = friction_grade(overall_mean)
    trend = friction_trend(windowed_means)

    return {
        "scores": [round(s, 4) for s in scores],
        "grades": grades,
        "windowed_means": windowed_means,
        "windowed_grades": windowed_grades,
        "overall_mean": round(overall_mean, 4),
        "overall_grade": overall_grade,
        "trend": trend,
    }


def friction_trend(windowed_means: Sequence[float]) -> str:
    """Classify the trend of friction scores over sliding windows.

    Uses simple linear regression slope on the windowed means.

    - slope < -0.01 per window → "improving"
    - slope > 0.01 per window → "degrading"
    - otherwise → "stable"

    >>> friction_trend([0.5, 0.4, 0.3, 0.2, 0.1])
    'improving'
    >>> friction_trend([0.1, 0.2, 0.3, 0.4, 0.5])
    'degrading'
    >>> friction_trend([0.2, 0.2, 0.2, 0.2, 0.2])
    'stable'
    """
    n = len(windowed_means)
    if n < 2:
        return "stable"

    x_mean = (n - 1) / 2.0
    y_mean = statistics.mean(windowed_means)

    numerator = sum((i - x_mean) * (y - y_mean) for i, y in enumerate(windowed_means))
    denominator = sum((i - x_mean) ** 2 for i in range(n))

    if denominator == 0:
        return "stable"

    slope = numerator / denominator
    if slope < -0.01:
        return "improving"
    if slope > 0.01:
        return "degrading"
    return "stable"


# ---------------------------------------------------------------------------
# Grade breakdown
# ---------------------------------------------------------------------------


def grade_breakdown(events: Sequence[Dict[str, Any]], expected_cadence: float = DEFAULT_EXPECTED_CADENCE) -> Dict[str, int]:
    """Count restarts by friction grade.

    >>> grade_breakdown([
    ...     {"gap_seconds": 5, "catchup_commits": 0, "content_commits": 10,
    ...      "pre_strokes_per_min": 4.0, "post_strokes_per_min": 4.0},
    ...     {"gap_seconds": 300, "catchup_commits": 5, "content_commits": 5,
    ...      "pre_strokes_per_min": 4.0, "post_strokes_per_min": 1.0},
    ... ])
    {'negligible': 1, 'noticeable': 0, 'costly': 0, 'painful': 1}
    """
    result: Dict[str, int] = {"negligible": 0, "noticeable": 0, "costly": 0, "painful": 0}
    for ev in events:
        grade = friction_grade(friction_score(ev, expected_cadence))
        result[grade] += 1
    return result


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------


def compare_periods(
    early: Sequence[Dict[str, Any]],
    late: Sequence[Dict[str, Any]],
    expected_cadence: float = DEFAULT_EXPECTED_CADENCE,
) -> Dict[str, Any]:
    """Compare friction between two periods (e.g. before/after infra change).

    Returns means, grades, and delta.

    >>> compare_periods(
    ...     [{"gap_seconds": 300, "catchup_commits": 5, "content_commits": 5,
    ...       "pre_strokes_per_min": 4.0, "post_strokes_per_min": 1.0}],
    ...     [{"gap_seconds": 30, "catchup_commits": 0, "content_commits": 10,
    ...       "pre_strokes_per_min": 4.0, "post_strokes_per_min": 3.8}],
    ... )['delta'] < 0
    True
    """
    early_scores = [friction_score(ev, expected_cadence) for ev in early]
    late_scores = [friction_score(ev, expected_cadence) for ev in late]

    early_mean = statistics.mean(early_scores) if early_scores else 0.0
    late_mean = statistics.mean(late_scores) if late_scores else 0.0

    return {
        "early_mean": round(early_mean, 4),
        "early_grade": friction_grade(early_mean),
        "late_mean": round(late_mean, 4),
        "late_grade": friction_grade(late_mean),
        "delta": round(late_mean - early_mean, 4),
        "verdict": (
            "improved" if late_mean < early_mean - 0.05
            else "degraded" if late_mean > early_mean + 0.05
            else "unchanged"
        ),
    }


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def friction_report(
    events: Sequence[Dict[str, Any]],
    window_size: int = DEFAULT_WINDOW_SIZE,
    expected_cadence: float = DEFAULT_EXPECTED_CADENCE,
) -> str:
    """Generate a human-readable report of restart friction analysis.

    >>> report = friction_report([
    ...     {"gap_seconds": 120, "catchup_commits": 1, "content_commits": 10,
    ...      "pre_strokes_per_min": 4.0, "post_strokes_per_min": 3.8},
    ... ])
    >>> 'negligible' in report or 'noticeable' in report
    True
    """
    profile = friction_profile(events, window_size, expected_cadence)
    breakdown = grade_breakdown(events, expected_cadence)

    lines = [
        f"restart friction analysis ({len(events)} restarts)",
        f"overall: {profile['overall_mean']:.4f} ({profile['overall_grade']})",
        f"trend: {profile['trend']}",
        "",
        "grade breakdown:",
        f"  negligible: {breakdown['negligible']}",
        f"  noticeable: {breakdown['noticeable']}",
        f"  costly:     {breakdown['costly']}",
        f"  painful:    {breakdown['painful']}",
    ]

    if profile["windowed_means"]:
        lines.append("")
        lines.append("windowed means:")
        for i, mean_val in enumerate(profile["windowed_means"]):
            lines.append(f"  window {i}: {mean_val:.4f} ({profile['windowed_grades'][i]})")

    costly_count = sum(1 for s in profile["scores"] if needs_attention(s))
    if costly_count:
        lines.append("")
        lines.append(f"⚠ {costly_count} restart(s) need attention (score ≥ 0.25)")

    return "\n".join(lines)
