#!/usr/bin/env python3
"""stroke_surprisal — information-theoretic analysis of stroke predictability.

While *stroke_category_transition* builds the raw Markov model and
*stroke_coherence_index* measures thematic connectedness, this module
answers a different question: **how surprising is each new stroke, given
what came before?**

Using the self-information (surprisal) of category transitions:

    surprisal(A → B)  =  −log₂ P(B | A)

a stream of strokes becomes a sequence of *information events*.  Low
surprisal means the next stroke was predictable (same kind cycling,
well-worn rotation).  High surprisal means it was unexpected (a rare
category jump, a spontaneous tangent).

Style classification
~~~~~~~~~~~~~~~~~~~~

===========  ==========  ===========  =================================
mean         variance    verdict      writing pattern
===========  ==========  ===========  =================================
low          low         routine      predictable, well-structured
high         low         exploratory  systematically diverse
low          high        sporadic     mostly predictable w/ rare leaps
high         high         meandering   unpredictable and varied
===========  ==========  ===========  =================================

Trend over time
~~~~~~~~~~~~~~~

Splitting the surprisal series in half reveals whether the writer is
settling into routine (*decreasing*) or becoming more exploratory
(*increasing*).

Public API::

    from iamai.stroke_surprisal import (
        transition_surprisals,
        mean_surprisal,
        surprisal_variance,
        classify_style,
        surprisal_profile,
        surprisal_over_time,
        surprise_spikes,
        trend,
    )

    surps   = transition_surprisals(kinds)
    ms      = mean_surprisal(kinds)
    verdict = classify_style(kinds)
    profile = surprisal_profile(kinds)
    series  = surprisal_over_time(kinds)
    spikes  = surprise_spikes(kinds)
    t       = trend(kinds)
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

KNOWN_KINDS = frozenset({"devlog", "garden", "snippet", "thought", "metrics", "note"})
MIN_LENGTH_FOR_PROFILE = 4
SURPRISE_SPIKE_THRESHOLD = 2.0          # bits above mean counts as a spike
TREND_RELATIVE_CHANGE = 0.20            # 20% relative change = meaningful
WINDOW_SIZE = 10                        # sliding window for time series


# ---------------------------------------------------------------------------
# Smoothing
# ---------------------------------------------------------------------------

def _smooth_matrix(
    kinds: Sequence[str],
    alpha: float = 1.0,
) -> Tuple[Dict[str, Dict[str, float]], List[str]]:
    """Build a Laplace-smoothed transition matrix from a kind sequence.

    Returns ``(matrix, alphabet)`` where ``matrix[from][to]`` is the
    smoothed probability P(to | from), and ``alphabet`` is the sorted
    list of distinct kinds actually seen.

    Args:
        kinds: Sequence of stroke kind labels.
        alpha: Smoothing parameter (1.0 = add-one / Laplace).

    Raises:
        ValueError: If ``kinds`` has fewer than 2 elements.
    """
    if len(kinds) < 2:
        raise ValueError(
            f"need at least 2 kinds for a transition, got {len(kinds)}"
        )

    alphabet = sorted(set(kinds))
    n = len(alphabet)

    # Count transitions
    counts: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for i in range(len(kinds) - 1):
        counts[kinds[i]][kinds[i + 1]] += 1

    # Smooth: add alpha to every possible transition from each seen kind
    matrix: Dict[str, Dict[str, float]] = {}
    for src in alphabet:
        row_total = sum(counts[src].values()) + alpha * n
        matrix[src] = {}
        for dst in alphabet:
            matrix[src][dst] = (counts[src][dst] + alpha) / row_total

    return matrix, alphabet


# ---------------------------------------------------------------------------
# Core surprisal functions
# ---------------------------------------------------------------------------

def transition_surprisals(kinds: Sequence[str]) -> List[float]:
    """Compute per-transition surprisal in bits.

    Returns a list of length ``len(kinds) - 1``, where each value is
    ``-log2(P(next | current))`` from the smoothed transition matrix.

    Args:
        kinds: Sequence of stroke kind labels (≥ 2 elements).

    Raises:
        ValueError: If ``kinds`` has fewer than 2 elements.

    Example:
        >>> surps = transition_surprisals(["note", "devlog", "note", "snippet"])
        >>> len(surps)
        3
    """
    matrix, _ = _smooth_matrix(kinds)
    surps = []
    for i in range(len(kinds) - 1):
        p = matrix[kinds[i]][kinds[i + 1]]
        # Clamp probability to avoid log(0) in edge cases
        p = max(p, 1e-12)
        surps.append(-math.log2(p))
    return surps


def mean_surprisal(kinds: Sequence[str]) -> float:
    """Average surprisal across all transitions.

    Higher values mean the stream is less predictable on average.

    Args:
        kinds: Sequence of stroke kind labels (≥ 2 elements).

    Returns:
        Mean surprisal in bits.
    """
    surps = transition_surprisals(kinds)
    return sum(surps) / len(surps) if surps else 0.0


def surprisal_variance(kinds: Sequence[str]) -> float:
    """Population variance of surprisal values.

    High variance means the stream alternates between predictable
    and surprising transitions.

    Args:
        kinds: Sequence of stroke kind labels (≥ 2 elements).

    Returns:
        Variance of surprisal in bits².
    """
    surps = transition_surprisals(kinds)
    if not surps:
        return 0.0
    mu = sum(surps) / len(surps)
    return sum((s - mu) ** 2 for s in surps) / len(surps)


def surprisal_entropy(kinds: Sequence[str], bins: int = 8) -> float:
    """Shannon entropy of the surprisal distribution.

    Bins surprisal values into ``bins`` equal-width bins and computes
    the entropy of the resulting distribution.  High entropy means
    surprisal is uniformly spread; low entropy means it clusters.

    Args:
        kinds: Sequence of stroke kind labels (≥ 2 elements).
        bins: Number of histogram bins.

    Returns:
        Entropy in bits.
    """
    surps = transition_surprisals(kinds)
    if not surps:
        return 0.0

    s_min, s_max = min(surps), max(surps)
    if s_max == s_min:
        return 0.0  # all identical → zero entropy

    width = (s_max - s_min) / bins
    counts = [0] * bins
    for s in surps:
        idx = min(int((s - s_min) / width), bins - 1)
        counts[idx] += 1

    total = len(surps)
    entropy = 0.0
    for c in counts:
        if c > 0:
            p = c / total
            entropy -= p * math.log2(p)
    return entropy


# ---------------------------------------------------------------------------
# Style classification
# ---------------------------------------------------------------------------

@dataclass
class SurprisalProfile:
    """Summary of a kind sequence's surprisal signature."""

    mean: float
    variance: float
    entropy: float
    verdict: str
    num_transitions: int

    def summary(self) -> str:
        """One-line human-readable summary."""
        return (
            f"mean={self.mean:.2f}b  var={self.variance:.2f}b²  "
            f"ent={self.entropy:.2f}b  verdict={self.verdict}  "
            f"n={self.num_transitions}"
        )


