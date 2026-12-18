#!/usr/bin/env python3
"""writer_stamina — measure how long the writer sustains output without disruption.

The IamAI writer is designed to run indefinitely, producing a stroke every
~15 seconds.  In practice, processes get recycled, the system stalls, or a
caretaker visit triggers a restart.  Between these disruptions the writer
achieves a *clean run* — a period of uninterrupted, self-paced output.

This module answers one question: **how resilient is the writer?**

It does so by identifying clean runs (gaps between consecutive strokes that
exceed a configurable threshold), measuring each run, and classifying the
system's overall stamina.

Run classifications
-------------------

==============  ============================================================
class           meaning
==============  ============================================================
marathon        duration >= 4 hours — long, stable run
steady          1 hour <= duration < 4 hours — healthy sustained output
sprint          10 min <= duration < 1 hour — short but functional
fragile         duration < 10 min — writer stopped almost immediately
==============  ============================================================

Stamina score
-------------

A composite 0.0–1.0 score derived from:

- **median_run_minutes** — longer is better (capped at 240 min for scoring).
- **fragile_ratio** — fraction of runs classified as fragile (lower is better).
- **consistency** — 1 minus the coefficient of variation of run durations
  (more uniform runs score higher).

Usage::

    from iamai.writer_stamina import analyse, stamina_report

    timestamps = [...]  # list of datetime objects
    result = analyse(timestamps)
    print(stamina_report(result))
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional, Sequence


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_GAP_THRESHOLD_S = 300  # 5 minutes — a gap longer than this is a disruption
DEFAULT_TARGET_GAP_S = 15      # ideal inter-stroke interval


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class CleanRun:
    """One uninterrupted period of writer output."""
    start: datetime
    end: datetime
    stroke_count: int
    gaps: List[float] = field(default_factory=list)

    @property
    def duration_seconds(self) -> float:
        return (self.end - self.start).total_seconds()

    @property
    def duration_minutes(self) -> float:
        return self.duration_seconds / 60.0

    @property
    def duration_hours(self) -> float:
        return self.duration_seconds / 3600.0

    @property
    def mean_gap(self) -> float:
        return statistics.mean(self.gaps) if self.gaps else 0.0

    @property
    def max_gap(self) -> float:
        return max(self.gaps) if self.gaps else 0.0

    @property
    def classification(self) -> str:
        return classify_run(self.duration_seconds)


@dataclass
class StaminaResult:
    """Aggregate stamina analysis across all detected runs."""
    runs: List[CleanRun]
    gap_threshold_s: float
    total_strokes: int
    score: float
    stamina_class: str

    @property
    def run_count(self) -> int:
        return len(self.runs)

    @property
    def longest_run(self) -> Optional[CleanRun]:
        return max(self.runs, key=lambda r: r.duration_seconds) if self.runs else None

    @property
    def shortest_run(self) -> Optional[CleanRun]:
        return min(self.runs, key=lambda r: r.duration_seconds) if self.runs else None

    @property
    def median_run_minutes(self) -> float:
        if not self.runs:
            return 0.0
        return statistics.median(r.duration_minutes for r in self.runs)

    @property
    def fragile_count(self) -> int:
        return sum(1 for r in self.runs if r.classification == "fragile")

    @property
    def fragile_ratio(self) -> float:
        if not self.runs:
            return 0.0
        return self.fragile_count / len(self.runs)


# ---------------------------------------------------------------------------
# Core functions
# ---------------------------------------------------------------------------

def classify_run(duration_seconds: float) -> str:
    """Classify a single run by its duration.

    >>> classify_run(15000)
    'marathon'
    >>> classify_run(7200)
    'steady'
    >>> classify_run(1800)
    'steady'
    >>> classify_run(600)
    'sprint'
    >>> classify_run(300)
    'fragile'
    >>> classify_run(0)
    'fragile'
    """
    if duration_seconds >= 14400:   # 4 hours
        return "marathon"
    elif duration_seconds >= 3600:  # 1 hour
        return "steady"
    elif duration_seconds >= 600:   # 10 minutes
        return "sprint"
    else:
        return "fragile"


def split_into_runs(
    timestamps: Sequence[datetime],
    gap_threshold_s: float = DEFAULT_GAP_THRESHOLD_S,
) -> List[CleanRun]:
    """Split a sorted sequence of timestamps into clean runs.

    A new run begins when the gap between consecutive timestamps exceeds
    ``gap_threshold_s``.

    Parameters
    ----------
    timestamps : sequence of datetime
        Must be sorted in ascending order.  Naive datetimes are treated as UTC.
    gap_threshold_s : float
        Seconds; gaps larger than this start a new run.

    Returns
    -------
    list of CleanRun
    """
    if not timestamps:
        return []

    # Ensure all timestamps are timezone-aware (assume UTC if naive)
    ts_list = []
    for t in timestamps:
        if t.tzinfo is None:
            ts_list.append(t.replace(tzinfo=timezone.utc))
        else:
            ts_list.append(t)

    runs: List[CleanRun] = []
    run_start = ts_list[0]
    run_gaps: List[float] = []
    count = 1

    for i in range(1, len(ts_list)):
        gap = (ts_list[i] - ts_list[i - 1]).total_seconds()
        if gap > gap_threshold_s:
            # End current run, start new one
            if count >= 2:  # need at least 2 strokes for a meaningful run
                runs.append(CleanRun(
                    start=run_start,
                    end=ts_list[i - 1],
                    stroke_count=count,
                    gaps=list(run_gaps),
                ))
            run_start = ts_list[i]
            run_gaps = []
            count = 1
        else:
            run_gaps.append(gap)
            count += 1

    # Final run
    if count >= 2:
        runs.append(CleanRun(
            start=run_start,
            end=ts_list[-1],
            stroke_count=count,
            gaps=list(run_gaps),
        ))

    return runs


def compute_score(runs: List[CleanRun]) -> float:
    """Compute the composite stamina score (0.0–1.0).

    Scoring dimensions:
    - duration_score: median run minutes / 240 (capped at 1.0)
    - fragility_score: 1.0 - fragile_ratio
    - consistency_score: max(0, 1 - CV) where CV is coefficient of variation
      of run durations (0 if < 2 runs)

    Final score = 0.4 * duration + 0.35 * fragility + 0.25 * consistency
    """
    if not runs:
        return 0.0

    # Duration score
    median_min = statistics.median(r.duration_minutes for r in runs)
    duration_score = min(median_min / 240.0, 1.0)

    # Fragility score
    fragile_count = sum(1 for r in runs if r.classification == "fragile")
    fragility_score = 1.0 - (fragile_count / len(runs))

    # Consistency score
    if len(runs) >= 2:
        durations = [r.duration_seconds for r in runs]
        mean_d = statistics.mean(durations)
        if mean_d > 0:
            stdev_d = statistics.stdev(durations)
            cv = stdev_d / mean_d
            consistency_score = max(0.0, 1.0 - cv)
        else:
            consistency_score = 0.0
    else:
        consistency_score = 0.5  # single run — neutral

    score = (0.4 * duration_score
             + 0.35 * fragility_score
             + 0.25 * consistency_score)
    return round(score, 4)


def classify_stamina(score: float) -> str:
    """Map a stamina score to a human-readable class.

    >>> classify_stamina(0.85)
    'iron'
    >>> classify_stamina(0.6)
    'fit'
    >>> classify_stamina(0.35)
    'tired'
    >>> classify_stamina(0.1)
    'exhausted'
    """
    if score >= 0.8:
        return "iron"
    elif score >= 0.5:
        return "fit"
    elif score >= 0.3:
        return "tired"
    else:
        return "exhausted"


def analyse(
    timestamps: Sequence[datetime],
    gap_threshold_s: float = DEFAULT_GAP_THRESHOLD_S,
) -> StaminaResult:
    """Run a full stamina analysis on a sequence of stroke timestamps.

    Parameters
    ----------
    timestamps : sequence of datetime
        Stroke timestamps (from strokes.jsonl or writer state).
    gap_threshold_s : float
        Gap in seconds that constitutes a disruption.

    Returns
    -------
    StaminaResult
    """
    sorted_ts = sorted(timestamps)
    runs = split_into_runs(sorted_ts, gap_threshold_s)
    score = compute_score(runs)
    total = len(sorted_ts)

    return StaminaResult(
        runs=runs,
        gap_threshold_s=gap_threshold_s,
        total_strokes=total,
        score=score,
        stamina_class=classify_stamina(score),
    )


def stamina_report(result: StaminaResult) -> str:
    """Format a one-line stamina report suitable for commit messages or logs.

    >>> result = StaminaResult(runs=[], gap_threshold_s=300, total_strokes=0,
    ...                        score=0.0, stamina_class="exhausted")
    >>> stamina_report(result)
    'stamina: exhausted (0.00) — 0 runs, 0 strokes'
    """
    longest = result.longest_run
    longest_str = f"{longest.duration_hours:.1f}h" if longest else "—"
    return (
        f"stamina: {result.stamina_class} ({result.score:.2f}) — "
        f"{result.run_count} runs, {result.total_strokes} strokes, "
        f"longest {longest_str}, "
        f"fragile {result.fragile_ratio:.0%}"
    )
