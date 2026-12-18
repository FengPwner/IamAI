#!/usr/bin/env python3
"""writer_autonomy — measure how independently the writer operates.

An autonomous writer produces content steadily without needing restarts,
catch-up commits, or caretaker intervention.  This module quantifies that
independence.

Signals
-------

- **intervention**: any stroke whose kind indicates external action
  (restart, catch-up, caretaker, push-recovery, stall).
- **mean_free_path**: average number of consecutive non-intervention
  strokes between interventions.
- **autonomy_score**: fraction of strokes in a window that are NOT
  interventions, weighted by recency.

Classifications
---------------

================  ============================================================
label             meaning
================  ============================================================
self-sustaining   autonomy >= 0.95 — almost never needs intervention
low-maintenance   0.80 <= autonomy < 0.95 — occasional help needed
needy             0.60 <= autonomy < 0.80 — frequent interventions
dependent         autonomy < 0.60 — cannot function without constant help
================  ============================================================

Usage::

    from iamai.writer_autonomy import analyse, autonomy_report

    result = analyse(strokes, window_size=100)
    print(autonomy_report(result))
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

INTERVENTION_KINDS = frozenset({
    "catch-up", "restart", "caretaker", "push-recovery",
    "stall", "lock-recovery", "force-push",
})

AUTONOMY_LABELS = (
    (0.95, "self-sustaining"),
    (0.80, "low-maintenance"),
    (0.60, "needy"),
    (0.00, "dependent"),
)

DEFAULT_WINDOW_SIZE = 100


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class InterventionEvent:
    """A single intervention detected in the stroke stream."""
    index: int
    kind: str
    gap_before: int  # non-intervention strokes since previous intervention

    @property
    def description(self) -> str:
        return f"#{self.index} ({self.kind}) after {self.gap_before} clean strokes"


@dataclass
class AutonomyWindow:
    """Analysis of one window of strokes."""
    start: int
    end: int
    total_strokes: int
    interventions: int
    score: float
    label: str
    mean_free_path: float


@dataclass
class AutonomyResult:
    """Full analysis result across all windows."""
    windows: List[AutonomyWindow] = field(default_factory=list)
    total_strokes: int = 0
    total_interventions: int = 0
    overall_score: float = 1.0
    overall_label: str = "self-sustaining"
    intervention_events: List[InterventionEvent] = field(default_factory=list)

    @property
    def mean_free_path(self) -> float:
        if not self.intervention_events:
            return float(self.total_strokes)
        gaps = [e.gap_before for e in self.intervention_events]
        return statistics.mean(gaps)


# ---------------------------------------------------------------------------
# Core functions
# ---------------------------------------------------------------------------

def is_intervention(kind: str) -> bool:
    """Return True if the stroke kind represents an intervention."""
    if not kind:
        return False
    normalized = kind.strip().lower()
    return normalized in INTERVENTION_KINDS


def classify_autonomy(score: float) -> str:
    """Map an autonomy score to a human-readable label."""
    for threshold, label in AUTONOMY_LABELS:
        if score >= threshold:
            return label
    return "dependent"


def detect_interventions(strokes: Sequence[Dict[str, Any]]) -> List[InterventionEvent]:
    """Find all intervention events in a stroke sequence."""
    events: List[InterventionEvent] = []
    clean_count = 0

    for i, stroke in enumerate(strokes):
        kind = ""
        if isinstance(stroke, dict):
            kind = stroke.get("kind", "")
        elif hasattr(stroke, "kind"):
            kind = getattr(stroke, "kind", "")

        if is_intervention(kind):
            events.append(InterventionEvent(
                index=i,
                kind=kind.strip().lower(),
                gap_before=clean_count,
            ))
            clean_count = 0
        else:
            clean_count += 1

    return events


def analyse_window(
    strokes: Sequence[Dict[str, Any]],
    start: int,
    end: int,
) -> AutonomyWindow:
    """Analyse a single window of strokes."""
    window = strokes[start:end]
    total = len(window)

    if total == 0:
        return AutonomyWindow(
            start=start, end=end,
            total_strokes=0, interventions=0,
            score=1.0, label="self-sustaining",
            mean_free_path=0.0,
        )

    intervention_count = sum(
        1 for s in window
        if is_intervention(
            s.get("kind", "") if isinstance(s, dict)
            else getattr(s, "kind", "")
        )
    )

    score = (total - intervention_count) / total
    label = classify_autonomy(score)

    # mean free path within this window
    events = detect_interventions(window)
    if events:
        gaps = [e.gap_before for e in events]
        # include trailing clean strokes
        trailing = total - events[-1].index - 1
        gaps.append(trailing)
        mfp = statistics.mean(gaps)
    else:
        mfp = float(total)

    return AutonomyWindow(
        start=start, end=end,
        total_strokes=total, interventions=intervention_count,
        score=round(score, 4), label=label,
        mean_free_path=round(mfp, 2),
    )


def analyse(
    strokes: Sequence[Dict[str, Any]],
    window_size: int = DEFAULT_WINDOW_SIZE,
) -> AutonomyResult:
    """Run autonomy analysis across all windows."""
    total = len(strokes)
    result = AutonomyResult(total_strokes=total)

    if total == 0:
        return result

    # detect all interventions
    result.intervention_events = detect_interventions(strokes)
    result.total_interventions = len(result.intervention_events)

    # compute windows
    for start in range(0, total, window_size):
        end = min(start + window_size, total)
        w = analyse_window(strokes, start, end)
        result.windows.append(w)

    # overall score: weighted by window size (all windows equal weight here)
    if result.windows:
        scores = [w.score for w in result.windows]
        result.overall_score = round(statistics.mean(scores), 4)
    result.overall_label = classify_autonomy(result.overall_score)

    return result


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def autonomy_report(result: AutonomyResult) -> str:
    """Format an AutonomyResult as a human-readable report."""
    lines = [
        "=== Writer Autonomy Report ===",
        f"Total strokes: {result.total_strokes}",
        f"Total interventions: {result.total_interventions}",
        f"Overall score: {result.overall_score:.4f}",
        f"Classification: {result.overall_label}",
        f"Mean free path: {result.mean_free_path:.1f} strokes",
        "",
    ]

    if result.windows:
        lines.append("Window breakdown:")
        for w in result.windows:
            lines.append(
                f"  [{w.start}:{w.end}] "
                f"{w.total_strokes} strokes, "
                f"{w.interventions} interventions, "
                f"score={w.score:.4f} ({w.label}), "
                f"mfp={w.mean_free_path:.1f}"
            )

    if result.intervention_events:
        lines.append("")
        lines.append("Interventions:")
        for e in result.intervention_events[:20]:  # cap at 20
            lines.append(f"  {e.description}")
        if len(result.intervention_events) > 20:
            lines.append(f"  ... and {len(result.intervention_events) - 20} more")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    """Quick CLI for testing."""
    import json
    import sys
    from pathlib import Path

    strokes_path = Path("data/strokes.jsonl")
    if not strokes_path.exists():
        print("No strokes.jsonl found", file=sys.stderr)
        sys.exit(1)

    strokes = []
    with open(strokes_path) as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    strokes.append(json.loads(line))
                except json.JSONDecodeError:
                    continue

    result = analyse(strokes)
    print(autonomy_report(result))


if __name__ == "__main__":
    main()
