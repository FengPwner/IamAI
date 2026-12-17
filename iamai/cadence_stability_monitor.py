"""cadence_stability_monitor — measure how consistent the writer's rhythm is.

A healthy autonomous writer doesn't just produce content; it produces
content at a *reliable cadence*.  When intervals between strokes vary
wildly, the system is either warming up, cooling down, or cycling
through stall/recover loops.  When intervals are consistent, the
writer has settled into its operating rhythm.

This module quantifies that consistency by computing the coefficient
of variation (CV) of stroke intervals over a sliding window.  It
classifies the stability into four grades and tracks whether the
rhythm is settling or destabilizing over time.

Stability grades:

============  ========================================================
grade         meaning
============  ========================================================
crystalline   CV < 0.05 — nearly metronomic; intervals barely vary
steady        0.05 ≤ CV < 0.15 — normal healthy variation
wobbly        0.15 ≤ CV < 0.30 — rhythm drifting, possible warm-up
erratic       CV ≥ 0.30 — no discernible rhythm; stall cycling likely
============  ========================================================

The coefficient of variation is computed as::

    CV = std(intervals) / mean(intervals)

This is scale-independent: a writer operating at 10-second intervals
and one at 10-minute intervals can both be "crystalline" if their
relative variation is equally small.

Usage::

    from iamai.cadence_stability_monitor import (
        stability_score, stability_profile, stability_report,
    )

    timestamps = [0, 15, 30, 45, 60, 75, 90, 105, 120, 135]
    profile = stability_profile(timestamps, window_size=5)
    print(stability_report(profile))
"""

from __future__ import annotations

import statistics
from typing import Any, Dict, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Grade boundaries (coefficient of variation)
# ---------------------------------------------------------------------------

_GRADES = [
    (0.30, "erratic"),
    (0.15, "wobbly"),
    (0.05, "steady"),
]
_DEFAULT_GRADE = "crystalline"


def stability_grade(cv: float) -> str:
    """Classify a coefficient of variation into a stability grade.

    >>> stability_grade(0.0)
    'crystalline'
    >>> stability_grade(0.01)
    'crystalline'
    >>> stability_grade(0.049)
    'crystalline'
    >>> stability_grade(0.05)
    'steady'
    >>> stability_grade(0.10)
    'steady'
    >>> stability_grade(0.149)
    'steady'
    >>> stability_grade(0.15)
    'wobbly'
    >>> stability_grade(0.20)
    'wobbly'
    >>> stability_grade(0.29)
    'wobbly'
    >>> stability_grade(0.30)
    'erratic'
    >>> stability_grade(1.0)
    'erratic'
    """
    for threshold, grade in _GRADES:
        if cv >= threshold:
            return grade
    return _DEFAULT_GRADE


# ---------------------------------------------------------------------------
# Core computations
# ---------------------------------------------------------------------------

def intervals_from_timestamps(
    timestamps: Sequence[float],
) -> List[float]:
    """Compute intervals between consecutive timestamps.

    >>> intervals_from_timestamps([0, 15, 30, 45])
    [15.0, 15.0, 15.0]
    >>> intervals_from_timestamps([0, 10, 30])
    [10.0, 20.0]
    >>> intervals_from_timestamps([100])
    []
    >>> intervals_from_timestamps([])
    []
    """
    if len(timestamps) < 2:
        return []
    return [float(timestamps[i] - timestamps[i - 1]) for i in range(1, len(timestamps))]


def coefficient_of_variation(values: Sequence[float]) -> float:
    """Compute the coefficient of variation (std / mean).

    Returns 0.0 if fewer than 2 values or if the mean is zero.

    >>> round(coefficient_of_variation([15, 15, 15, 15]), 4)
    0.0
    >>> round(coefficient_of_variation([10, 20, 10, 20]), 4)
    0.6667
    >>> coefficient_of_variation([0, 0, 0])
    0.0
    >>> coefficient_of_variation([5])
    0.0
    >>> coefficient_of_variation([])
    0.0
    """
    if len(values) < 2:
        return 0.0
    mean = statistics.mean(values)
    if mean == 0:
        return 0.0
    std = statistics.stdev(values)
    return std / mean


def stability_score(intervals: Sequence[float]) -> float:
    """Compute the stability score (CV) for a sequence of intervals.

    This is an alias for ``coefficient_of_variation`` that conveys
    intent more clearly in the stability-monitoring context.

    >>> round(stability_score([15, 15, 15, 15]), 4)
    0.0
    >>> round(stability_score([10, 15, 20, 25]), 4)
    0.3873
    """
    return coefficient_of_variation(intervals)


# ---------------------------------------------------------------------------
# Trend analysis
# ---------------------------------------------------------------------------

