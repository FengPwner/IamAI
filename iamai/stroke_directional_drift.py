"""stroke_directional_drift — detect directional trends in the writing stream.

While cadence modules measure *timing* and dedup modules measure *repetition*,
this module measures *direction*: is the writing stream intensifying (longer
strokes, richer vocabulary, deeper revision) or fading (shorter strokes,
simpler words, surface-level edits)?

The directional signal is a leading indicator — it shifts before cadence
degrades or stalls appear.  A sustained "fading" trend means the writer is
running out of steam even though it hasn't stalled yet.

Key concepts
~~~~~~~~~~~~

- **attribute delta**: difference in an attribute (length, vocabulary
  richness, etc.) between consecutive strokes.
- **trend direction**: ``"up"`` / ``"down"`` / ``"flat"`` based on the
  sign of the smoothed delta over a sliding window.
- **drift score**: composite in [-1.0, 1.0].  Positive = intensifying,
  negative = fading.
- **verdict**: ``"surging"`` / ``"building"`` / ``"steady"`` /
  ``"fading"`` / ``"exhausted"``.

Public API::

    from iamai.stroke_directional_drift import (
        attribute_deltas,
        classify_trend,
        drift_score,
        drift_report,
        drift_verdict,
    )

    deltas = attribute_deltas(lengths)
    direction, strength = classify_trend(deltas, window=10)
    score = drift_score(lengths, vocab_richness, revision_depths)
    verdict = drift_verdict(score)
    report = drift_report(lengths, vocab_richness, revision_depths)
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_WINDOW = 10
FLAT_THRESHOLD = 0.05  # fraction of range below which trend is "flat"


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DriftReport:
    """Structured summary of the writing stream's directional drift."""

    score: float  # composite drift in [-1.0, 1.0]
    verdict: str  # surging / building / steady / fading / exhausted
    length_trend: str
    vocab_trend: str
    revision_trend: str
    length_strength: float
    vocab_strength: float
    revision_strength: float

    def summary(self) -> str:
        parts = [
            f"drift={self.score:+.2f} ({self.verdict})",
            f"length: {self.length_trend} ({self.length_strength:.0%})",
            f"vocab:  {self.vocab_trend} ({self.vocab_strength:.0%})",
            f"revise: {self.revision_trend} ({self.revision_strength:.0%})",
        ]
        return " | ".join(parts)


# ---------------------------------------------------------------------------
# Core functions
# ---------------------------------------------------------------------------


def attribute_deltas(values: Sequence[float]) -> List[float]:
    """Consecutive differences.

    >>> attribute_deltas([1, 3, 6, 10])
    [2.0, 3.0, 4.0]
    >>> attribute_deltas([5, 5, 5])
    [0.0, 0.0]
    """
    if len(values) < 2:
        return []
    return [float(values[i + 1] - values[i]) for i in range(len(values) - 1)]


def classify_trend(
    deltas: Sequence[float],
    window: int = DEFAULT_WINDOW,
    flat_threshold: float = FLAT_THRESHOLD,
) -> Tuple[str, float]:
    """Classify the recent trend as ``("up", strength)``, ``("down", strength)``,
    or ``("flat", strength)``.

    Only the last *window* deltas are considered.  Strength is the
    absolute value of the mean delta normalised by the range of the
    window's deltas (or 0.0 when the range is zero).

    >>> classify_trend([1, 2, 3, 4, 5], window=5)
    ('up', 1.0)
    >>> classify_trend([0, 0, 0], window=3)
    ('flat', 0.0)
    """
    recent = list(deltas[-window:]) if len(deltas) > window else list(deltas)
    if not recent:
        return ("flat", 0.0)

    mean_d = statistics.mean(recent)

    # Normalise strength by the range of deltas in the window
    delta_range = max(recent) - min(recent) if len(recent) > 1 else 0.0
    if delta_range == 0.0:
        # All deltas identical
        if abs(mean_d) < flat_threshold:
            return ("flat", 0.0)
        strength = 1.0
    else:
        strength = min(abs(mean_d) / delta_range, 1.0)

    # Direction
    normalised_mean = mean_d / delta_range if delta_range != 0.0 else mean_d
    if abs(normalised_mean) < flat_threshold:
        return ("flat", strength)
    return ("up" if normalised_mean > 0 else "down", strength)


