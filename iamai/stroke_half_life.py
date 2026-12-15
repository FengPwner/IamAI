#!/usr/bin/env python3
"""stroke_half_life — measure how long a stroke's ideas survive.

Every stroke introduces concepts: words, phrases, structural patterns.
Some of those concepts propagate — later strokes echo them, extend them,
argue with them.  Others die on arrival, never referenced again.

This module answers one question: **what is the half-life of an idea
in this repository?**

Concept propagation
-------------------

For each stroke, we extract its meaningful token set.  For every
subsequent stroke, we measure the fraction of original tokens that
still appear.  The "concept signal" at distance *d* is the average
token-survival rate across all strokes at that distance.

The **half-life** is the distance at which the signal drops below 50%
of its initial value.  A long half-life means ideas persist; a short
one means the writer forgets quickly.

Half-life classes
-----------------

==============  =========================================================
class           meaning
==============  =========================================================
persistent      half-life ≥ 8 — ideas echo for many strokes
resonant        5 ≤ half-life < 8 — moderate concept carry
transient       3 ≤ half-life < 5 — ideas fade within a few strokes
ephemeral       half-life < 3 — most concepts die on arrival
==============  =========================================================

Public API
----------
- ``StrokeSample`` — data class for one stroke
- ``compute_half_life(strokes) -> HalfLifeResult``
- ``classify_half_life(hl) -> str``
- ``half_life_report(result) -> str``

Usage::

    from iamai.stroke_half_life import StrokeSample, compute_half_life

    strokes = [
        StrokeSample(sid=1, text="restart cost is invisible"),
        StrokeSample(sid=2, text="the cost of restarting is hidden"),
        StrokeSample(sid=3, text="invisible cost compounds quietly"),
        StrokeSample(sid=4, text="overhead ratios normalize over time"),
    ]
    r = compute_half_life(strokes)
    print(r.half_life_class)  # "resonant" or "persistent"
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Set


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

_STOP_WORDS = frozenset({
    "a", "an", "the", "and", "or", "but", "in", "on", "at", "to", "for",
    "of", "with", "by", "from", "is", "it", "as", "be", "was", "are",
    "this", "that", "not", "no", "do", "so", "if", "up",
})


@dataclass
class StrokeSample:
    """Minimal stroke metadata for half-life analysis."""

    sid: int
    text: str


@dataclass
class HalfLifeResult:
    """Outcome of a half-life analysis window."""

    half_life: float = 0.0
    half_life_class: str = "ephemeral"
    initial_signal: float = 0.0
    decay_curve: List[float] = field(default_factory=list)
    stroke_count: int = 0
    max_distance: int = 0


# ---------------------------------------------------------------------------
# Token extraction
# ---------------------------------------------------------------------------


def _meaningful_tokens(text: str) -> Set[str]:
    """Extract meaningful lowercase tokens from stroke text."""
    tokens = set(re.findall(r"[a-z][a-z0-9_\-]+", text.lower()))
    return tokens - _STOP_WORDS


# ---------------------------------------------------------------------------
# Signal computation
# ---------------------------------------------------------------------------


def _token_survival_at(
    strokes: Sequence[StrokeSample], distance: int
) -> float:
    """Measure average token-survival rate at a given distance.

    For each stroke *i*, compute the fraction of its meaningful tokens
    that also appear in stroke *i + distance*.  Average over all valid
    pairs.  Returns 0.0 if no pairs exist at this distance.
    """
    if distance <= 0 or distance >= len(strokes):
        return 0.0

    survival_rates: List[float] = []
    for i in range(len(strokes) - distance):
        tokens_a = _meaningful_tokens(strokes[i].text)
        tokens_b = _meaningful_tokens(strokes[i + distance].text)
        if not tokens_a:
            continue
        overlap = len(tokens_a & tokens_b)
        survival_rates.append(overlap / len(tokens_a))

    if not survival_rates:
        return 0.0
    return sum(survival_rates) / len(survival_rates)


def _build_decay_curve(
    strokes: Sequence[StrokeSample], max_distance: int
) -> List[float]:
    """Build the concept-decay curve from distance 0 to max_distance."""
    curve: List[float] = []
    for d in range(max_distance + 1):
        if d == 0:
            curve.append(1.0)  # full signal at distance 0
        else:
            curve.append(_token_survival_at(strokes, d))
    return curve


def _estimate_half_life(curve: List[float]) -> float:
    """Estimate the distance at which signal drops below 50%.

    Uses linear interpolation between the first pair of consecutive
    points that bracket the 0.5 threshold.  If the signal never drops
    below 0.5, returns the length of the curve (maximum measurable).
    If the signal starts below 0.5 at distance 1, returns 0.5.
    """
    if len(curve) < 2:
        return 0.0

    threshold = 0.5

    for i in range(1, len(curve)):
        if curve[i] < threshold:
            # interpolate between i-1 and i
            above = curve[i - 1]
            below = curve[i]
            if above == below:
                return float(i)
            fraction = (above - threshold) / (above - below)
            return (i - 1) + fraction

    # never dropped below 50%
    return float(len(curve) - 1)


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

_THRESHOLDS = [
    (8.0, "persistent"),
    (5.0, "resonant"),
    (3.0, "transient"),
    (0.0, "ephemeral"),
]


def classify_half_life(hl: float) -> str:
    """Map a half-life value to a class label."""
    for threshold, label in _THRESHOLDS:
        if hl >= threshold:
            return label
    return "ephemeral"


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


def compute_half_life(
    strokes: Sequence[StrokeSample], max_distance: Optional[int] = None
) -> HalfLifeResult:
    """Analyse concept half-life across a window of strokes.

    Parameters
    ----------
    strokes:
        Ordered sequence of StrokeSample objects (oldest first).
    max_distance:
        Maximum distance to measure.  Defaults to min(len(strokes)-1, 20).

    Returns
    -------
    HalfLifeResult with half-life, class, decay curve, and stats.
    """
    if len(strokes) < 2:
        return HalfLifeResult(stroke_count=len(strokes))

    if max_distance is None:
        max_distance = min(len(strokes) - 1, 20)
    max_distance = min(max_distance, len(strokes) - 1)

    curve = _build_decay_curve(strokes, max_distance)
    hl = _estimate_half_life(curve)
    label = classify_half_life(hl)
    initial = curve[1] if len(curve) > 1 else 0.0

    return HalfLifeResult(
        half_life=round(hl, 2),
        half_life_class=label,
        initial_signal=round(initial, 4),
        decay_curve=[round(v, 4) for v in curve],
        stroke_count=len(strokes),
        max_distance=max_distance,
    )


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


def half_life_report(result: HalfLifeResult) -> str:
    """Human-readable summary of a half-life analysis."""
    if result.stroke_count < 2:
        return "Insufficient stroke data for half-life analysis."

    lines = [
        f"Half-life: {result.half_life_class} "
        f"(hl={result.half_life:.1f} strokes)",
        f"  strokes analysed  : {result.stroke_count}",
        f"  initial signal    : {result.initial_signal:.2f}",
        f"  max distance      : {result.max_distance}",
    ]
    if result.decay_curve:
        recent = result.decay_curve[:6]
        lines.append(
            f"  decay curve (first 6): "
            f"{', '.join(f'{v:.2f}' for v in recent)}"
        )
    return "\n".join(lines)
