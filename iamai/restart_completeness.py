#!/usr/bin/env python3
"""restart_completeness — did the restart actually work?

When a caretaker restarts stalled processes, there's a critical gap
between "I ran the restart command" and "the system is healthy again."
The restart command can succeed (exit 0, PIDs assigned) while the
system remains degraded — one process crashes on its first operation,
the writer produces no strokes, the committer hits a lock file.

This module scores restart completeness on five dimensions:

======================  ===================================================
dimension               what it checks
======================  ===================================================
process_survival        are all expected PIDs still alive after N seconds?
first_stroke_latency    how quickly did the writer produce its first stroke?
first_commit_health     did the first post-restart commit succeed cleanly?
restall_absence         did anything die again within the observation window?
cadence_return          did stroke cadence return to pre-stall baseline?
======================  ===================================================

Each dimension scores 0–20; total is 0–100:

==========  ============================================================
score       meaning
==========  ============================================================
80–100      **clean** — all systems nominal, restart fully effective
60–79       **mostly_complete** — one minor issue, system functional
40–59       **partial** — some processes or functions lagging
20–39       **degraded** — significant recovery gaps
0–19        **failed** — immediate intervention needed
==========  ============================================================

Usage::

    from iamai.restart_completeness import score_restart, completeness_report

    result = score_restart(
        expected_pids={2144: "writer", 2145: "batch"},
        alive_check=lambda pid: True,   # your process check
        first_stroke_seconds=4,
        first_commit_ok=True,
        restall_count=0,
        post_cadence_ratio=0.95,
    )
    print(completeness_report(result))

written by QwenGo during caretaker visit 893, 2026-12-19
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from typing import Callable, Dict, Optional


# Thresholds for classification
CLEAN_THRESHOLD = 80
MOSTLY_COMPLETE_THRESHOLD = 60
PARTIAL_THRESHOLD = 40
DEGRADED_THRESHOLD = 20

# Dimension-specific thresholds
FIRST_STROKE_EXCELLENT = 10     # seconds
FIRST_STROKE_GOOD = 30
FIRST_STROKE_ACCEPTABLE = 120
FIRST_STROKE_SLOW = 300

CADENCE_RATIO_EXCELLENT = 0.90
CADENCE_RATIO_GOOD = 0.70
CADENCE_RATIO_ACCEPTABLE = 0.50


@dataclass
class DimensionScore:
    """Score for a single dimension of restart completeness."""
    name: str
    score: int          # 0–20
    max_score: int = 20
    detail: str = ""

    @property
    def ratio(self) -> float:
        return self.score / self.max_score if self.max_score else 0.0


@dataclass
class CompletenessResult:
    """Full restart completeness assessment."""
    dimensions: list  # List[DimensionScore]
    total: int = 0
    classification: str = ""

    def __post_init__(self):
        if not self.total:
            self.total = sum(d.score for d in self.dimensions)
        if not self.classification:
            self.classification = classify(self.total)


def classify(total: int) -> str:
    """Classify a completeness score."""
    if total >= CLEAN_THRESHOLD:
        return "clean"
    elif total >= MOSTLY_COMPLETE_THRESHOLD:
        return "mostly_complete"
    elif total >= PARTIAL_THRESHOLD:
        return "partial"
    elif total >= DEGRADED_THRESHOLD:
        return "degraded"
    else:
        return "failed"


def _remedy(classification: str) -> str:
    """Suggest action based on classification."""
    return {
        "clean": "no action needed — restart was fully effective",
        "mostly_complete": "monitor for 5 minutes; the minor gap may self-heal",
        "partial": "check logs for the lagging component; consider targeted restart",
        "degraded": "immediate investigation needed; likely a systemic issue",
        "failed": "restart did not take effect; check for lock files, port conflicts, or resource exhaustion",
    }.get(classification, "unknown classification")


def score_process_survival(
    expected_pids: Dict[int, str],
    alive_check: Callable[[int], bool],
) -> DimensionScore:
    """Score whether all expected processes are still alive.

    20: all alive
    10: majority alive (writer up but batch down, or vice versa)
    0:  none alive — restart completely failed
    """
    if not expected_pids:
        return DimensionScore("process_survival", 0, detail="no expected PIDs provided")

    alive = sum(1 for pid in expected_pids if alive_check(pid))
    total = len(expected_pids)
    ratio = alive / total

    if ratio == 1.0:
        score = 20
        detail = f"all {total} process(es) alive"
    elif ratio >= 0.5:
        score = 10
        dead = [expected_pids[pid] for pid in expected_pids if not alive_check(pid)]
        detail = f"{alive}/{total} alive; missing: {', '.join(dead)}"
    else:
        score = 0
        detail = f"0/{total} processes survived"

    return DimensionScore("process_survival", score, detail=detail)


def score_first_stroke(seconds: Optional[float]) -> DimensionScore:
    """Score how quickly the first stroke appeared after restart.

    20: < 10s (immediate)
    15: 10–30s (fast)
    10: 30–120s (acceptable)
    5:  120–300s (slow, but arrived)
    0:  > 300s or None (never arrived)
    """
    if seconds is None:
        return DimensionScore("first_stroke_latency", 0, detail="no stroke observed")

    if seconds < FIRST_STROKE_EXCELLENT:
        score = 20
    elif seconds < FIRST_STROKE_GOOD:
        score = 15
    elif seconds < FIRST_STROKE_ACCEPTABLE:
        score = 10
    elif seconds < FIRST_STROKE_SLOW:
        score = 5
    else:
        score = 0

    return DimensionScore("first_stroke_latency", score, detail=f"{seconds:.0f}s to first stroke")


def score_first_commit(ok: Optional[bool], clean: bool = True) -> DimensionScore:
    """Score the health of the first post-restart commit.

    20: commit succeeded cleanly (no conflicts, no retries)
    10: commit succeeded but needed a retry or conflict resolution
    5:  commit attempted but failed (retryable)
    0:  no commit attempted or commit permanently failed
    """
    if ok is None:
        return DimensionScore("first_commit_health", 0, detail="no commit observed yet")
    if not ok:
        return DimensionScore("first_commit_health", 5, detail="first commit failed (retryable)")
    if ok and clean:
        return DimensionScore("first_commit_health", 20, detail="clean commit, no conflicts")
    return DimensionScore("first_commit_health", 10, detail="commit succeeded with conflict resolution")


def score_restall_absence(restall_count: int, window_seconds: float = 600) -> DimensionScore:
    """Score whether processes stayed alive during the observation window.

    20: zero re-stalls
    10: one re-stall (might be transient)
    0:  two or more re-stalls (systemic issue)
    """
    if restall_count == 0:
        return DimensionScore(
            "restall_absence", 20,
            detail=f"no re-stalls in {window_seconds:.0f}s window"
        )
    elif restall_count == 1:
        return DimensionScore(
            "restall_absence", 10,
            detail=f"1 re-stall in {window_seconds:.0f}s — may be transient"
        )
    else:
        return DimensionScore(
            "restall_absence", 0,
            detail=f"{restall_count} re-stalls in {window_seconds:.0f}s — systemic issue likely"
        )


def score_cadence_return(ratio: Optional[float]) -> DimensionScore:
    """Score whether cadence returned to pre-stall baseline.

    ratio = post-restart cadence / pre-stall cadence (1.0 = identical)

    20: ratio >= 0.90 (cadence fully recovered)
    15: ratio >= 0.70 (mostly recovered)
    10: ratio >= 0.50 (partial recovery)
    5:  ratio > 0 (weak recovery)
    0:  ratio is None or 0 (no cadence observed)
    """
    if ratio is None or ratio <= 0:
        return DimensionScore("cadence_return", 0, detail="no post-restart cadence data")

    if ratio >= CADENCE_RATIO_EXCELLENT:
        score = 20
    elif ratio >= CADENCE_RATIO_GOOD:
        score = 15
    elif ratio >= CADENCE_RATIO_ACCEPTABLE:
        score = 10
    else:
        score = 5

    return DimensionScore("cadence_return", score, detail=f"cadence ratio {ratio:.2f}")


def score_restart(
    expected_pids: Dict[int, str],
    alive_check: Callable[[int], bool],
    first_stroke_seconds: Optional[float] = None,
    first_commit_ok: Optional[bool] = None,
    first_commit_clean: bool = True,
    restall_count: int = 0,
    observation_window: float = 600,
    post_cadence_ratio: Optional[float] = None,
) -> CompletenessResult:
    """Score all dimensions and produce a completeness result."""
    dims = [
        score_process_survival(expected_pids, alive_check),
        score_first_stroke(first_stroke_seconds),
        score_first_commit(first_commit_ok, first_commit_clean),
        score_restall_absence(restall_count, observation_window),
        score_cadence_return(post_cadence_ratio),
    ]
    return CompletenessResult(dimensions=dims)


def completeness_report(result: CompletenessResult) -> str:
    """Format a human-readable restart completeness report."""
    lines = [
        f"restart completeness: {result.total}/100 ({result.classification})",
        "",
        "dimensions:",
    ]
    for d in result.dimensions:
        bar = "█" * d.score + "░" * (d.max_score - d.score)
        lines.append(f"  {d.name:25s} [{bar}] {d.score:2d}/{d.max_score}  {d.detail}")

    lines.append("")
    lines.append(f"remedy: {_remedy(result.classification)}")
    return "\n".join(lines)


def completeness_json(result: CompletenessResult) -> str:
    """Serialize result as JSON for programmatic consumption."""
    return json.dumps({
        "total": result.total,
        "classification": result.classification,
        "remedy": _remedy(result.classification),
        "dimensions": [
            {
                "name": d.name,
                "score": d.score,
                "max_score": d.max_score,
                "detail": d.detail,
            }
            for d in result.dimensions
        ],
    }, indent=2)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="score restart completeness")
    parser.add_argument("--pids", nargs="+", type=int, default=[],
                        help="expected PIDs to check")
    parser.add_argument("--names", nargs="+", default=[],
                        help="names corresponding to PIDs")
    parser.add_argument("--first-stroke", type=float, default=None,
                        help="seconds to first stroke after restart")
    parser.add_argument("--commit-ok", action="store_true",
                        help="first commit succeeded")
    parser.add_argument("--commit-dirty", action="store_true",
                        help="first commit had conflicts")
    parser.add_argument("--restalls", type=int, default=0,
                        help="number of re-stalls observed")
    parser.add_argument("--window", type=float, default=600,
                        help="observation window in seconds")
    parser.add_argument("--cadence-ratio", type=float, default=None,
                        help="post/pre cadence ratio (0-1)")
    parser.add_argument("--json", action="store_true",
                        help="output JSON instead of human-readable")
    args = parser.parse_args()

    import os

    pids = {}
    for i, pid in enumerate(args.pids):
        name = args.names[i] if i < len(args.names) else f"process-{pid}"
        pids[pid] = name

    def check_alive(pid: int) -> bool:
        try:
            os.kill(pid, 0)
            return True
        except (OSError, ProcessLookupError):
            return False

    result = score_restart(
        expected_pids=pids,
        alive_check=check_alive,
        first_stroke_seconds=args.first_stroke,
        first_commit_ok=args.commit_ok if args.commit_ok else None,
        first_commit_clean=not args.commit_dirty,
        restall_count=args.restalls,
        observation_window=args.window,
        post_cadence_ratio=args.cadence_ratio,
    )

    if args.json:
        print(completeness_json(result))
    else:
        print(completeness_report(result))

    sys.exit(0 if result.total >= MOSTLY_COMPLETE_THRESHOLD else 1)
