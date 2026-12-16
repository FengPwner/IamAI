"""cadence_settling_detector — classify post-restart cadence as settling or settled.

After a writer restart, the first few strokes often arrive with irregular timing:
longer gaps while the process initialises, then a burst of catch-up activity,
then a gradual convergence toward the target cadence.  This module provides a
lightweight classifier that looks at the last *N* inter-stroke intervals and
decides whether the writer is still **settling** or has reached **settled**
steady-state.

The classifier is intentionally simple — no ML, no heavy dependencies.  It
computes two statistics from the interval window:

1. **coefficient of variation** (CV) — standard deviation / mean.  High CV
   means irregular timing (still settling).
2. **mean ratio** — observed mean interval / target interval.  Far from 1.0
   means the writer is running too fast (catch-up burst) or too slow (still
   warming up).

Both metrics are combined into a single ``SettlingReport`` with a verdict.

Usage::

    from iamai.cadence_settling_detector import classify

    intervals = [45.2, 30.1, 18.5, 16.0, 15.3, 15.1, 14.9, 15.0]
    report = classify(intervals, target=15.0)
    print(report.verdict)   # "settled"
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence


# ---------------------------------------------------------------------------
# Verdicts
# ---------------------------------------------------------------------------

SETTLING = "settling"
SETTLED = "settled"
INSUFFICIENT_DATA = "insufficient_data"


# ---------------------------------------------------------------------------
# Data class
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SettlingReport:
    """Result of a cadence-settling classification.

    Attributes:
        verdict:          One of SETTLING, SETTLED, or INSUFFICIENT_DATA.
        cv:               Coefficient of variation of the interval window.
        mean_ratio:       Observed mean / target interval.
        mean_interval:    Arithmetic mean of the intervals.
        n:                Number of intervals analysed.
        settling_score:   0.0 (fully settled) to 1.0 (fully settling).
    """

    verdict: str
    cv: float
    mean_ratio: float
    mean_interval: float
    n: int
    settling_score: float

    @property
    def is_settled(self) -> bool:
        return self.verdict == SETTLED

    @property
    def is_settling(self) -> bool:
        return self.verdict == SETTLING


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _mean(xs: Sequence[float]) -> float:
    if not xs:
        return 0.0
    return sum(xs) / len(xs)


def _stdev(xs: Sequence[float], mean: float) -> float:
    if len(xs) < 2:
        return 0.0
    variance = sum((x - mean) ** 2 for x in xs) / (len(xs) - 1)
    return math.sqrt(variance)


def _settling_score(cv: float, mean_ratio: float) -> float:
    """Combine CV and mean-ratio deviation into a 0-1 score.

    - CV contribution:  sigmoid-like mapping; CV > 0.5 → near 1, CV < 0.1 → near 0.
    - Ratio contribution: |mean_ratio - 1.0|, capped at 1.0.
    - Final score:      max of the two (worst-case wins).
    """
    # CV score: smooth mapping, 0.3 CV ≈ 0.5 score
    cv_score = cv / (cv + 0.3) if cv > 0 else 0.0
    # Ratio score: distance from 1.0
    ratio_score = min(abs(mean_ratio - 1.0), 1.0)
    return max(cv_score, ratio_score)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

# Thresholds (can be overridden via parameters)
_DEFAULT_MIN_INTERVALS = 4
_DEFAULT_CV_SETTLING = 0.35  # above this → settling
_DEFAULT_CV_SETTLED = 0.15   # below this → settled (if ratio also OK)
_DEFAULT_RATIO_TOLERANCE = 0.25  # |mean_ratio - 1| must be ≤ this for settled


def classify(
    intervals: Sequence[float],
    target: float = 15.0,
    *,
    min_intervals: int = _DEFAULT_MIN_INTERVALS,
    cv_settling: float = _DEFAULT_CV_SETTLING,
    cv_settled: float = _DEFAULT_CV_SETTLED,
    ratio_tolerance: float = _DEFAULT_RATIO_TOLERANCE,
) -> SettlingReport:
    """Classify post-restart cadence as settling or settled.

    Args:
        intervals:        Inter-stroke intervals in seconds (most recent last).
        target:           Expected cadence in seconds.
        min_intervals:    Minimum data points required for classification.
        cv_settling:      CV above this → verdict is SETTLING.
        cv_settled:       CV below this (and ratio OK) → verdict is SETTLED.
        ratio_tolerance:  How far mean_ratio can deviate from 1.0 for SETTLED.

    Returns:
        SettlingReport with verdict and diagnostics.
    """
    if len(intervals) < min_intervals:
        return SettlingReport(
            verdict=INSUFFICIENT_DATA,
            cv=0.0,
            mean_ratio=0.0,
            mean_interval=0.0,
            n=len(intervals),
            settling_score=1.0,
        )

    m = _mean(intervals)
    s = _stdev(intervals, m)
    cv = s / m if m > 0 else 0.0
    mean_ratio = m / target if target > 0 else 0.0

    score = _settling_score(cv, mean_ratio)

    # Verdict logic
    ratio_ok = abs(mean_ratio - 1.0) <= ratio_tolerance
    if cv <= cv_settled and ratio_ok:
        verdict = SETTLED
    elif cv >= cv_settling or not ratio_ok:
        verdict = SETTLING
    else:
        # In the grey zone — lean toward settling if ratio is off
        verdict = SETTLING if not ratio_ok else SETTLED

    return SettlingReport(
        verdict=verdict,
        cv=round(cv, 4),
        mean_ratio=round(mean_ratio, 4),
        mean_interval=round(m, 2),
        n=len(intervals),
        settling_score=round(score, 4),
    )


def intervals_from_timestamps(timestamps: Sequence[float]) -> list[float]:
    """Convert a sequence of epoch timestamps to inter-event intervals.

    Args:
        timestamps:  Monotonically increasing epoch seconds.

    Returns:
        List of intervals (length = len(timestamps) - 1).
    """
    return [
        timestamps[i + 1] - timestamps[i]
        for i in range(len(timestamps) - 1)
    ]
