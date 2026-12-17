"""commit_burst_detector — detect bursts of rapid strokes following silence.

A stall gets attention; the recovery after a stall tells you more.
When the writer resumes after being reclaimed or paused, it sometimes
fires a burst of strokes in quick succession — compensating for lost
time, draining a backlog, or simply warming up before settling back
into its normal cadence.

This module detects those bursts, classifies their intensity, and
tracks whether bursts are becoming more frequent (a sign the system
is cycling through stall/recover loops rather than running smoothly).

Burst detection works on a sliding window of stroke intervals:

1. Compute the median interval over the full history.
2. Mark any window where ≥3 consecutive intervals are all below
   ``threshold × median`` as a burst.
3. Classify burst intensity by how far below the median the
   intervals fall.

Burst grades:

=========  =====================================================
grade      meaning
=========  =====================================================
mild       intervals at 50-75% of median — slightly accelerated
moderate   intervals at 25-50% of median — clearly compensating
intense    intervals < 25% of median — rapid-fire catch-up
=========  =====================================================

The burst index is the fraction of recent strokes that fall inside
a detected burst window.  A healthy writer has burst_index < 0.1;
a writer stuck in stall/recover loops pushes it above 0.3.

Usage::

    from iamai.commit_burst_detector import (
        detect_bursts, classify_burst, burst_report,
    )

    intervals = [15, 15, 14, 15, 3600, 3, 4, 2, 5, 15, 15]
    bursts = detect_bursts(intervals, threshold=0.5)
    for b in bursts:
        print(classify_burst(b["mean_ratio"]), b)
"""

from __future__ import annotations

import statistics
from typing import Any, Dict, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Grade boundaries (ratio of burst-interval-mean to overall median)
# ---------------------------------------------------------------------------

_GRADES = [
    (0.25, "intense"),
    (0.50, "moderate"),
]
_DEFAULT_GRADE = "mild"


def classify_burst(ratio: float) -> str:
    """Classify a burst by its mean-interval / median-interval ratio.

    Parameters
    ----------
    ratio : float
        Mean interval within the burst divided by the overall median
        interval.  Lower means more intense.

    Returns
    -------
    str
        One of 'intense', 'moderate', 'mild'.
    """
    for boundary, grade in _GRADES:
        if ratio < boundary:
            return grade
    return _DEFAULT_GRADE


# ---------------------------------------------------------------------------
# Core detection
# ---------------------------------------------------------------------------

def compute_median_interval(intervals: Sequence[float]) -> float:
    """Return the median of a sequence of intervals.

    Returns 0.0 for empty sequences.
    """
    if not intervals:
        return 0.0
    return float(statistics.median(intervals))


def detect_bursts(
    intervals: Sequence[float],
    threshold: float = 0.5,
    min_consecutive: int = 3,
) -> List[Dict[str, Any]]:
    """Find burst windows in a sequence of stroke intervals.

    A burst is a run of ≥``min_consecutive`` consecutive intervals
    that are all below ``threshold × median``.

    Parameters
    ----------
    intervals : sequence of float
        Time gaps between consecutive strokes, in seconds.
    threshold : float
        Fraction of median below which an interval counts as "fast".
    min_consecutive : int
        Minimum run length to qualify as a burst.

    Returns
    -------
    list of dict
        Each dict has keys: start, end, length, mean_interval,
        mean_ratio, grade.
    """
    if len(intervals) < min_consecutive:
        return []

    median = compute_median_interval(intervals)
    if median <= 0:
        return []

    cutoff = threshold * median
    bursts: List[Dict[str, Any]] = []
    run_start: Optional[int] = None

    for i, iv in enumerate(intervals):
        if iv < cutoff:
            if run_start is None:
                run_start = i
        else:
            if run_start is not None:
                run_len = i - run_start
                if run_len >= min_consecutive:
                    run = intervals[run_start:i]
                    mean_iv = statistics.mean(run)
                    bursts.append({
                        "start": run_start,
                        "end": i,
                        "length": run_len,
                        "mean_interval": round(mean_iv, 2),
                        "mean_ratio": round(mean_iv / median, 4),
                        "grade": classify_burst(mean_iv / median),
                    })
                run_start = None

    # Handle trailing run
    if run_start is not None:
        run_len = len(intervals) - run_start
        if run_len >= min_consecutive:
            run = intervals[run_start:]
            mean_iv = statistics.mean(run)
            bursts.append({
                "start": run_start,
                "end": len(intervals),
                "length": run_len,
                "mean_interval": round(mean_iv, 2),
                "mean_ratio": round(mean_iv / median, 4),
                "grade": classify_burst(mean_iv / median),
            })

    return bursts


# ---------------------------------------------------------------------------
# Burst index
# ---------------------------------------------------------------------------

def burst_index(
    intervals: Sequence[float],
    bursts: List[Dict[str, Any]],
) -> float:
    """Fraction of intervals that fall inside any detected burst.

    Returns 0.0 when there are no intervals.
    """
    if not intervals:
        return 0.0

    burst_count = sum(b["length"] for b in bursts)
    return round(burst_count / len(intervals), 4)


def classify_health(index: float) -> str:
    """Classify writer health by burst index.

    Returns
    -------
    str
        'healthy' (< 0.1), 'cycling' (0.1–0.3), or 'looping' (> 0.3).
    """
    if index < 0.1:
        return "healthy"
    elif index <= 0.3:
        return "cycling"
    else:
        return "looping"


# ---------------------------------------------------------------------------
# Burst trend over sliding windows
# ---------------------------------------------------------------------------

def burst_trend(
    intervals: Sequence[float],
    window_size: int = 50,
    threshold: float = 0.5,
    min_consecutive: int = 3,
) -> str:
    """Determine whether bursts are increasing, stable, or decreasing.

    Splits the interval history into two halves and compares their
    burst indices.

    Returns
    -------
    str
        'increasing', 'stable', or 'decreasing'.
    """
    if len(intervals) < window_size * 2:
        return "insufficient_data"

    mid = len(intervals) // 2
    first_half = intervals[:mid]
    second_half = intervals[mid:]

    bursts_first = detect_bursts(first_half, threshold, min_consecutive)
    bursts_second = detect_bursts(second_half, threshold, min_consecutive)

    idx_first = burst_index(first_half, bursts_first)
    idx_second = burst_index(second_half, bursts_second)

    diff = idx_second - idx_first
    if diff > 0.05:
        return "increasing"
    elif diff < -0.05:
        return "decreasing"
    else:
        return "stable"


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def burst_report(
    intervals: Sequence[float],
    threshold: float = 0.5,
    min_consecutive: int = 3,
) -> Dict[str, Any]:
    """Produce a full burst analysis report.

    Returns
    -------
    dict
        Keys: median_interval, burst_count, bursts, burst_index,
        health, trend.
    """
    median = compute_median_interval(intervals)
    bursts = detect_bursts(intervals, threshold, min_consecutive)
    idx = burst_index(intervals, bursts)
    trend = burst_trend(intervals, threshold=threshold,
                        min_consecutive=min_consecutive)

    return {
        "median_interval": round(median, 2),
        "burst_count": len(bursts),
        "bursts": bursts,
        "burst_index": idx,
        "health": classify_health(idx),
        "trend": trend,
    }
