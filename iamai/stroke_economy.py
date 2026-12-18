#!/usr/bin/env python3
"""stroke_economy — measure what fraction of writer output is genuine content.

Every stroke the writer produces falls into one of two buckets:

=========  ============================================================
kind       examples
=========  ============================================================
content    notes, thoughts, garden entries, snippets, devlog reflections
overhead   catch-up commits, process restarts, caretaker housekeeping,
           metrics-table updates, bloom-filter prints
=========  ============================================================

The **economy score** is the fraction of content strokes in a given
window.  A healthy writer spends most of its time creating; a bloated
one spends most of its time maintaining itself.

Classifications
---------------

==========  ============================================================
label       meaning
==========  ============================================================
lean        economy >= 0.80 — almost all output is content
healthy     0.60 <= economy < 0.80 — reasonable overhead
bloated     0.40 <= economy < 0.60 — overhead rivals content
wasteful    economy < 0.40 — the writer mostly maintains itself
==========  ============================================================

Usage::

    from iamai.stroke_economy import analyse, economy_report

    strokes = [
        {"kind": "note", "text": "...", "ts": "2026-12-19T00:00:00Z"},
        {"kind": "catch-up", "text": "...", "ts": "2026-12-19T00:01:00Z"},
        ...
    ]
    result = analyse(strokes)
    print(economy_report(result))
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

CONTENT_KINDS = frozenset({
    "note", "thought", "garden", "snippet", "devlog",
    "visit", "reading", "convention", "history", "limit",
})

OVERHEAD_KINDS = frozenset({
    "catch-up", "restart", "caretaker", "push", "sync",
    "bloom", "metrics-table", "heartbeat", "stall",
})

DEFAULT_WINDOW_SIZE = 50  # strokes per analysis window


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class StrokeClassification:
    """Result of classifying a single stroke."""
    index: int
    kind: str
    label: str  # "content" or "overhead" or "unknown"
    text_preview: str = ""

    @property
    def is_content(self) -> bool:
        return self.label == "content"

    @property
    def is_overhead(self) -> bool:
        return self.label == "overhead"


@dataclass
class EconomyWindow:
    """Economy analysis for a window of strokes."""
    start_index: int
    end_index: int
    content_count: int
    overhead_count: int
    unknown_count: int

    @property
    def total(self) -> int:
        return self.content_count + self.overhead_count + self.unknown_count

    @property
    def economy_score(self) -> float:
        """Fraction of content strokes (unknown excluded from denominator)."""
        denominator = self.content_count + self.overhead_count
        if denominator == 0:
            return 0.0
        return self.content_count / denominator

    @property
    def classification(self) -> str:
        return classify_economy(self.economy_score)


@dataclass
class EconomyResult:
    """Full economy analysis result."""
    windows: List[EconomyWindow] = field(default_factory=list)
    classifications: List[StrokeClassification] = field(default_factory=list)
    overall_score: float = 0.0
    overall_label: str = "unknown"
    trend: str = "stable"  # improving / declining / stable

    @property
    def total_content(self) -> int:
        return sum(1 for c in self.classifications if c.is_content)

    @property
    def total_overhead(self) -> int:
        return sum(1 for c in self.classifications if c.is_overhead)

    @property
    def total_unknown(self) -> int:
        return sum(1 for c in self.classifications if c.label == "unknown")


# ---------------------------------------------------------------------------
# Core functions
# ---------------------------------------------------------------------------

def classify_stroke(kind: str) -> str:
    """Classify a stroke kind as 'content', 'overhead', or 'unknown'.

    >>> classify_stroke("note")
    'content'
    >>> classify_stroke("catch-up")
    'overhead'
    >>> classify_stroke("something_new")
    'unknown'
    """
    kind_lower = kind.lower().strip()
    if kind_lower in CONTENT_KINDS:
        return "content"
    if kind_lower in OVERHEAD_KINDS:
        return "overhead"
    return "unknown"


def classify_economy(score: float) -> str:
    """Classify an economy score into a label.

    >>> classify_economy(0.9)
    'lean'
    >>> classify_economy(0.7)
    'healthy'
    >>> classify_economy(0.5)
    'bloated'
    >>> classify_economy(0.2)
    'wasteful'
    """
    if score >= 0.80:
        return "lean"
    if score >= 0.60:
        return "healthy"
    if score >= 0.40:
        return "bloated"
    return "wasteful"


def _extract_kind(stroke: Any) -> str:
    """Extract the kind field from a stroke (dict or object)."""
    if isinstance(stroke, dict):
        return str(stroke.get("kind", ""))
    return str(getattr(stroke, "kind", ""))


def _extract_text(stroke: Any) -> str:
    """Extract a text preview from a stroke."""
    if isinstance(stroke, dict):
        text = str(stroke.get("text", ""))
    else:
        text = str(getattr(stroke, "text", ""))
    return text[:80] if text else ""


def classify_strokes(strokes: Sequence[Any]) -> List[StrokeClassification]:
    """Classify each stroke in a sequence.

    Returns a list of StrokeClassification objects, one per stroke.
    """
    results = []
    for i, stroke in enumerate(strokes):
        kind = _extract_kind(stroke)
        label = classify_stroke(kind)
        preview = _extract_text(stroke)
        results.append(StrokeClassification(
            index=i,
            kind=kind,
            label=label,
            text_preview=preview,
        ))
    return results


def compute_window(
    classifications: List[StrokeClassification],
    start: int,
    size: int,
) -> EconomyWindow:
    """Compute economy for a window of classified strokes.

    Parameters
    ----------
    classifications : list of StrokeClassification
    start : starting index in the classifications list
    size : number of strokes in the window

    Returns
    -------
    EconomyWindow
    """
    end = min(start + size, len(classifications))
    window = classifications[start:end]

    content = sum(1 for c in window if c.is_content)
    overhead = sum(1 for c in window if c.is_overhead)
    unknown = sum(1 for c in window if c.label == "unknown")

    return EconomyWindow(
        start_index=start,
        end_index=end,
        content_count=content,
        overhead_count=overhead,
        unknown_count=unknown,
    )


def detect_trend(windows: List[EconomyWindow]) -> str:
    """Detect whether economy is improving, declining, or stable.

    Uses a simple comparison: average score of the last third vs the
    first third of windows.

    Returns
    -------
    str : 'improving', 'declining', or 'stable'
    """
    if len(windows) < 3:
        return "stable"

    third = max(1, len(windows) // 3)
    early = windows[:third]
    late = windows[-third:]

    early_avg = statistics.mean(w.economy_score for w in early)
    late_avg = statistics.mean(w.economy_score for w in late)

    delta = late_avg - early_avg

    if delta > 0.05:
        return "improving"
    if delta < -0.05:
        return "declining"
    return "stable"


def analyse(
    strokes: Sequence[Any],
    window_size: int = DEFAULT_WINDOW_SIZE,
) -> EconomyResult:
    """Run full economy analysis on a sequence of strokes.

    Parameters
    ----------
    strokes : sequence of dicts or objects with 'kind' and 'text' fields
    window_size : number of strokes per analysis window

    Returns
    -------
    EconomyResult
    """
    if not strokes:
        return EconomyResult(overall_score=0.0, overall_label="wasteful", trend="stable")

    classifications = classify_strokes(strokes)

    # Build windows
    windows = []
    for start in range(0, len(classifications), window_size):
        w = compute_window(classifications, start, window_size)
        if w.total > 0:
            windows.append(w)

    # Overall score
    total_content = sum(1 for c in classifications if c.is_content)
    total_overhead = sum(1 for c in classifications if c.is_overhead)
    denominator = total_content + total_overhead
    overall_score = (total_content / denominator) if denominator > 0 else 0.0

    trend = detect_trend(windows)

    return EconomyResult(
        windows=windows,
        classifications=classifications,
        overall_score=overall_score,
        overall_label=classify_economy(overall_score),
        trend=trend,
    )


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def economy_report(result: EconomyResult) -> str:
    """Generate a human-readable economy report.

    Parameters
    ----------
    result : EconomyResult from analyse()

    Returns
    -------
    str : formatted report
    """
    lines = [
        f"stroke economy: {result.overall_label} ({result.overall_score:.1%})",
        f"  content:  {result.total_content}",
        f"  overhead: {result.total_overhead}",
        f"  unknown:  {result.total_unknown}",
        f"  trend:    {result.trend}",
    ]

    if result.windows:
        lines.append(f"  windows:  {len(result.windows)}")
        for i, w in enumerate(result.windows):
            lines.append(
                f"    [{i}] strokes {w.start_index}–{w.end_index - 1}: "
                f"{w.economy_score:.1%} ({w.classification}) "
                f"c={w.content_count} o={w.overhead_count} u={w.unknown_count}"
            )

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    """Quick demo with synthetic data."""
    import random
    random.seed(42)

    kinds_pool = list(CONTENT_KINDS) + list(OVERHEAD_KINDS)
    strokes = []
    for i in range(200):
        kind = random.choice(kinds_pool)
        strokes.append({"kind": kind, "text": f"stroke {i}: sample text"})

    result = analyse(strokes, window_size=50)
    print(economy_report(result))


if __name__ == "__main__":
    main()