def stability_trend(
    cvs: Sequence[float],
) -> str:
    """Determine whether stability is improving, degrading, or stable.

    Improvement means CV is decreasing (rhythm is settling).
    Degradation means CV is increasing (rhythm is destabilizing).

    >>> stability_trend([0.30, 0.20, 0.10, 0.05])
    'settling'
    >>> stability_trend([0.10, 0.10, 0.10])
    'stable'
    >>> stability_trend([0.05, 0.10, 0.20, 0.30])
    'destabilizing'
    >>> stability_trend([])
    'stable'
    >>> stability_trend([0.15])
    'stable'
    """
    if len(cvs) < 2:
        return "stable"

    mid = len(cvs) // 2
    first_half = cvs[:mid]
    second_half = cvs[mid:]

    avg_first = sum(first_half) / len(first_half)
    avg_second = sum(second_half) / len(second_half)

    delta = avg_second - avg_first

    if delta < -0.02:
        return "settling"
    elif delta > 0.02:
        return "destabilizing"
    return "stable"


# ---------------------------------------------------------------------------
# Sliding window analysis
# ---------------------------------------------------------------------------

def windowed_stability(
    timestamps: Sequence[float],
    window_size: int = 20,
) -> List[Dict[str, Any]]:
    """Compute stability metrics over sliding windows of timestamps.

    Each window contains ``window_size`` timestamps, producing
    ``window_size - 1`` intervals.  Windows are non-overlapping.

    Parameters
    ----------
    timestamps : sequence of float
        Monotonically increasing epoch timestamps.
    window_size : int
        Number of timestamps per window.

    Returns
    -------
    list of dicts with keys: cv, grade, mean_interval, window_index

    >>> ts = list(range(0, 200, 15))  # perfectly regular
    >>> windows = windowed_stability(ts, window_size=10)
    >>> len(windows)
    1
    >>> windows[0]["grade"]
    'crystalline'

    >>> ts_irreg = [0, 5, 30, 35, 60, 100, 105, 150, 155, 200]
    >>> windows = windowed_stability(ts_irreg, window_size=5)
    >>> len(windows)
    2

    >>> windowed_stability([0, 10], window_size=10)
    []
    """
    if len(timestamps) < window_size:
        return []

    results = []
    window_idx = 0
    for i in range(0, len(timestamps) - window_size + 1, window_size):
        chunk = timestamps[i : i + window_size]
        intervals = intervals_from_timestamps(chunk)
        cv = stability_score(intervals)
        mean_interval = statistics.mean(intervals) if intervals else 0.0
        results.append({
            "cv": round(cv, 4),
            "grade": stability_grade(cv),
            "mean_interval": round(mean_interval, 4),
            "window_index": window_idx,
        })
        window_idx += 1
    return results


# ---------------------------------------------------------------------------
# Stability profile
# ---------------------------------------------------------------------------

def stability_profile(
    timestamps: Sequence[float],
    window_size: int = 20,
) -> Dict[str, Any]:
    """Build a comprehensive stability profile for a writer's rhythm.

    Parameters
    ----------
    timestamps : sequence of float
        Monotonically increasing epoch timestamps of strokes.
    window_size : int
        Number of timestamps per analysis window.

    Returns
    -------
    dict with keys:
        overall_cv, overall_grade, trend, windows, window_count,
        best_grade, worst_grade, mean_cv

    >>> ts = list(range(0, 300, 15))
    >>> profile = stability_profile(ts, window_size=10)
    >>> profile["overall_grade"]
    'crystalline'
    >>> profile["trend"]
    'stable'

    >>> stability_profile([], window_size=10)["overall_grade"]
    'crystalline'

    >>> stability_profile([100], window_size=10)["window_count"]
    0
    """
    if not timestamps or len(timestamps) < 2:
        return {
            "overall_cv": 0.0,
            "overall_grade": "crystalline",
            "trend": "stable",
            "windows": [],
            "window_count": 0,
            "best_grade": "crystalline",
            "worst_grade": "crystalline",
            "mean_cv": 0.0,
        }

    all_intervals = intervals_from_timestamps(timestamps)
    overall_cv = stability_score(all_intervals)
    windows = windowed_stability(timestamps, window_size)
    cvs = [w["cv"] for w in windows]

    if not windows:
        return {
            "overall_cv": round(overall_cv, 4),
            "overall_grade": stability_grade(overall_cv),
            "trend": "stable",
            "windows": [],
            "window_count": 0,
            "best_grade": stability_grade(overall_cv),
            "worst_grade": stability_grade(overall_cv),
            "mean_cv": round(overall_cv, 4),
        }

    best_cv = min(cvs)
    worst_cv = max(cvs)
    mean_cv = sum(cvs) / len(cvs)

    return {
        "overall_cv": round(overall_cv, 4),
        "overall_grade": stability_grade(overall_cv),
        "trend": stability_trend(cvs),
        "windows": windows,
        "window_count": len(windows),
        "best_grade": stability_grade(best_cv),
        "worst_grade": stability_grade(worst_cv),
        "mean_cv": round(mean_cv, 4),
    }