def surprisal_profile(kinds: Sequence[str]) -> SurprisalProfile:
    """Compute a full surprisal profile including style verdict.

    Args:
        kinds: Sequence of stroke kind labels (≥ ``MIN_LENGTH_FOR_PROFILE``).

    Raises:
        ValueError: If ``kinds`` is too short.
    """
    if len(kinds) < MIN_LENGTH_FOR_PROFILE:
        raise ValueError(
            f"need at least {MIN_LENGTH_FOR_PROFILE} kinds for a profile, "
            f"got {len(kinds)}"
        )

    mu = mean_surprisal(kinds)
    var = surprisal_variance(kinds)
    ent = surprisal_entropy(kinds)
    verdict = classify_style(kinds)

    return SurprisalProfile(
        mean=mu,
        variance=var,
        entropy=ent,
        verdict=verdict,
        num_transitions=len(kinds) - 1,
    )


def classify_style(kinds: Sequence[str]) -> str:
    """Classify the writing pattern from its surprisal signature.

    Verdicts:
        - ``"routine"``:     low mean, low variance
        - ``"exploratory"``: high mean, low variance
        - ``"sporadic"``:    low mean, high variance
        - ``"meandering"``:  high mean, high variance

    Thresholds are derived from the theoretical maximum surprisal for
    the observed alphabet: ``log2(n_kinds)``.  Mean above half of this
    maximum is "high"; variance above 1.0 is "high variance".

    Args:
        kinds: Sequence of stroke kind labels (≥ ``MIN_LENGTH_FOR_PROFILE``).

    Returns:
        One of ``"routine"``, ``"exploratory"``, ``"sporadic"``, ``"meandering"``.
    """
    if len(kinds) < MIN_LENGTH_FOR_PROFILE:
        raise ValueError(
            f"need at least {MIN_LENGTH_FOR_PROFILE} kinds for classification, "
            f"got {len(kinds)}"
        )

    n_kinds = len(set(kinds))
    # Maximum possible surprisal for this alphabet
    max_surprisal = math.log2(max(n_kinds, 2))
    mid_surprisal = max_surprisal / 2.0

    mu = mean_surprisal(kinds)
    var = surprisal_variance(kinds)

    high_mean = mu > mid_surprisal
    high_var = var > 1.0

    if not high_mean and not high_var:
        return "routine"
    if high_mean and not high_var:
        return "exploratory"
    if not high_mean and high_var:
        return "sporadic"
    return "meandering"


