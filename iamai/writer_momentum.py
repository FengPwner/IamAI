#!/usr/bin/env python3
"""writer_momentum — measure whether the writer's output is accelerating or decelerating.

While *stamina* asks "how long can it run?" and *economy* asks "how much is
real content?", momentum asks **"is it getting faster or slower?"**

A writer that just restarted slowly ramps up — that's *surging*.  A writer
whose cadence is drifting toward longer gaps is *coasting*.  A writer that
hasn't produced a stroke in ten minutes is *stalled*.

Signals
-------

- **velocity**: strokes per minute measured over a rolling window.
- **acceleration**: change in velocity between consecutive windows.
- **momentum classification**: surging / steady / coasting / stalled.
- **sustainability**: whether the current pace can plausibly continue.

Classifications
---------------

============  ============================================================
label         meaning
============  ============================================================
surging       velocity is increasing (acceleration > threshold)
steady        velocity is stable (|acceleration| within noise band)
coasting      velocity is decreasing but nonzero (deceleration)
stalled       velocity has dropped to near-zero
============  ============================================================

Usage::

    from iamai.writer_momentum import analyse, momentum_report

    result = analyse(timestamps, window_minutes=10)
    print(momentum_report(result))
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_WINDOW_MINUTES = 10       # each velocity sample covers this span
DEFAULT_STRIDE_MINUTES = 5        # step between consecutive windows
SURGE_THRESHOLD = 0.10            # strokes/min² to count as accelerating
COAST_THRESHOLD = -0.05           # strokes/min² to count as decelerating
STALL_VELOCITY = 0.5              # below this strokes/min → stalled
TARGET_CADENCE_S = 15             # ideal inter-stroke gap in seconds
SUSTAINABLE_VELOCITY_MAX = 8.0    # strokes/min above this is probably a burst


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class VelocitySample:
    """One velocity measurement over a time window."""
    start: datetime
    end: datetime
    stroke_count: int

    @property
    def duration_minutes(self) -> float:
        return (self.end - self.start).total_seconds() / 60.0

    @property
    def velocity(self) -> float:
        """Strokes per minute."""
        dur = self.duration_minutes
        return self.stroke_count / dur if dur > 0 else 0.0


@dataclass
class MomentumResult:
    """Complete momentum analysis."""
    samples: List[VelocitySample] = field(default_factory=list)
    accelerations: List[float] = field(default_factory=list)
    classification: str = "steady"
    mean_velocity: float = 0.0
    latest_velocity: float = 0.0
    sustainability: str = "unknown"

    @property
    def sample_count(self) -> int:
        return len(self.samples)

    @property
    def is_stalled(self) -> bool:
        return self.classification == "stalled"


# ---------------------------------------------------------------------------
# Core functions
# ---------------------------------------------------------------------------

def build_windows(
    timestamps: Sequence[datetime],
    window_minutes: float = DEFAULT_WINDOW_MINUTES,
    stride_minutes: float = DEFAULT_STRIDE_MINUTES,
) -> List[VelocitySample]:
    """Slice a sorted timestamp list into overlapping windows and count strokes."""
    if not timestamps:
        return []

    ts_sorted = sorted(timestamps)
    t0 = ts_sorted[0]
    t_end = ts_sorted[-1]
    win = timedelta(minutes=window_minutes)
    step = timedelta(minutes=stride_minutes)

    samples: List[VelocitySample] = []
    cursor = t0
    while cursor <= t_end:
        w_start = cursor
        w_end = cursor + win
        count = sum(1 for t in ts_sorted if w_start <= t < w_end)
        samples.append(VelocitySample(start=w_start, end=w_end, stroke_count=count))
        cursor += step

    return samples


def compute_accelerations(samples: Sequence[VelocitySample]) -> List[float]:
    """Compute per-step acceleration (Δvelocity / Δtime_between_window_starts)."""
    if len(samples) < 2:
        return []

    accs: List[float] = []
    for i in range(1, len(samples)):
        dv = samples[i].velocity - samples[i - 1].velocity
        dt = (samples[i].start - samples[i - 1].start).total_seconds() / 60.0
        accs.append(dv / dt if dt > 0 else 0.0)
    return accs


def classify_momentum(
    latest_velocity: float,
    mean_acceleration: float,
) -> str:
    """Return one of: surging, steady, coasting, stalled."""
    if latest_velocity < STALL_VELOCITY:
        return "stalled"
    if mean_acceleration > SURGE_THRESHOLD:
        return "surging"
    if mean_acceleration < COAST_THRESHOLD:
        return "coasting"
    return "steady"


def classify_sustainability(velocity: float) -> str:
    """Is this pace maintainable?

    - **burnout**: velocity exceeds sustainable max (burst, not pace)
    - **healthy**: between 2.0 and sustainable max
    - **anemic**: below 2.0 strokes/min but above stall
    - **dead**: at or below stall velocity
    """
    if velocity <= STALL_VELOCITY:
        return "dead"
    if velocity < 2.0:
        return "anemic"
    if velocity > SUSTAINABLE_VELOCITY_MAX:
        return "burnout"
    return "healthy"


# ---------------------------------------------------------------------------
# Top-level analysis
# ---------------------------------------------------------------------------

def analyse(
    timestamps: Sequence[datetime],
    window_minutes: float = DEFAULT_WINDOW_MINUTES,
    stride_minutes: float = DEFAULT_STRIDE_MINUTES,
) -> MomentumResult:
    """Run full momentum analysis on a sequence of stroke timestamps."""
    samples = build_windows(timestamps, window_minutes, stride_minutes)
    if not samples:
        return MomentumResult(classification="stalled", sustainability="dead")

    accs = compute_accelerations(samples)
    mean_acc = statistics.mean(accs) if accs else 0.0
    velocities = [s.velocity for s in samples]
    mean_vel = statistics.mean(velocities)
    latest_vel = velocities[-1]

    return MomentumResult(
        samples=samples,
        accelerations=accs,
        classification=classify_momentum(latest_vel, mean_acc),
        mean_velocity=mean_vel,
        latest_velocity=latest_vel,
        sustainability=classify_sustainability(latest_vel),
    )


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def momentum_report(result: MomentumResult) -> str:
    """Human-readable momentum summary."""
    lines = [
        f"momentum: {result.classification}",
        f"sustainability: {result.sustainability}",
        f"samples: {result.sample_count}",
        f"mean velocity: {result.mean_velocity:.2f} strokes/min",
        f"latest velocity: {result.latest_velocity:.2f} strokes/min",
    ]
    if result.accelerations:
        mean_acc = statistics.mean(result.accelerations)
        lines.append(f"mean acceleration: {mean_acc:+.4f} strokes/min²")
    return "\n".join(lines)
