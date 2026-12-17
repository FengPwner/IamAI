"""stroke_recovery_velocity — measure how fast the writer bounces back from stalls.

A stall is inevitable in long-running autonomous systems: the process
gets reclaimed, the disk fills, the network drops.  What separates a
healthy writer from a fragile one is **how quickly it recovers**.

This module quantifies that recovery by measuring the ratio between
the stall duration and the writer's normal cadence.  A *snap* recovery
means the writer barely noticed; a *dead* recovery means something
structural broke and had to be rebuilt.

Recovery grades:

==========  =====================================================
grade       meaning
==========  =====================================================
snap        velocity < 1.5 — resumed within ~1.5× normal cadence
elastic     ≥ 1.5 — took a few cycles to warm up
sluggish    ≥ 3.0 — significant hesitation, possible partial loss
dead        ≥ 5.0 — recovery took far longer than the stall itself
==========  =====================================================

The velocity is computed as::

    velocity = stall_duration / cadence

where ``stall_duration`` is the gap in seconds between the last stroke
before the stall and the first stroke after, and ``cadence`` is the
writer's expected interval between strokes.

Usage::

    from iamai.stroke_recovery_velocity import (
        detect_stalls, recovery_profile, recovery_report,
    )

    timestamps = [0, 15, 30, 45, 3600, 3615, 3630]
    stalls = detect_stalls(timestamps, threshold=120)
    profile = recovery_profile(stalls, cadence=15)
    print(recovery_report(profile))
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Grade boundaries
# ---------------------------------------------------------------------------

_GRADES = [
    (5.0, "dead"),
    (3.0, "sluggish"),
    (1.5, "elastic"),
]
_DEFAULT_GRADE = "snap"


def recovery_grade(velocity: float) -> str:
    """Classify a recovery velocity into a grade.

    >>> recovery_grade(0.0)
    'snap'
    >>> recovery_grade(1.0)
    'snap'
    >>> recovery_grade(1.49)
    'snap'
    >>> recovery_grade(1.5)
    'elastic'
    >>> recovery_grade(2.0)
    'elastic'
    >>> recovery_grade(3.0)
    'sluggish'
    >>> recovery_grade(4.9)
    'sluggish'
    >>> recovery_grade(5.0)
    'dead'
    >>> recovery_grade(100.0)
    'dead'
    """
    for threshold, grade in _GRADES:
        if velocity >= threshold:
            return grade
    return _DEFAULT_GRADE


# ---------------------------------------------------------------------------
# Core computations
# ---------------------------------------------------------------------------

def stall_duration(gap_start: float, gap_end: float) -> float:
    """Compute the duration of a stall in seconds.

    >>> stall_duration(100, 200)
    100.0
    >>> stall_duration(0, 0)
    0.0
    >>> stall_duration(50, 30)  # end before start — clamp to 0
    0.0
    """
    return max(0.0, float(gap_end - gap_start))


def recovery_velocity(stall_seconds: float, cadence: float) -> float:
    """Compute how many cadence-periods the recovery took.

    A velocity of 1.0 means the stall lasted exactly one cadence
    interval — effectively no stall at all.  Higher values indicate
    longer recoveries relative to normal operation.

    >>> recovery_velocity(30, 15)
    2.0
    >>> recovery_velocity(15, 15)
    1.0
    >>> recovery_velocity(0, 15)
    0.0
    >>> recovery_velocity(100, 0)  # zero cadence — infinite, clamp
    0.0
    >>> round(recovery_velocity(45, 15), 4)
    3.0
    """
    if cadence <= 0:
        return 0.0
    return round(stall_seconds / cadence, 4)


# ---------------------------------------------------------------------------
# Stall detection from timestamp sequences
# ---------------------------------------------------------------------------

def detect_stalls(
    timestamps: Sequence[float],
    threshold: float = 120.0,
) -> List[Dict[str, float]]:
    """Find stalls in a sequence of stroke timestamps.

    A stall is any gap between consecutive timestamps that exceeds
    ``threshold`` seconds.

    Parameters
    ----------
    timestamps : sequence of float
        Monotonically increasing epoch timestamps of strokes.
    threshold : float
        Minimum gap (seconds) to count as a stall.

    Returns
    -------
    list of dicts with keys: gap_start, gap_end, duration

    >>> stalls = detect_stalls([0, 15, 30, 45, 3600, 3615], threshold=120)
    >>> len(stalls)
    1
    >>> stalls[0]["duration"]
    3555.0

    >>> detect_stalls([0, 10, 20, 30], threshold=120)
    []

    >>> detect_stalls([], threshold=120)
    []

    >>> detect_stalls([100], threshold=120)
    []
    """
    stalls = []
    for i in range(1, len(timestamps)):
        gap = timestamps[i] - timestamps[i - 1]
        if gap > threshold:
            stalls.append({
                "gap_start": float(timestamps[i - 1]),
                "gap_end": float(timestamps[i]),
                "duration": float(gap),
            })
    return stalls


def velocities_from_stalls(
    stalls: Sequence[Dict[str, float]],
    cadence: float,
) -> List[float]:
    """Compute recovery velocities for a list of detected stalls.

    >>> stalls = [{"gap_start": 0, "gap_end": 300, "duration": 300}]
    >>> velocities_from_stalls(stalls, cadence=15)
    [20.0]
    >>> velocities_from_stalls([], 15)
    []
    """
    return [recovery_velocity(s["duration"], cadence) for s in stalls]


# ---------------------------------------------------------------------------
# Trend analysis
# ---------------------------------------------------------------------------

def recovery_trend(velocities: Sequence[float]) -> str:
    """Classify whether recovery is getting faster or slower over time.

    Returns one of: "improving", "stable", "degrading".

    >>> recovery_trend([10.0, 5.0, 2.0, 1.0])
    'improving'
    >>> recovery_trend([2.0, 2.0, 2.0])
    'stable'
    >>> recovery_trend([1.0, 3.0, 5.0, 10.0])
    'degrading'
    >>> recovery_trend([])
    'stable'
    >>> recovery_trend([5.0])
    'stable'
    """
    if len(velocities) < 2:
        return "stable"

    mid = len(velocities) // 2
    first_half = velocities[:mid]
    second_half = velocities[mid:]

    avg_first = sum(first_half) / len(first_half)
    avg_second = sum(second_half) / len(second_half)

    delta = avg_second - avg_first

    if delta < -0.5:
        return "improving"
    elif delta > 0.5:
        return "degrading"
    return "stable"


# ---------------------------------------------------------------------------
# Recovery profile
# ---------------------------------------------------------------------------

def recovery_profile(
    stalls: Sequence[Dict[str, float]],
    cadence: float,
) -> Dict[str, Any]:
    """Build a summary profile of all recovery events.

    >>> stalls = detect_stalls([0, 15, 30, 3600, 3615, 7200, 7215], 120)
    >>> profile = recovery_profile(stalls, cadence=15)
    >>> profile["stall_count"]
    2
    >>> profile["worst_grade"]
    'dead'
    >>> profile["trend"]
    'stable'

    >>> recovery_profile([], cadence=15)["stall_count"]
    0
    """
    if not stalls:
        return {
            "stall_count": 0,
            "velocities": [],
            "grades": [],
            "mean_velocity": 0.0,
            "worst_velocity": 0.0,
            "worst_grade": "snap",
            "trend": "stable",
            "total_stall_time": 0.0,
        }

    velocities = velocities_from_stalls(stalls, cadence)
    grades = [recovery_grade(v) for v in velocities]
    worst_v = max(velocities)
    mean_v = sum(velocities) / len(velocities)
    total_stall = sum(s["duration"] for s in stalls)

    return {
        "stall_count": len(stalls),
        "velocities": velocities,
        "grades": grades,
        "mean_velocity": round(mean_v, 4),
        "worst_velocity": worst_v,
        "worst_grade": recovery_grade(worst_v),
        "trend": recovery_trend(velocities),
        "total_stall_time": total_stall,
    }


# ---------------------------------------------------------------------------
# Per-grade breakdown
# ---------------------------------------------------------------------------

def grade_breakdown(velocities: Sequence[float]) -> Dict[str, int]:
    """Count how many recoveries fall into each grade.

    >>> grade_breakdown([1.0, 2.0, 3.5, 6.0, 0.5])
    {'snap': 2, 'elastic': 1, 'sluggish': 1, 'dead': 1}
    >>> grade_breakdown([])
    {'snap': 0, 'elastic': 0, 'sluggish': 0, 'dead': 0}
    """
    counts = {"snap": 0, "elastic": 0, "sluggish": 0, "dead": 0}
    for v in velocities:
        counts[recovery_grade(v)] += 1
    return counts


def worst_grade(velocities: Sequence[float]) -> Tuple[str, float]:
    """Return the worst recovery grade and its velocity.

    >>> worst_grade([1.0, 2.0, 6.0])
    ('dead', 6.0)
    >>> worst_grade([])
    ('snap', 0.0)
    """
    if not velocities:
        return ("snap", 0.0)
    worst_v = max(velocities)
    return (recovery_grade(worst_v), worst_v)


def best_grade(velocities: Sequence[float]) -> Tuple[str, float]:
    """Return the best recovery grade and its velocity.

    >>> best_grade([5.0, 2.0, 0.5])
    ('snap', 0.5)
    >>> best_grade([])
    ('snap', 0.0)
    """
    if not velocities:
        return ("snap", 0.0)
    best_v = min(velocities)
    return (recovery_grade(best_v), best_v)


# ---------------------------------------------------------------------------
# Threshold-based alerting
# ---------------------------------------------------------------------------

def needs_alert(
    profile: Dict[str, Any],
    max_acceptable_velocity: float = 5.0,
) -> bool:
    """Determine if the recovery profile warrants an alert.

    >>> needs_alert({"worst_velocity": 6.0, "trend": "degrading"})
    True
    >>> needs_alert({"worst_velocity": 2.0, "trend": "stable"})
    False
    >>> needs_alert({"worst_velocity": 4.0, "trend": "degrading"})
    True
    """
    if profile.get("worst_velocity", 0) >= max_acceptable_velocity:
        return True
    if profile.get("trend") == "degrading":
        return True
    return False


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def recovery_report(profile: Dict[str, Any]) -> str:
    """Format a recovery profile as a human-readable string.

    >>> profile = recovery_profile(
    ...     detect_stalls([0, 15, 3600, 3615], 120), cadence=15,
    ... )
    >>> recovery_report(profile)
    'recovery: 1 stall, worst 239.0x (dead), trend stable, total stall 3585.0s'

    >>> recovery_report(recovery_profile([], cadence=15))
    'recovery: no stalls detected — all snap'
    """
    if profile["stall_count"] == 0:
        return "recovery: no stalls detected — all snap"

    return (
        f"recovery: {profile['stall_count']} stall"
        f"{'s' if profile['stall_count'] != 1 else ''}, "
        f"worst {profile['worst_velocity']}x ({profile['worst_grade']}), "
        f"trend {profile['trend']}, "
        f"total stall {profile['total_stall_time']}s"
    )


# ---------------------------------------------------------------------------
# Sliding window analysis
# ---------------------------------------------------------------------------

def sliding_window_velocities(
    timestamps: Sequence[float],
    cadence: float,
    threshold: float = 120.0,
    window_size: int = 10,
) -> List[List[float]]:
    """Split timestamps into windows and compute velocities per window.

    >>> ts = [0, 15, 30, 45, 60, 75, 90, 105, 120, 135,
    ...       500, 515, 530, 545, 560, 575, 590, 605, 620, 635]
    >>> windows = sliding_window_velocities(ts, cadence=15, threshold=120, window_size=10)
    >>> len(windows)
    2

    >>> sliding_window_velocities([0, 10], cadence=15, window_size=10)
    []
    """
    if len(timestamps) < window_size:
        return []

    windows = []
    for i in range(0, len(timestamps) - window_size + 1, window_size):
        chunk = timestamps[i : i + window_size]
        stalls = detect_stalls(chunk, threshold)
        vels = velocities_from_stalls(stalls, cadence)
        windows.append(vels)
    return windows