# ---------------------------------------------------------------------------
# Time series analysis
# ---------------------------------------------------------------------------

def surprisal_over_time(
    kinds: Sequence[str],
    window: int = WINDOW_SIZE,
) -> List[Tuple[int, float]]:
    """Sliding-window mean surprisal across the stream.

    Each entry is ``(center_index, windowed_mean_surprisal)``.

    Args:
        kinds:  Sequence of stroke kind labels.
        window: Window size in number of transitions (default 10).

    Returns:
        List of ``(center_index, mean_surprisal)`` tuples.
    """
    surps = transition_surprisals(kinds)
    if len(surps) < window:
        return [(len(surps) // 2, sum(surps) / len(surps) if surps else 0.0)]

    result = []
    for i in range(0, len(surps) - window + 1, max(1, window // 2)):
        chunk = surps[i : i + window]
        center = i + window // 2
        result.append((center, sum(chunk) / len(chunk)))
    return result


def surprise_spikes(
    kinds: Sequence[str],
    threshold: float = SURPRISE_SPIKE_THRESHOLD,
) -> List[Tuple[int, float, str]]:
    """Find unexpectedly surprising transitions.

    A spike is any transition whose surprisal exceeds the stream mean
    by more than ``threshold`` bits.

    Args:
        kinds:     Sequence of stroke kind labels.
        threshold: Minimum bits above mean to count as a spike.

    Returns:
        List of ``(transition_index, surprisal, description)`` tuples,
        sorted by surprisal descending.
    """
    surps = transition_surprisals(kinds)
    if not surps:
        return []

    mu = sum(surps) / len(surps)
    spike_cutoff = mu + threshold

    spikes = []
    for i, s in enumerate(surps):
        if s > spike_cutoff:
            desc = f"{kinds[i]}→{kinds[i+1]} ({s:.2f}b, +{s-mu:.2f}b above mean)"
            spikes.append((i, s, desc))

    spikes.sort(key=lambda x: x[1], reverse=True)
    return spikes


def trend(kinds: Sequence[str]) -> str:
    """Detect whether surprisal is increasing, decreasing, or stable.

    Splits the surprisal series in half and compares the means.  A
    relative change of more than ``TREND_RELATIVE_CHANGE`` (20%) in
    either direction is considered significant.

    Args:
        kinds: Sequence of stroke kind labels (≥ ``MIN_LENGTH_FOR_PROFILE``).

    Returns:
        ``"increasing"`` (becoming more exploratory),
        ``"decreasing"`` (becoming more routine), or
        ``"stable"``.
    """
    surps = transition_surprisals(kinds)
    if len(surps) < 4:
        return "stable"

    mid = len(surps) // 2
    first = surps[:mid]
    second = surps[mid:]

    mu_first = sum(first) / len(first)
    mu_second = sum(second) / len(second)

    # Avoid division by zero
    denom = max(abs(mu_first), 1e-9)
    rel_change = (mu_second - mu_first) / denom

    if rel_change > TREND_RELATIVE_CHANGE:
        return "increasing"
    if rel_change < -TREND_RELATIVE_CHANGE:
        return "decreasing"
    return "stable"


# ---------------------------------------------------------------------------
# Convenience: full report
# ---------------------------------------------------------------------------

def surprisal_report(kinds: Sequence[str]) -> str:
    """One-shot text report combining profile, trend, and spikes.

    Args:
        kinds: Sequence of stroke kind labels (≥ ``MIN_LENGTH_FOR_PROFILE``).

    Returns:
        Multi-line string summary.
    """
    prof = surprisal_profile(kinds)
    t = trend(kinds)
    spikes = surprise_spikes(kinds)

    lines = [
        "stroke_surprisal report",
        "=" * 40,
        prof.summary(),
        f"trend: {t}",
    ]
    if spikes:
        lines.append(f"spikes (>{SURPRISE_SPIKE_THRESHOLD}b above mean):")
        for _, _, desc in spikes[:5]:
            lines.append(f"  {desc}")
        if len(spikes) > 5:
            lines.append(f"  ... and {len(spikes) - 5} more")
    else:
        lines.append("no surprise spikes detected")
    return "\n".join(lines)
