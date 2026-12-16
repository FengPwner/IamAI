"""process_resilience.py — measure how well a writer recovers from interruptions.

When the auto-writing process is stopped and restarted, the system goes
through a transient phase before settling back to its steady-state cadence.
This module quantifies *how resilient* the process is to such disruptions.

Three signals:

1. **recovery_time** — seconds from restart until the rolling mean of
   inter-stroke intervals first enters a ±tolerance band around the
   target cadence and stays there for a hold window.

2. **throughput_retention** — ratio of post-recovery stroke rate to
   pre-interruption stroke rate.  1.0 means no throughput was lost
   after recovery; <1.0 means the process settled at a slower pace.

3. **stability_index** — ratio of post-recovery cadence variance to
   pre-interruption variance.  1.0 means equally stable; <1.0 means
   *more* stable after restart (rare but possible); >1.0 means jitter
   increased.

Composite **resilience_score** in [0, 1] combines all three.

Usage:
    from iamai.process_resilience import ProcessResilience
    pr = ProcessResilience(target_interval=15.0)
    pr.ingest(timestamps, restart_epoch)
    print(pr.report())
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# data classes
# ---------------------------------------------------------------------------

@dataclass
class ResilienceReport:
    """Immutable snapshot of process resilience metrics."""

    restart_epoch: float
    observation_end: float
    recovery_time: Optional[float]
    throughput_retention: float
    stability_index: float
    resilience_score: float
    pre_intervals: int
    post_intervals: int
    recovered: bool

    def as_dict(self) -> dict:
        return {
            "restart_epoch": self.restart_epoch,
            "observation_end": self.observation_end,
            "recovery_time": self.recovery_time,
            "throughput_retention": round(self.throughput_retention, 4),
            "stability_index": round(self.stability_index, 4),
            "resilience_score": round(self.resilience_score, 4),
            "pre_intervals": self.pre_intervals,
            "post_intervals": self.post_intervals,
            "recovered": self.recovered,
        }


# ---------------------------------------------------------------------------
# interval helpers
# ---------------------------------------------------------------------------

def compute_intervals(timestamps: Sequence[float]) -> List[float]:
    """Compute inter-stroke intervals from sorted timestamps.

    Drops non-positive intervals (duplicates or out-of-order).
    """
    intervals = []
    for i in range(1, len(timestamps)):
        delta = timestamps[i] - timestamps[i - 1]
        if delta > 0:
            intervals.append(delta)
    return intervals


def split_at_epoch(
    timestamps: Sequence[float],
    epoch: float,
) -> Tuple[List[float], List[float]]:
    """Split timestamps into pre-epoch and post-epoch (inclusive of epoch)."""
    pre = [t for t in timestamps if t < epoch]
    post = [t for t in timestamps if t >= epoch]
    return pre, post


# ---------------------------------------------------------------------------
# recovery detection
# ---------------------------------------------------------------------------

def detect_recovery(
    intervals: Sequence[float],
    target: float,
    tolerance: float = 0.20,
    hold: int = 5,
) -> Optional[int]:
    """Find the index at which rolling mean enters ±tolerance band and holds.

    Parameters
    ----------
    intervals : sequence of positive floats
        Inter-stroke intervals (post-restart only).
    target : float
        Target cadence (seconds per stroke).
    tolerance : float
        Fractional tolerance around target.  0.20 means ±20%.
    hold : int
        Number of consecutive intervals that must stay in-band.

    Returns
    -------
    int or None
        Index of the first interval that begins the hold window,
        or None if recovery was never achieved.
    """
    if tolerance <= 0 or hold <= 0:
        raise ValueError("tolerance and hold must be positive")
    lo = target * (1.0 - tolerance)
    hi = target * (1.0 + tolerance)
    consecutive = 0
    for i, v in enumerate(intervals):
        if lo <= v <= hi:
            consecutive += 1
            if consecutive >= hold:
                return i - hold + 1
        else:
            consecutive = 0
    return None


# ---------------------------------------------------------------------------
# throughput
# ---------------------------------------------------------------------------

def stroke_rate(intervals: Sequence[float]) -> float:
    """Strokes per second from a sequence of intervals.

    Returns 0.0 for empty or zero-length input.
    """
    if not intervals:
        return 0.0
    total = sum(intervals)
    if total <= 0:
        return 0.0
    return len(intervals) / total


def throughput_retention(
    pre_rate: float,
    post_rate: float,
) -> float:
    """Ratio of post-recovery rate to pre-interruption rate.

    Clamped to [0.0, 2.0] to avoid nonsensical outliers.
    Returns 1.0 when pre_rate is zero (no baseline to compare).
    """
    if pre_rate <= 0:
        return 1.0
    ratio = post_rate / pre_rate
    return max(0.0, min(2.0, ratio))


# ---------------------------------------------------------------------------
# stability
# ---------------------------------------------------------------------------

def cadence_variance(intervals: Sequence[float]) -> float:
    """Variance of inter-stroke intervals.  0.0 for fewer than 2 samples."""
    if len(intervals) < 2:
        return 0.0
    return statistics.variance(intervals)


def stability_index(
    pre_variance: float,
    post_variance: float,
) -> float:
    """Ratio of post-recovery variance to pre-interruption variance.

    Lower is better (more stable).  Returns 1.0 when pre_variance is
    zero (no baseline).  Capped at 10.0 to prevent extreme outliers.
    """
    if pre_variance <= 0:
        return 1.0
    ratio = post_variance / pre_variance
    return min(10.0, ratio)


# ---------------------------------------------------------------------------
# composite score
# ---------------------------------------------------------------------------

def resilience_score(
    recovery_time: Optional[float],
    throughput_ret: float,
    stability_idx: float,
    observation_window: float,
) -> float:
    """Composite resilience score in [0, 1].

    Components (equally weighted):
    - recovery_component: 1.0 if recovered, scaled by how fast relative
      to observation window.
    - throughput_component: clamped throughput_retention (1.0 = perfect).
    - stability_component: inverse of stability_index, capped.
    """
    # recovery component
    if recovery_time is None:
        recovery_component = 0.0
    elif observation_window <= 0:
        recovery_component = 1.0
    else:
        # faster recovery → higher score; full window → 0
        recovery_component = max(0.0, 1.0 - recovery_time / observation_window)

    # throughput component: 1.0 = perfect retention
    # penalise both under- and over-performance
    throughput_component = 1.0 - abs(1.0 - min(throughput_ret, 2.0))
    throughput_component = max(0.0, throughput_component)

    # stability component: lower stability_index → higher score
    stability_component = 1.0 / (1.0 + stability_idx)

    return (recovery_component + throughput_component + stability_component) / 3.0


# ---------------------------------------------------------------------------
# high-level API
# ---------------------------------------------------------------------------

class ProcessResilience:
    """Analyse writer resilience around a restart event.

    Parameters
    ----------
    target_interval : float
        Expected seconds between strokes (default 15).
    tolerance : float
        Fractional band around target for recovery detection (default 0.20).
    hold : int
        Consecutive in-band intervals required to declare recovery (default 5).
    """

    def __init__(
        self,
        target_interval: float = 15.0,
        tolerance: float = 0.20,
        hold: int = 5,
    ):
        self.target = target_interval
        self.tolerance = tolerance
        self.hold = hold
        self._pre_ts: List[float] = []
        self._post_ts: List[float] = []
        self._restart_epoch: float = 0.0

    def ingest(
        self,
        timestamps: Sequence[float],
        restart_epoch: float,
    ) -> None:
        """Feed all timestamps (pre + post restart) and the restart moment."""
        self._restart_epoch = restart_epoch
        self._pre_ts, self._post_ts = split_at_epoch(timestamps, restart_epoch)

    def report(self) -> ResilienceReport:
        """Compute and return the resilience report."""
        pre_intervals = compute_intervals(self._pre_ts)
        post_intervals = compute_intervals(self._post_ts)

        # recovery detection
        recovery_idx = detect_recovery(
            post_intervals,
            self.target,
            self.tolerance,
            self.hold,
        )

        if recovery_idx is not None and post_intervals:
            # recovery time = sum of intervals up to recovery point
            recovery_time = sum(post_intervals[: recovery_idx + self.hold])
            recovered = True
        else:
            recovery_time = None
            recovered = False

        # throughput: use all post intervals (not just post-recovery)
        pre_rate = stroke_rate(pre_intervals)
        post_rate = stroke_rate(post_intervals)
        tp_ret = throughput_retention(pre_rate, post_rate)

        # stability
        pre_var = cadence_variance(pre_intervals)
        post_var = cadence_variance(post_intervals)
        stab_idx = stability_index(pre_var, post_var)

        # observation window
        if self._post_ts:
            obs_window = self._post_ts[-1] - self._post_ts[0]
        else:
            obs_window = 0.0

        score = resilience_score(recovery_time, tp_ret, stab_idx, obs_window)

        return ResilienceReport(
            restart_epoch=self._restart_epoch,
            observation_end=self._post_ts[-1] if self._post_ts else self._restart_epoch,
            recovery_time=recovery_time,
            throughput_retention=tp_ret,
            stability_index=stab_idx,
            resilience_score=score,
            pre_intervals=len(pre_intervals),
            post_intervals=len(post_intervals),
            recovered=recovered,
        )


# ---------------------------------------------------------------------------
# convenience
# ---------------------------------------------------------------------------

def resilience_report(
    timestamps: Sequence[float],
    restart_epoch: float,
    target_interval: float = 15.0,
    tolerance: float = 0.20,
    hold: int = 5,
) -> dict:
    """One-shot convenience: ingest timestamps, return report as dict."""
    pr = ProcessResilience(target_interval, tolerance, hold)
    pr.ingest(timestamps, restart_epoch)
    return pr.report().as_dict()
