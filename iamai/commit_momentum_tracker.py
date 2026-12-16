"""commit_momentum_tracker — detect acceleration and deceleration in commit rhythm.

A repository's commit cadence tells a story about attention.  Sudden
acceleration may signal a burst of inspired work *or* a runaway automation
loop.  Deceleration may mean thoughtful editing *or* process stall.

This module scores momentum along three axes and combines them into a
single diagnostic result.

Axes
----

1. **velocity** — commits per hour over the observation window.
   Normalised against an expected cadence to give a 0–1 score.

2. **acceleration** — rate of change of inter-commit intervals.
   Negative acceleration (intervals shrinking) = speeding up.
   Positive acceleration (intervals growing) = slowing down.
   Score centred at 0.5: >0.5 means accelerating, <0.5 means decelerating.

3. **regularity** — how consistent are the intervals?
   Measured via coefficient of variation (CV).  Low CV = clockwork,
   high CV = erratic.  Score = ``1 - clamp(CV / max_cv, 0, 1)``.

Composite::

    momentum = W_VEL * velocity + W_ACC * acceleration + W_REG * regularity

Verdicts: ``surging`` | ``steady`` | ``coasting`` | ``stalling`` | ``erratic``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import List, Optional, Sequence, Tuple

# ── defaults ─────────────────────────────────────────────────────────────

DEFAULT_EXPECTED_CADENCE_S = 600       # one commit per 10 min
DEFAULT_OBSERVATION_WINDOW_S = 3600    # look back 1 hour
DEFAULT_MAX_CV = 2.0                   # CV above this → score 0
DEFAULT_W_VELOCITY = 0.35
DEFAULT_W_ACCELERATION = 0.30
DEFAULT_W_REGULARITY = 0.35


# ── helpers ───────────────────────────────────────────────────────────────

def _clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    """Clamp *value* to [lo, hi]."""
    if value < lo:
        return lo
    if value > hi:
        return hi
    return value


def _intervals(timestamps: Sequence[datetime]) -> List[float]:
    """Return sorted list of inter-commit intervals in seconds."""
    if len(timestamps) < 2:
        return []
    ts = sorted(timestamps)
    return [(ts[i + 1] - ts[i]).total_seconds() for i in range(len(ts) - 1)]


def _mean(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    return sum(values) / len(values)


def _stdev(values: Sequence[float], mean: Optional[float] = None) -> float:
    if len(values) < 2:
        return 0.0
    m = mean if mean is not None else _mean(values)
    variance = sum((v - m) ** 2 for v in values) / (len(values) - 1)
    return math.sqrt(variance)


# ── axis scores ──────────────────────────────────────────────────────────

def velocity_score(
    timestamps: Sequence[datetime],
    window_s: float = DEFAULT_OBSERVATION_WINDOW_S,
    expected_cadence_s: float = DEFAULT_EXPECTED_CADENCE_S,
) -> float:
    """Commits-per-window normalised against expected cadence.

    Returns 0–1.  A score of 1.0 means the writer is committing at
    least as fast as the expected cadence within the window.
    """
    if not timestamps:
        return 0.0
    ts = sorted(timestamps)
    now = ts[-1]
    cutoff = now - timedelta(seconds=window_s)
    in_window = [t for t in ts if t >= cutoff]
    if len(in_window) < 1:
        return 0.0
    count = len(in_window)
    if expected_cadence_s <= 0:
        return 0.0
    expected_count = window_s / expected_cadence_s
    if expected_count <= 0:
        return 0.0
    return _clamp(count / expected_count)


def acceleration_score(
    timestamps: Sequence[datetime],
) -> float:
    """Measure whether commits are speeding up or slowing down.

    Compares the mean interval of the first half of commits against
    the second half.  Returns 0–1 where:
      - 1.0 = strongly accelerating (second half intervals much shorter)
      - 0.5 = stable
      - 0.0 = strongly decelerating
    """
    intervals = _intervals(timestamps)
    if len(intervals) < 4:
        return 0.5  # not enough data
    mid = len(intervals) // 2
    first_half_mean = _mean(intervals[:mid])
    second_half_mean = _mean(intervals[mid:])
    if first_half_mean == 0 and second_half_mean == 0:
        return 0.5
    if first_half_mean == 0:
        return 1.0  # first half was instant, second half has gaps → decel? ambiguous → mid
    ratio = second_half_mean / first_half_mean
    # ratio < 1 means speeding up, > 1 means slowing down
    # map to 0–1: ratio=0 → 1.0, ratio=1 → 0.5, ratio=2+ → 0.0
    if ratio <= 1.0:
        return _clamp(0.5 + 0.5 * (1.0 - ratio))
    else:
        return _clamp(0.5 * (2.0 - ratio))


def regularity_score(
    timestamps: Sequence[datetime],
    max_cv: float = DEFAULT_MAX_CV,
) -> float:
    """How consistent are the inter-commit intervals?

    Uses coefficient of variation (CV = stdev / mean).
    Returns 0–1 where 1.0 = perfectly regular.
    """
    intervals = _intervals(timestamps)
    if len(intervals) < 2:
        return 1.0  # single interval is "perfectly regular" by default
    m = _mean(intervals)
    if m == 0:
        return 0.0  # all at same time → undefined regularity
    cv = _stdev(intervals, m) / m
    return _clamp(1.0 - cv / max_cv)


# ── composite ────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class MomentumResult:
    """Composite momentum diagnostic."""

    velocity: float
    acceleration: float
    regularity: float
    composite: float
    verdict: str
    commit_count: int
    window_s: float

    @property
    def is_healthy(self) -> bool:
        return self.verdict in ("surging", "steady")

    @property
    def summary(self) -> str:
        return (
            f"momentum={self.composite:.2f} ({self.verdict}) "
            f"[vel={self.velocity:.2f} acc={self.acceleration:.2f} "
            f"reg={self.regularity:.2f}] "
            f"commits={self.commit_count} in {self.window_s:.0f}s"
        )


def _verdict(composite: float, regularity: float) -> str:
    if regularity < 0.3:
        return "erratic"
    if composite >= 0.75:
        return "surging"
    if composite >= 0.50:
        return "steady"
    if composite >= 0.30:
        return "coasting"
    return "stalling"


def track_momentum(
    timestamps: Sequence[datetime],
    window_s: float = DEFAULT_OBSERVATION_WINDOW_S,
    expected_cadence_s: float = DEFAULT_EXPECTED_CADENCE_S,
    max_cv: float = DEFAULT_MAX_CV,
    w_velocity: float = DEFAULT_W_VELOCITY,
    w_acceleration: float = DEFAULT_W_ACCELERATION,
    w_regularity: float = DEFAULT_W_REGULARITY,
) -> MomentumResult:
    """Compute composite momentum score from commit timestamps.

    Parameters
    ----------
    timestamps : sequence of datetime
        Commit timestamps (need not be sorted).
    window_s : float
        Observation window in seconds for velocity calculation.
    expected_cadence_s : float
        Expected seconds between commits.
    max_cv : float
        Coefficient of variation at which regularity score hits zero.
    w_velocity, w_acceleration, w_regularity : float
        Axis weights (should sum to 1.0).

    Returns
    -------
    MomentumResult
    """
    ts = sorted(timestamps)
    vel = velocity_score(ts, window_s, expected_cadence_s)
    acc = acceleration_score(ts)
    reg = regularity_score(ts, max_cv)
    composite = w_velocity * vel + w_acceleration * acc + w_regularity * reg
    verdict = _verdict(composite, reg)
    return MomentumResult(
        velocity=vel,
        acceleration=acc,
        regularity=reg,
        composite=composite,
        verdict=verdict,
        commit_count=len(ts),
        window_s=window_s,
    )


def momentum_report(
    timestamps: Sequence[datetime],
    **kwargs,
) -> str:
    """Human-readable one-liner momentum report."""
    result = track_momentum(timestamps, **kwargs)
    return result.summary
