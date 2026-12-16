"""stroke_category_balance — measure how evenly a writer distributes strokes
across its output categories (devlog, metrics, snippet, thought, garden, note, …).

The stroke_template_detector catches *stylistic* repetition; the freshness_monitor
catches *textual* recycling. Neither tells you whether the writer is quietly
abandoning one category and flooding another. This module fills that gap.

Core functions
--------------

    count_by_category(strokes)       {kind: int} tallies
    category_ratios(tallies)         {kind: float} normalised to 1.0
    category_entropy(ratios)         Shannon entropy in bits
    imbalance_score(ratios, ...)     0.0 = perfectly even, 1.0 = all-in-one
    detect_starvation(ratios, ...)   list of under-represented categories
    detect_flooding(ratios, ...)     list of over-represented categories
    balance_report(strokes, ...)     CategoryBalanceReport with all metrics

Verdicts: ``balanced`` | ``mild_skew`` | ``moderate_skew`` | ``severe_skew``.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

# ── defaults ─────────────────────────────────────────────────────────────

DEFAULT_STARVATION_THRESHOLD = 0.05   # category < 5% of total → starved
DEFAULT_FLOODING_THRESHOLD = 0.35     # category > 35% of total → flooding
DEFAULT_MILD_SKEW = 0.25
DEFAULT_MODERATE_SKEW = 0.50
DEFAULT_SEVERE_SKEW = 0.75


# ── data classes ─────────────────────────────────────────────────────────

@dataclass(frozen=True)
class CategoryBalanceReport:
    """Immutable summary of category distribution health."""

    tallies: Dict[str, int]
    ratios: Dict[str, float]
    entropy: float
    max_entropy: float
    imbalance: float
    starved: List[str]
    flooded: List[str]
    verdict: str
    total_strokes: int

    @property
    def num_categories(self) -> int:
        return len(self.tallies)

    @property
    def most_common(self) -> str:
        if not self.tallies:
            return ""
        return max(self.tallies, key=lambda k: self.tallies[k])

    @property
    def least_common(self) -> str:
        if not self.tallies:
            return ""
        return min(self.tallies, key=lambda k: self.tallies[k])

    @property
    def spread(self) -> int:
        """Difference between most and least common category counts."""
        if not self.tallies:
            return 0
        vals = list(self.tallies.values())
        return max(vals) - min(vals)

    def summary(self) -> str:
        """One-line human-readable summary."""
        if not self.tallies:
            return "no strokes to analyse"
        parts = [f"{k} x{v}" for k, v in sorted(self.tallies.items(), key=lambda x: -x[1])]
        dist = ", ".join(parts)
        warnings = []
        if self.starved:
            warnings.append(f"starved: {', '.join(self.starved)}")
        if self.flooded:
            warnings.append(f"flooded: {', '.join(self.flooded)}")
        warn_str = f" [{'; '.join(warnings)}]" if warnings else ""
        return (
            f"{self.total_strokes} strokes across {self.num_categories} categories "
            f"({dist}), imbalance={self.imbalance:.2f}, verdict={self.verdict}{warn_str}"
        )


# ── core functions ───────────────────────────────────────────────────────

def count_by_category(strokes: Sequence[dict]) -> Dict[str, int]:
    """Tally strokes by their 'kind' field.

    Strokes without a 'kind' key are counted under '_unknown'.
    """
    counts: Counter = Counter()
    for s in strokes:
        kind = s.get("kind", "_unknown")
        if not isinstance(kind, str) or not kind.strip():
            kind = "_unknown"
        counts[kind] += 1
    return dict(counts)


def category_ratios(tallies: Dict[str, int]) -> Dict[str, float]:
    """Normalise tallies to ratios summing to 1.0.

    Returns empty dict if total is zero.
    """
    total = sum(tallies.values())
    if total == 0:
        return {}
    return {k: v / total for k, v in tallies.items()}


def category_entropy(ratios: Dict[str, float]) -> float:
    """Shannon entropy of the category distribution in bits.

    Returns 0.0 for empty input. Higher = more uniform.
    """
    if not ratios:
        return 0.0
    total = sum(ratios.values())
    if total <= 0:
        return 0.0
    ent = 0.0
    for r in ratios.values():
        if r > 0:
            ent -= r * math.log2(r)
    return ent


def max_entropy(num_categories: int) -> float:
    """Maximum possible entropy for a uniform distribution over n categories."""
    if num_categories <= 1:
        return 0.0
    return math.log2(num_categories)


def imbalance_score(ratios: Dict[str, float]) -> float:
    """Compute imbalance as 1 - (actual_entropy / max_entropy).

    Returns 0.0 for a perfectly even distribution.
    Returns 0.0 if there is only one category (nothing to compare).
    """
    n = len(ratios)
    if n <= 1:
        return 0.0
    ent = category_entropy(ratios)
    max_ent = max_entropy(n)
    if max_ent == 0:
        return 0.0
    return 1.0 - (ent / max_ent)


def _classify_verdict(imbalance: float) -> str:
    """Map imbalance score to a human verdict."""
    if imbalance < DEFAULT_MILD_SKEW:
        return "balanced"
    elif imbalance < DEFAULT_MODERATE_SKEW:
        return "mild_skew"
    elif imbalance < DEFAULT_SEVERE_SKEW:
        return "moderate_skew"
    else:
        return "severe_skew"


def detect_starvation(
    ratios: Dict[str, float],
    threshold: float = DEFAULT_STARVATION_THRESHOLD,
) -> List[str]:
    """Return categories whose ratio falls below *threshold*."""
    return sorted(k for k, v in ratios.items() if v < threshold)


def detect_flooding(
    ratios: Dict[str, float],
    threshold: float = DEFAULT_FLOODING_THRESHOLD,
) -> List[str]:
    """Return categories whose ratio exceeds *threshold*."""
    return sorted(k for k, v in ratios.items() if v > threshold)


def balance_report(
    strokes: Sequence[dict],
    starvation_threshold: float = DEFAULT_STARVATION_THRESHOLD,
    flooding_threshold: float = DEFAULT_FLOODING_THRESHOLD,
) -> CategoryBalanceReport:
    """Full analysis: tallies → ratios → entropy → imbalance → verdict."""
    tallies = count_by_category(strokes)
    ratios = category_ratios(tallies)
    ent = category_entropy(ratios)
    max_ent = max_entropy(len(ratios))
    imb = imbalance_score(ratios)
    verdict = _classify_verdict(imb)
    starved = detect_starvation(ratios, starvation_threshold)
    flooded = detect_flooding(ratios, flooding_threshold)
    total = sum(tallies.values())

    return CategoryBalanceReport(
        tallies=tallies,
        ratios=ratios,
        entropy=ent,
        max_entropy=max_ent,
        imbalance=imb,
        starved=starved,
        flooded=flooded,
        verdict=verdict,
        total_strokes=total,
    )


def balance_summary(strokes: Sequence[dict], **kwargs) -> str:
    """Convenience: one-line summary string."""
    return balance_report(strokes, **kwargs).summary()