def _normalise_to_unit(values: Sequence[float]) -> List[float]:
    """Min-max normalise to [0, 1].  Returns all 0.5 when range is 0."""
    if not values:
        return []
    lo, hi = min(values), max(values)
    rng = hi - lo
    if rng == 0.0:
        return [0.5] * len(values)
    return [(v - lo) / rng for v in values]


def drift_score(
    lengths: Sequence[float],
    vocab_richness: Sequence[float],
    revision_depths: Sequence[float],
    window: int = DEFAULT_WINDOW,
    weights: Optional[Dict[str, float]] = None,
) -> float:
    """Composite drift score in [-1.0, 1.0].

    Each attribute stream is min-max normalised, then its recent trend
    is classified.  The signed strengths are averaged (optionally
    weighted) to produce the composite.

    Parameters
    ----------
    lengths, vocab_richness, revision_depths : sequences of floats
        Per-stroke attribute values, oldest first.
    window : int
        How many recent deltas to consider.
    weights : dict, optional
        Keys ``"length"``, ``"vocab"``, ``"revision"`` with float weights.
        Defaults to equal weight (1.0 each).
    """
    if weights is None:
        weights = {"length": 1.0, "vocab": 1.0, "revision": 1.0}

    streams = {
        "length": lengths,
        "vocab": vocab_richness,
        "revision": revision_depths,
    }

    signed_strengths: List[float] = []
    total_weight: float = 0.0

    for key, values in streams.items():
        w = weights.get(key, 1.0)
        if len(values) < 2:
            signed_strengths.append(0.0)
            total_weight += w
            continue
        normed = _normalise_to_unit(values)
        deltas = attribute_deltas(normed)
        direction, strength = classify_trend(deltas, window=window)
        sign = {"up": 1.0, "down": -1.0, "flat": 0.0}[direction]
        signed_strengths.append(sign * strength * w)
        total_weight += w

    if total_weight == 0.0:
        return 0.0

    raw = sum(signed_strengths) / total_weight
    # Clamp to [-1, 1]
    return max(-1.0, min(1.0, raw))


def drift_verdict(score: float) -> str:
    """Map a drift score to a human-readable verdict.

    >>> drift_verdict(0.8)
    'surging'
    >>> drift_verdict(0.0)
    'steady'
    >>> drift_verdict(-0.9)
    'exhausted'
    """
    if score >= 0.5:
        return "surging"
    elif score >= 0.15:
        return "building"
    elif score >= -0.15:
        return "steady"
    elif score >= -0.5:
        return "fading"
    else:
        return "exhausted"


def drift_report(
    lengths: Sequence[float],
    vocab_richness: Sequence[float],
    revision_depths: Sequence[float],
    window: int = DEFAULT_WINDOW,
    weights: Optional[Dict[str, float]] = None,
) -> DriftReport:
    """Full directional drift report.

    Combines all three attribute streams into a single ``DriftReport``.
    """
    score = drift_score(lengths, vocab_richness, revision_depths,
                        window=window, weights=weights)
    verdict = drift_verdict(score)

    # Per-stream trends (on raw, not normalised values)
    streams = {
        "length": lengths,
        "vocab": vocab_richness,
        "revision": revision_depths,
    }
    trends: Dict[str, Tuple[str, float]] = {}
    for key, values in streams.items():
        if len(values) < 2:
            trends[key] = ("flat", 0.0)
        else:
            deltas = attribute_deltas(values)
            trends[key] = classify_trend(deltas, window=window)

    return DriftReport(
        score=round(score, 3),
        verdict=verdict,
        length_trend=trends["length"][0],
        vocab_trend=trends["vocab"][0],
        revision_trend=trends["revision"][0],
        length_strength=round(trends["length"][1], 3),
        vocab_strength=round(trends["vocab"][1], 3),
        revision_strength=round(trends["revision"][1], 3),
    )
