"""Measure commit-timing regularity via normalized Shannon entropy.

A perfectly periodic committer produces low entropy; a bursty or stalled
one produces high entropy.  This is complementary to cadence jitter
(variance) and cadence drift (trend): entropy captures the *shape* of
the gap distribution regardless of mean.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import List, Sequence


# ---------------------------------------------------------------------------
# core entropy
# ---------------------------------------------------------------------------

def gap_histogram(
    gaps: Sequence[float],
    bin_width: float = 60.0,
) -> dict[int, int]:
    """Bin gaps into fixed-width buckets and return counts.

    Bucket index = floor(gap / bin_width).  Gaps <= 0 are silently
    dropped so callers don't need to pre-filter.
    """
    if bin_width <= 0:
        raise ValueError(f"bin_width must be positive, got {bin_width}")
    counts: Counter[int] = Counter()
    for g in gaps:
        if g > 0:
            counts[int(g // bin_width)] += 1
    return dict(counts)


def shannon_entropy(counts: dict[int, int]) -> float:
    """Shannon entropy (nats) of a discrete distribution given as counts."""
    total = sum(counts.values())
    if total == 0:
        return 0.0
    h = 0.0
    for c in counts.values():
        if c > 0:
            p = c / total
            h -= p * math.log(p)
    return h


def max_entropy(counts: dict[int, int]) -> float:
    """Entropy of a uniform distribution over the same number of bins."""
    n = len(counts)
    if n <= 1:
        return 0.0
    return math.log(n)


def normalized_entropy(counts: dict[int, int]) -> float:
    """Shannon entropy / max entropy → 0 (perfectly regular) to 1 (uniform).

    Returns 0.0 when there is only one bin or no data.
    """
    h_max = max_entropy(counts)
    if h_max <= 0:
        return 0.0
    return shannon_entropy(counts) / h_max


# ---------------------------------------------------------------------------
# high-level classifier
# ---------------------------------------------------------------------------

def rhythm_score(
    gaps: Sequence[float],
    bin_width: float = 60.0,
) -> float:
    """Convenience: normalized entropy of the gap distribution.

    0.0 → every gap falls in the same bin (perfectly rhythmic).
    1.0 → gaps spread uniformly across all occupied bins (maximally chaotic).
    """
    counts = gap_histogram(gaps, bin_width=bin_width)
    return normalized_entropy(counts)


def classify_rhythm(
    gaps: Sequence[float],
    bin_width: float = 60.0,
) -> str:
    """Classify commit rhythm into human-readable labels.

    Returns one of:
      - "regular"     : score < 0.3
      - "moderate"    : 0.3 <= score < 0.6
      - "erratic"     : 0.6 <= score < 0.85
      - "chaotic"     : score >= 0.85
      - "insufficient": fewer than 3 gaps to analyse
    """
    valid = [g for g in gaps if g > 0]
    if len(valid) < 3:
        return "insufficient"
    s = rhythm_score(valid, bin_width=bin_width)
    if s < 0.3:
        return "regular"
    if s < 0.6:
        return "moderate"
    if s < 0.85:
        return "erratic"
    return "chaotic"


# ---------------------------------------------------------------------------
# rhythm stability — sliding-window entropy delta
# ---------------------------------------------------------------------------

def entropy_series(
    gaps: Sequence[float],
    window: int = 10,
    bin_width: float = 60.0,
) -> list[float]:
    """Sliding-window normalized entropy over *gaps*.

    Yields one value per window position; the first value covers
    gaps[0:window].
    """
    valid = [g for g in gaps if g > 0]
    if len(valid) < window:
        return []
    series: list[float] = []
    for i in range(len(valid) - window + 1):
        chunk = valid[i : i + window]
        series.append(rhythm_score(chunk, bin_width=bin_width))
    return series


def rhythm_stability(
    gaps: Sequence[float],
    window: int = 10,
    bin_width: float = 60.0,
) -> float:
    """Standard deviation of the sliding-window entropy series.

    Low value → rhythm quality is stable over time.
    High value → the committer alternates between good and bad phases.
    Returns 0.0 when there is not enough data for even one window.
    """
    series = entropy_series(gaps, window=window, bin_width=bin_width)
    if len(series) < 2:
        return 0.0
    mean = sum(series) / len(series)
    var = sum((s - mean) ** 2 for s in series) / len(series)
    return math.sqrt(var)
