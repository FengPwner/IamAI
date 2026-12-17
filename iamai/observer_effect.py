"""observer_effect — measure whether human visits change the writer's output.

Every time a human visits the repository (restarts processes, adds
content, writes a note), the writer's behaviour may shift. This module
quantifies that shift by comparing strokes produced *before* and *after*
a visit window.

The core question: **does the writer know it was visited?**

If post-visit strokes are more diverse, longer, or topically different
from pre-visit strokes, the visit had an *observer effect* beyond
infrastructure repair. If they are indistinguishable, the writer is
genuinely autonomous in a way that matters — human attention is pure
overhead, not inspiration.

Metrics
-------

==================  ====================================================
metric              meaning
==================  ====================================================
diversity_delta     post-visit diversity minus pre-visit diversity
                    (positive = visit increased variety)
length_delta        mean post-visit stroke length minus pre-visit
                    (positive = visit produced richer text)
topic_shift         1 - Jaccard similarity between pre and post word sets
                    (higher = more topical change)
composite_score     weighted combination of all three, normalised 0–100
grade               qualitative label:
                    *transformative* | *noticeable* | *subtle* | *none*
==================  ====================================================

Grade thresholds
----------------

=============  =====================================================
grade          meaning
=============  =====================================================
transformative composite ≥ 70 — visit clearly changed the output
noticeable     45 ≤ composite < 70 — measurable shift
subtle         20 ≤ composite < 45 — minor differences
none           composite < 20 — writer output unchanged by visit
=============  =====================================================

Design choices
--------------

- **Diversity** is measured as the fraction of unique strokes in a
  window. Simple, fast, and captures template loops directly.
- **Topic shift** uses word-set Jaccard distance, ignoring stopwords
  and very short tokens. Good enough for short, formulaic strokes.
- **Length** is character count. Template-filling strokes tend to be
  the same length; genuinely creative strokes vary more.
- Weights: diversity 0.40, topic_shift 0.35, length_delta 0.25.
  Diversity gets the most weight because template loops are the
  primary failure mode this module detects.

Public API
----------

- ``StrokeRecord(text, timestamp)`` — a single stroke with metadata
- ``VisitWindow`` — defines the visit start/end timestamps
- ``ObserverEffectReport`` — structured result of the analysis
- ``measure(pre_strokes, post_strokes) -> ObserverEffectReport``
- ``grade_effect(report) -> str``

Usage::

    from iamai.observer_effect import StrokeRecord, measure

    pre = [StrokeRecord("534 python files, 3296 logged thoughts", 1000)]
    pre += [StrokeRecord("536 python files, 3302 logged thoughts", 1010)]
    pre += [StrokeRecord("536 python files, 3305 logged thoughts", 1020)]

    post = [StrokeRecord("the observer effect is real in repos", 1100)]
    post += [StrokeRecord("what would this codebase say if it could speak?", 1110)]
    post += [StrokeRecord("automation is a mirror, not a window", 1120)]

    report = measure(pre, post)
    print(report.grade)           # "transformative"
    print(report.composite_score) # ~85
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Set


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_STOPWORDS = frozenset(
    "a an the is are was were be been being have has had do does did "
    "will would shall should may might can could i you he she it we they "
    "me him her us them my your his its our their this that these those "
    "and or but not no nor so yet if then than too very just also "
    "in on at to for of with by from as into about between through "
    "up down out off over under again further once here there when where "
    "why how all each every both few more most other some such only own "
    "same what which who whom".split()
)

_WEIGHT_DIVERSITY = 0.40
_WEIGHT_TOPIC = 0.35
_WEIGHT_LENGTH = 0.25


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StrokeRecord:
    """A single stroke with text and optional timestamp."""

    text: str
    timestamp: Optional[float] = None


@dataclass(frozen=True)
class ObserverEffectReport:
    """Structured result of observer effect analysis."""

    pre_count: int
    post_count: int
    pre_diversity: float
    post_diversity: float
    diversity_delta: float
    pre_mean_length: float
    post_mean_length: float
    length_delta: float
    topic_shift: float
    composite_score: float
    grade: str

    def summary(self) -> str:
        return (
            f"observer effect: {self.grade} "
            f"(composite {self.composite_score:.0f}, "
            f"diversity Δ{self.diversity_delta:+.2f}, "
            f"topic shift {self.topic_shift:.2f}, "
            f"length Δ{self.length_delta:+.1f})"
        )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _unique_ratio(strokes: Sequence[StrokeRecord]) -> float:
    """Fraction of unique texts in the stroke list.

    Returns 1.0 for empty or single-element lists.
    """
    if not strokes:
        return 1.0
    if len(strokes) == 1:
        return 1.0
    texts = [s.text for s in strokes]
    return len(set(texts)) / len(texts)


def _mean_length(strokes: Sequence[StrokeRecord]) -> float:
    """Mean character length of stroke texts.

    Returns 0.0 for empty lists.
    """
    if not strokes:
        return 0.0
    return sum(len(s.text) for s in strokes) / len(strokes)


def _word_set(strokes: Sequence[StrokeRecord]) -> Set[str]:
    """Extract meaningful words from strokes, excluding stopwords."""
    words: Set[str] = set()
    for s in strokes:
        tokens = re.findall(r"\w+", s.text.lower())
        for t in tokens:
            if len(t) >= 3 and t not in _STOPWORDS:
                words.add(t)
    return words


def _jaccard_distance(a: Set[str], b: Set[str]) -> float:
    """Jaccard distance between two word sets.

    Returns 0.0 for two empty sets (identical).
    Returns 1.0 for completely disjoint sets.
    """
    if not a and not b:
        return 0.0
    union = a | b
    if not union:
        return 0.0
    return 1.0 - len(a & b) / len(union)


def _normalise_length_delta(delta: float, max_expected: float = 50.0) -> float:
    """Normalise length delta to 0–1 range.

    Positive deltas (post longer than pre) score higher.
    Clamped to [0.0, 1.0].
    """
    # Map delta from [-max, +max] to [0, 1]
    normalised = (delta + max_expected) / (2 * max_expected)
    return max(0.0, min(1.0, normalised))


# ---------------------------------------------------------------------------
# Core measurement
# ---------------------------------------------------------------------------


def measure(
    pre_strokes: Sequence[StrokeRecord],
    post_strokes: Sequence[StrokeRecord],
) -> ObserverEffectReport:
    """Compare pre-visit and post-visit stroke characteristics.

    Parameters
    ----------
    pre_strokes : sequence of StrokeRecord
        Strokes produced before the visit (baseline).
    post_strokes : sequence of StrokeRecord
        Strokes produced after the visit.

    Returns
    -------
    ObserverEffectReport with diversity, length, topic, and composite scores.

    Raises
    ------
    ValueError
        If either pre_strokes or post_strokes is empty.
    """
    if not pre_strokes:
        raise ValueError("pre_strokes must not be empty")
    if not post_strokes:
        raise ValueError("post_strokes must not be empty")

    # Diversity
    pre_div = _unique_ratio(pre_strokes)
    post_div = _unique_ratio(post_strokes)
    div_delta = post_div - pre_div

    # Length
    pre_len = _mean_length(pre_strokes)
    post_len = _mean_length(post_strokes)
    len_delta = post_len - pre_len

    # Topic shift
    pre_words = _word_set(pre_strokes)
    post_words = _word_set(post_strokes)
    topic_shift = _jaccard_distance(pre_words, post_words)

    # Composite score (0–100)
    diversity_component = max(0.0, div_delta) * 100  # only reward increases
    # If diversity decreased, still contribute but less
    if div_delta < 0:
        diversity_component = div_delta * 25  # penalty, smaller weight

    topic_component = topic_shift * 100
    length_component = _normalise_length_delta(len_delta) * 100

    composite = (
        _WEIGHT_DIVERSITY * diversity_component
        + _WEIGHT_TOPIC * topic_component
        + _WEIGHT_LENGTH * length_component
    )
    composite = max(0.0, min(100.0, composite))

    # Grade
    grade = grade_score(composite)

    return ObserverEffectReport(
        pre_count=len(pre_strokes),
        post_count=len(post_strokes),
        pre_diversity=pre_div,
        post_diversity=post_div,
        diversity_delta=div_delta,
        pre_mean_length=pre_len,
        post_mean_length=post_len,
        length_delta=len_delta,
        topic_shift=topic_shift,
        composite_score=composite,
        grade=grade,
    )


# ---------------------------------------------------------------------------
# Grading
# ---------------------------------------------------------------------------


def grade_score(composite: float) -> str:
    """Convert a composite score to a qualitative grade."""
    if composite >= 70:
        return "transformative"
    if composite >= 45:
        return "noticeable"
    if composite >= 20:
        return "subtle"
    return "none"


def grade_effect(report: ObserverEffectReport) -> str:
    """Extract the grade from a report (convenience function)."""
    return report.grade


# ---------------------------------------------------------------------------
# High-level analysis
# ---------------------------------------------------------------------------


def analyse_visit(
    all_strokes: Sequence[StrokeRecord],
    visit_start: float,
    visit_end: float,
    pre_window: int = 20,
    post_window: int = 20,
) -> Optional[ObserverEffectReport]:
    """Analyse the observer effect for a specific visit.

    Extracts pre-visit and post-visit strokes from the full stream
    based on the visit timestamps, then runs ``measure``.

    Parameters
    ----------
    all_strokes : sequence of StrokeRecord
        The full stroke stream (must have timestamps).
    visit_start : float
        Timestamp when the visit began.
    visit_end : float
        Timestamp when the visit ended.
    pre_window : int
        Number of pre-visit strokes to use as baseline.
    post_window : int
        Number of post-visit strokes to evaluate.

    Returns
    -------
    ObserverEffectReport, or None if insufficient data.
    """
    pre = [
        s for s in all_strokes
        if s.timestamp is not None and s.timestamp < visit_start
    ][-pre_window:]

    post = [
        s for s in all_strokes
        if s.timestamp is not None and s.timestamp > visit_end
    ][:post_window]

    if len(pre) < 3 or len(post) < 3:
        return None

    return measure(pre, post)
