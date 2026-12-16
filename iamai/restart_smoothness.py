"""restart_smoothness.py — score how cleanly a process restart settles.

After a restart the writer goes through a warm-up phase where stroke
cadence is irregular.  This module measures *how quickly* and *how
smoothly* the process transitions from post-restart jitter to its
steady-state rhythm.

Three signals:

1. **settle_time** — seconds from restart until the rolling coefficient
   of variation (CV) of inter-stroke intervals first drops below a
   threshold and stays there for a hold window.

2. **overshoot_ratio** — fraction of post-settle intervals that are
   more than 2× the target cadence.  A clean restart has zero overshoot.

3. **smoothness_score** — composite metric in [0, 1].  1 means the
   restart was invisible (no warm-up needed); 0 means the process
   never settled within the observation window.

Usage:
    from iamai.restart_smoothness import RestartSmoothness
    rs = RestartSmoothness(target_interval=600)  # 10-minute cadence
    rs.ingest(timestamps)
    print(rs.report())
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple


@dataclass
class SmoothnessReport:
    """Immutable snapshot of restart smoothness metrics."""

    restart_epoch: float
    observation_end: float
    settle_time: Optional[float]
    overshoot_ratio: float
    smoothness_score: float
    intervals_analysed: int
    cv_at_end: float
    settled: bool

    def as_dict(self) -> dict:
        return {
            "restart_epoch": self.restart_epoch,
            "observation_end": self.observation_end,
            "settle_time_s": self.settle_time,
            "overshoot_ratio": round(self.overshoot_ratio, 4),
            "smoothness_score": round(self.smoothness_score, 4),
            "intervals_analysed": self.intervals_analysed,
            "cv_at_end": round(self.cv_at_end, 4),
            "settled": self.settled,
        }


class RestartSmoothness:
    """Analyse post-restart cadence settling behaviour.

    Parameters
    ----------
    target_interval : float
        Expected seconds between strokes (e.g. 600 for 10-minute cadence).
    cv_threshold : float
        Rolling CV below which the process is considered "settled".
    hold_count : int
        Number of consecutive intervals that must stay below cv_threshold
        to confirm settling (prevents false positives from one lucky gap).
    overshoot_factor : float
        Multiples of target_interval above which an interval is "overshoot".
    """

    def __init__(
        self,
        target_interval: float = 600.0,
        cv_threshold: float = 0.25,
        hold_count: int = 3,
        overshoot_factor: float = 2.0,
    ):
        if target_interval <= 0:
            raise ValueError("target_interval must be positive")
        self.target_interval = target_interval
        self.cv_threshold = cv_threshold
        self.hold_count = hold_count
        self.overshoot_factor = overshoot_factor
        self._timestamps: List[float] = []
        self._restart_epoch: Optional[float] = None

    # ------------------------------------------------------------------
    # data ingestion
    # ------------------------------------------------------------------

    def set_restart(self, epoch: float) -> None:
        """Mark the restart point.  All ingested timestamps should be >= epoch."""
        self._restart_epoch = epoch

    def ingest(self, timestamps: Sequence[float]) -> None:
        """Add post-restart stroke timestamps (sorted ascending)."""
        self._timestamps.extend(sorted(timestamps))

    # ------------------------------------------------------------------
    # core analysis
    # ------------------------------------------------------------------

    def _intervals(self) -> List[float]:
        ts = sorted(self._timestamps)
        if len(ts) < 2:
            return []
        return [ts[i + 1] - ts[i] for i in range(len(ts) - 1)]

    def _rolling_cv(self, intervals: List[float], window: int = 5) -> List[float]:
        """Rolling coefficient of variation over *window* intervals."""
        if len(intervals) < window:
            return []
        cvs = []
        for i in range(len(intervals) - window + 1):
            chunk = intervals[i : i + window]
            mean = statistics.mean(chunk)
            if mean == 0:
                cvs.append(0.0)
            else:
                cvs.append(statistics.stdev(chunk) / mean)
        return cvs

    def _find_settle_index(self, cvs: List[float]) -> Optional[int]:
        """Return index (into cvs) where CV first stays below threshold for hold_count."""
        if len(cvs) < self.hold_count:
            return None
        consecutive = 0
        for i, cv in enumerate(cvs):
            if cv < self.cv_threshold:
                consecutive += 1
                if consecutive >= self.hold_count:
                    return i - self.hold_count + 1
            else:
                consecutive = 0
        return None

    # ------------------------------------------------------------------
    # reporting
    # ------------------------------------------------------------------

    def report(self) -> SmoothnessReport:
        if not self._timestamps or self._restart_epoch is None:
            raise ValueError("need restart epoch and at least one timestamp")

        ts = sorted(self._timestamps)
        intervals = self._intervals()

        if not intervals:
            return SmoothnessReport(
                restart_epoch=self._restart_epoch,
                observation_end=ts[-1] if ts else self._restart_epoch,
                settle_time=None,
                overshoot_ratio=0.0,
                smoothness_score=0.0,
                intervals_analysed=0,
                cv_at_end=0.0,
                settled=False,
            )

        cvs = self._rolling_cv(intervals)
        settle_idx = self._find_settle_index(cvs)

        # settle_time: seconds from restart to the window that first settled
        if settle_idx is not None:
            # The CV window starts at interval index settle_idx
            # which corresponds to timestamp index settle_idx + 1
            # (interval[i] = ts[i+1] - ts[i])
            # We need a full rolling window, so the settle point is at
            # ts[settle_idx + window_size - 1 + 1]... let's simplify:
            window = min(5, len(intervals))
            settle_ts_idx = settle_idx + window  # 0-based into ts
            if settle_ts_idx < len(ts):
                settle_time = ts[settle_ts_idx] - self._restart_epoch
            else:
                settle_time = ts[-1] - self._restart_epoch
            settled = True
        else:
            settle_time = None
            settled = False

        # overshoot: fraction of intervals > overshoot_factor * target
        overshoot_threshold = self.overshoot_factor * self.target_interval
        overshoots = sum(1 for iv in intervals if iv > overshoot_threshold)
        overshoot_ratio = overshoots / len(intervals) if intervals else 0.0

        # end CV
        cv_at_end = cvs[-1] if cvs else 0.0

        # smoothness score: composite
        # Components:
        #   - settle component: lower settle_time is better (normalised by observation span)
        #   - overshoot component: lower overshoot_ratio is better
        #   - end-stability: lower cv_at_end is better
        observation_span = ts[-1] - self._restart_epoch if len(ts) > 1 else 1.0

        if settled and observation_span > 0:
            settle_frac = min(settle_time / observation_span, 1.0) if settle_time else 1.0
        else:
            settle_frac = 1.0  # never settled = worst

        settle_component = 1.0 - settle_frac
        overshoot_component = 1.0 - overshoot_ratio
        stability_component = max(0.0, 1.0 - cv_at_end)

        smoothness_score = (
            0.4 * settle_component
            + 0.3 * overshoot_component
            + 0.3 * stability_component
        )
        smoothness_score = max(0.0, min(1.0, smoothness_score))

        return SmoothnessReport(
            restart_epoch=self._restart_epoch,
            observation_end=ts[-1],
            settle_time=settle_time,
            overshoot_ratio=overshoot_ratio,
            smoothness_score=smoothness_score,
            intervals_analysed=len(intervals),
            cv_at_end=cv_at_end,
            settled=settled,
        )
