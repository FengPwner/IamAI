"""Measure stroke-type diversity via Simpson's index and coverage ratio.

The writer produces strokes across several categories (metrics, notes,
snippets, thoughts, devlog, garden).  A healthy writer should touch
multiple categories rather than hammering one.  This module quantifies
that balance.

Simpson's diversity index (1 - D) gives 0 when all strokes fall into
one bucket and approaches 1 when they are spread evenly.  Coverage is
simply the fraction of expected categories that have at least one stroke.
"""

from __future__ import annotations

from collections import Counter
from typing import Dict, List, Sequence, Tuple


# Default expected categories — the writer's six stroke types.
DEFAULT_CATEGORIES: Tuple[str, ...] = (
    "metrics",
    "note",
    "snippet",
    "thought",
    "devlog",
    "garden",
)


# ---------------------------------------------------------------------------
# core metrics
# ---------------------------------------------------------------------------

def simpson_diversity(counts: Dict[str, int]) -> float:
    """Simpson's diversity index (1 - D).

    Returns 0.0 when there are no counts or only one category.
    Range: [0, 1) — higher is more diverse.
    """
    total = sum(counts.values())
    if total <= 1:
        return 0.0
    d = sum(n * (n - 1) for n in counts.values()) / (total * (total - 1))
    return 1.0 - d


def coverage_ratio(
    counts: Dict[str, int],
    categories: Sequence[str] = DEFAULT_CATEGORIES,
) -> float:
    """Fraction of expected categories that have at least one stroke.

    Returns 0.0 when categories is empty.
    """
    if not categories:
        return 0.0
    present = sum(1 for c in categories if counts.get(c, 0) > 0)
    return present / len(categories)


def evenness(counts: Dict[str, int]) -> float:
    """Pielou's evenness: Shannon entropy / ln(S).

    Returns 0.0 when there is only one category or no counts.
    Range: [0, 1] — 1 means perfectly even distribution.
    """
    import math

    nonzero = [v for v in counts.values() if v > 0]
    s = len(nonzero)
    if s <= 1:
        return 0.0
    total = sum(nonzero)
    h = -sum((n / total) * math.log(n / total) for n in nonzero)
    return h / math.log(s)


# ---------------------------------------------------------------------------
# classification
# ---------------------------------------------------------------------------

def classify_diversity(
    simpson: float,
    coverage: float,
) -> str:
    """Classify overall diversity health.

    Both high → 'healthy'
    One low  → 'skewed'
    Both low → 'monoculture'
    """
    if simpson >= 0.6 and coverage >= 0.5:
        return "healthy"
    if simpson < 0.3 and coverage < 0.34:
        return "monoculture"
    return "skewed"


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------

def diversity_report(
    counts: Dict[str, int],
    categories: Sequence[str] = DEFAULT_CATEGORIES,
) -> Dict[str, object]:
    """Produce a full diversity report as a plain dict."""
    sim = simpson_diversity(counts)
    cov = coverage_ratio(counts, categories)
    eve = evenness(counts)
    return {
        "simpson": round(sim, 4),
        "coverage": round(cov, 4),
        "evenness": round(eve, 4),
        "classification": classify_diversity(sim, cov),
        "categories_present": sum(1 for c in categories if counts.get(c, 0) > 0),
        "categories_expected": len(categories),
        "total_strokes": sum(counts.values()),
    }
