"""stroke_rhythm — classify the cadence pattern of a stroke sequence.

An autonomous writer produces strokes at roughly regular intervals.
But "roughly" hides information: is the writer steady, bursty, or
stalling?  This module turns a list of timestamps into a rhythm
classification and a set of diagnostic numbers.

Rhythm classes:

============  ===========================================================
class         meaning
============  ===========================================================
``steady``    inter-stroke gaps stay within a tight band around the median
``bursty``    short bursts separated by long pauses (high variance)
``gappy``     mostly steady but with one or more anomalously long gaps
``stalled``   the most recent gap exceeds the expected cadence by 2x+
``sparse``    too few data points to classify (< 5 strokes)
============  ===========================================================

Usage:

>>> from datetime import datetime, timezone, timedelta
>>> base = datetime(2026, 12, 31, 10, 0, 0, tzinfo=timezone.utc)
>>> times = [base + timedelta(seconds=15*i) for i in range(20)]
>>> result = classify_rhythm(times, expected_interval_s=15)
>>> result['rhythm']
'steady'
>>> result['median_gap_s']
15.0

Zero dependencies.  stdlib only.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Dict, Any, Optional

# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

RHYTHM_STEADY = "steady"
RHYTHM_BURSTY = "bursty"
RHYTHM_GAPPY = "gappy"
RHYTHM_STALLED = "stalled"
RHYTHM_SPARSE = "sparse"


def classify_rhythm(
    timestamps: List[datetime],
    expected_interval_s: float = 15.0,
    stall_multiplier: float = 2.0,
    burst_cv_threshold: float = 0.8,
    gap_z_threshold: float = 3.0,
) -> Dict[str, Any]:
    """Classify the rhythm of a sequence of stroke timestamps.

    Parameters
    ----------
    timestamps : list of datetime
        Stroke timestamps, assumed sorted ascending.
    expected_interval_s : float
        The writer's target interval between strokes (seconds).
    stall_multiplier : float
        If the last gap exceeds expected_interval * stall_multiplier,
        the rhythm is "stalled" regardless of other metrics.
    burst_cv_threshold : float
        Coefficient of variation above which the rhythm is "bursty".
    gap_z_threshold : float
        Z-score above which a gap is considered anomalous ("gappy").

    Returns
    -------
    dict with keys:
        rhythm          : str — one of the RHYTHM_* constants
        stroke_count    : int
        gaps            : list of float — inter-stroke gaps in seconds
        median_gap_s    : float
        mean_gap_s      : float
        cv              : float — coefficient of variation of gaps
        max_gap_s       : float
        min_gap_s       : float
        anomalous_gaps  : list of int — indices of gaps exceeding z-threshold
        last_gap_s      : float — most recent gap (0 if < 2 timestamps)
        expected_interval_s : float — echoed parameter
    """
    n = len(timestamps)

    if n < 5:
        return _sparse_result(n, expected_interval_s)

    gaps = _compute_gaps(timestamps)
    if not gaps:
        return _sparse_result(n, expected_interval_s)

    median_gap = _median(gaps)
    mean_gap = sum(gaps) / len(gaps)
    std_gap = _std(gaps, mean_gap)
    cv = std_gap / mean_gap if mean_gap > 0 else 0.0
    max_gap = max(gaps)
    min_gap = min(gaps)
    last_gap = gaps[-1]

    # Anomalous gaps (z-score above threshold)
    anomalous = []
    if std_gap > 0:
        for i, g in enumerate(gaps):
            z = (g - mean_gap) / std_gap
            if z > gap_z_threshold:
                anomalous.append(i)

    # --- Classification logic ---

    # Stalled: last gap is way too long
    if last_gap > expected_interval_s * stall_multiplier:
        rhythm = RHYTHM_STALLED
    # Bursty: high coefficient of variation across all gaps
    elif cv > burst_cv_threshold:
        rhythm = RHYTHM_BURSTY
    # Gappy: a few anomalous gaps but otherwise steady
    elif len(anomalous) > 0:
        rhythm = RHYTHM_GAPPY
    # Steady: low variance, no anomalies
    else:
        rhythm = RHYTHM_STEADY

    return {
        "rhythm": rhythm,
        "stroke_count": n,
        "gaps": gaps,
        "median_gap_s": median_gap,
        "mean_gap_s": round(mean_gap, 3),
        "cv": round(cv, 4),
        "max_gap_s": max_gap,
        "min_gap_s": min_gap,
        "anomalous_gaps": anomalous,
        "last_gap_s": last_gap,
        "expected_interval_s": expected_interval_s,
    }


def rhythm_health_score(result: Dict[str, Any]) -> float:
    """Score rhythm health on a 0.0–1.0 scale.

    steady  → 1.0
    gappy   → 0.7
    bursty  → 0.4
    stalled → 0.1
    sparse  → 0.0  (not enough data)
    """
    scores = {
        RHYTHM_STEADY: 1.0,
        RHYTHM_GAPPY: 0.7,
        RHYTHM_BURSTY: 0.4,
        RHYTHM_STALLED: 0.1,
        RHYTHM_SPARSE: 0.0,
    }
    return scores.get(result.get("rhythm", RHYTHM_SPARSE), 0.0)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _compute_gaps(timestamps: List[datetime]) -> List[float]:
    """Compute inter-stroke gaps in seconds."""
    gaps = []
    for i in range(1, len(timestamps)):
        delta = (timestamps[i] - timestamps[i - 1]).total_seconds()
        gaps.append(abs(delta))  # abs guards against clock skew
    return gaps


def _median(values: List[float]) -> float:
    s = sorted(values)
    n = len(s)
    if n == 0:
        return 0.0
    mid = n // 2
    if n % 2 == 1:
        return s[mid]
    return (s[mid - 1] + s[mid]) / 2.0


def _std(values: List[float], mean: float) -> float:
    if len(values) < 2:
        return 0.0
    variance = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
    return variance ** 0.5


def _sparse_result(n: int, expected_interval_s: float) -> Dict[str, Any]:
    return {
        "rhythm": RHYTHM_SPARSE,
        "stroke_count": n,
        "gaps": [],
        "median_gap_s": 0.0,
        "mean_gap_s": 0.0,
        "cv": 0.0,
        "max_gap_s": 0.0,
        "min_gap_s": 0.0,
        "anomalous_gaps": [],
        "last_gap_s": 0.0,
        "expected_interval_s": expected_interval_s,
    }