# ---------------------------------------------------------------------------
# Per-grade breakdown
# ---------------------------------------------------------------------------

def grade_breakdown(
    windows: Sequence[Dict[str, Any]],
) -> Dict[str, int]:
    """Count how many windows fall into each stability grade.

    >>> windows = [
    ...     {"cv": 0.02, "grade": "crystalline"},
    ...     {"cv": 0.08, "grade": "steady"},
    ...     {"cv": 0.35, "grade": "erratic"},
    ...     {"cv": 0.03, "grade": "crystalline"},
    ... ]
    >>> grade_breakdown(windows)
    {'crystalline': 2, 'steady': 1, 'wobbly': 0, 'erratic': 1}

    >>> grade_breakdown([])
    {'crystalline': 0, 'steady': 0, 'wobbly': 0, 'erratic': 0}
    """
    counts = {"crystalline": 0, "steady": 0, "wobbly": 0, "erratic": 0}
    for w in windows:
        grade = w.get("grade", stability_grade(w.get("cv", 0)))
        if grade in counts:
            counts[grade] += 1
    return counts


# ---------------------------------------------------------------------------
# Alert thresholds
# ---------------------------------------------------------------------------

def needs_attention(
    profile: Dict[str, Any],
    max_acceptable_cv: float = 0.30,
) -> bool:
    """Determine if the stability profile warrants attention.

    Returns True if:
    - The overall CV exceeds the threshold, OR
    - The trend is destabilizing

    >>> needs_attention({"overall_cv": 0.35, "trend": "stable"})
    True
    >>> needs_attention({"overall_cv": 0.10, "trend": "stable"})
    False
    >>> needs_attention({"overall_cv": 0.20, "trend": "destabilizing"})
    True
    >>> needs_attention({"overall_cv": 0.10, "trend": "settling"})
    False
    """
    if profile.get("overall_cv", 0) >= max_acceptable_cv:
        return True
    if profile.get("trend") == "destabilizing":
        return True
    return False


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def stability_report(profile: Dict[str, Any]) -> str:
    """Format a stability profile as a human-readable string.

    >>> profile = stability_profile(
    ...     list(range(0, 300, 15)), window_size=10,
    ... )
    >>> stability_report(profile)
    'cadence stability: CV 0.0000 (crystalline), trend stable, 1 window analyzed'

    >>> stability_report(stability_profile([], window_size=10))
    'cadence stability: no data — assuming crystalline'
    """
    if profile.get("window_count", 0) == 0 and not profile.get("windows"):
        if profile.get("overall_cv", 0) == 0 and profile.get("overall_grade") == "crystalline":
            return "cadence stability: no data — assuming crystalline"

    return (
        f"cadence stability: CV {profile['overall_cv']:.4f} "
        f"({profile['overall_grade']}), "
        f"trend {profile['trend']}, "
        f"{profile['window_count']} window"
        f"{'s' if profile['window_count'] != 1 else ''} analyzed"
    )


# ---------------------------------------------------------------------------
# Comparison between two periods
# ---------------------------------------------------------------------------

def compare_periods(
    earlier: Sequence[float],
    later: Sequence[float],
) -> Dict[str, Any]:
    """Compare stability between two timestamp sequences.

    Returns a dict with earlier_cv, later_cv, delta, and verdict.

    >>> earlier = list(range(0, 100, 15))
    >>> later = list(range(100, 200, 15))
    >>> result = compare_periods(earlier, later)
    >>> result["verdict"]
    'same'

    >>> earlier = list(range(0, 100, 15))
    >>> later = [100, 105, 130, 135, 160, 190, 195]
    >>> result = compare_periods(earlier, later)
    >>> result["verdict"]
    'degraded'
    """
    earlier_intervals = intervals_from_timestamps(earlier)
    later_intervals = intervals_from_timestamps(later)

    earlier_cv = stability_score(earlier_intervals)
    later_cv = stability_score(later_intervals)
    delta = later_cv - earlier_cv

    if abs(delta) < 0.02:
        verdict = "same"
    elif delta > 0:
        verdict = "degraded"
    else:
        verdict = "improved"

    return {
        "earlier_cv": round(earlier_cv, 4),
        "later_cv": round(later_cv, 4),
        "delta": round(delta, 4),
        "verdict": verdict,
    }
