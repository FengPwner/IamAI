#!/usr/bin/env python3
"""caretaker_fatigue_index.py — measure whether caretaker interventions lose effectiveness over time.

A caretaker visits the repo periodically to fix issues, restart processes,
commit backlogs, and add new content. When the same issues recur faster
after each visit, or when visit impact shrinks (fewer problems resolved per
visit), it signals caretaker fatigue — the interventions are treating
symptoms but not root causes.

This tool analyzes the git log to find caretaker visit commits and measures
the interval between them, the commit delta per visit, and whether the
pattern shows learning (growing intervals = system stabilizing) or fatigue
(shrinking intervals = same issues recurring faster).

Usage:
    python3 tools/caretaker_fatigue_index.py                    # default: last 20 visits
    python3 tools/caretaker_fatigue_index.py --tail 10          # last 10 visits
    python3 tools/caretaker_fatigue_index.py --json             # machine-readable output
    python3 tools/caretaker_fatigue_index.py --threshold 0.6    # fatigue ratio alert level

Exit codes:
    0 — caretaker impact is stable or improving
    1 — fatigue ratio exceeds threshold (interventions losing effectiveness)
    2 — insufficient data (< 3 visits)

Metrics:
    visit_count        = number of caretaker visits analyzed
    mean_interval      = mean seconds between consecutive visits
    interval_trend     = slope of inter-visit intervals (positive = growing = good)
    fatigue_ratio      = proportion of shrinking intervals vs total
        0.0 = all intervals growing (learning), 1.0 = all shrinking (fatigue)
    recovery_sharpness = how quickly the system recovers after each visit
        measured as commits-until-next-issue / total-commits-since-visit
    label              = stabilizing | steady | fatigued | degrading
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

STABILIZING = "stabilizing"
STEADY = "steady"
FATIGUED = "fatigued"
DEGRADING = "degrading"

CARETAKER_PATTERN = re.compile(
    r"visit\s+\d+|caretaker|catch-up|process restart|auto.?recover",
    re.IGNORECASE,
)


@dataclass
class VisitRecord:
    """A single caretaker visit extracted from git log."""
    commit_hash: str
    timestamp: datetime
    message: str
    files_changed: int = 0


@dataclass
class FatigueResult:
    """Complete fatigue analysis result."""
    visit_count: int
    mean_interval: float
    interval_trend: float
    fatigue_ratio: float
    recovery_sharpness: float
    label: str
    visits: List[dict]


def get_caretaker_commits(repo_path: str = ".", limit: int = 500) -> List[dict]:
    """Fetch recent git commits and filter for caretaker-related ones."""
    try:
        result = subprocess.run(
            [
                "git", "log",
                f"--max-count={limit}",
                "--format=%H|%aI|%s",
            ],
            capture_output=True, text=True, cwd=repo_path, timeout=30,
        )
        if result.returncode != 0:
            return []
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return []

    commits = []
    for line in result.stdout.strip().split("\n"):
        if not line or "|" not in line:
            continue
        parts = line.split("|", 2)
        if len(parts) < 3:
            continue
        commit_hash, ts_str, message = parts
        if CARETAKER_PATTERN.search(message):
            try:
                ts = datetime.fromisoformat(ts_str)
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                commits.append({
                    "hash": commit_hash[:12],
                    "timestamp": ts,
                    "message": message,
                })
            except ValueError:
                continue
    return commits


def compute_visit_intervals(visits: List[VisitRecord]) -> List[float]:
    """Compute seconds between consecutive visits (newest-first order reversed)."""
    if len(visits) < 2:
        return []
    sorted_visits = sorted(visits, key=lambda v: v.timestamp)
    intervals = []
    for i in range(1, len(sorted_visits)):
        delta = (sorted_visits[i].timestamp - sorted_visits[i - 1].timestamp).total_seconds()
        intervals.append(max(0.0, delta))
    return intervals


def compute_interval_trend(intervals: List[float]) -> float:
    """Compute the linear slope of intervals over time (positive = growing)."""
    n = len(intervals)
    if n < 2:
        return 0.0
    x_mean = (n - 1) / 2.0
    y_mean = sum(intervals) / n
    numerator = sum((i - x_mean) * (y - y_mean) for i, y in enumerate(intervals))
    denominator = sum((i - x_mean) ** 2 for i in range(n))
    if denominator == 0:
        return 0.0
    return numerator / denominator


def compute_fatigue_ratio(intervals: List[float]) -> float:
    """Fraction of intervals that are shorter than their predecessor."""
    if len(intervals) < 2:
        return 0.0
    shrinking = sum(
        1 for i in range(1, len(intervals)) if intervals[i] < intervals[i - 1]
    )
    return shrinking / (len(intervals) - 1)


def compute_recovery_sharpness(intervals: List[float]) -> float:
    """How quickly the system settles after intervention.

    Ratio of the first post-visit interval to the mean interval.
    > 1.0 means recovery takes longer than average (bad).
    < 0.5 means the system bounced back quickly (good).
    """
    if len(intervals) < 3:
        return 1.0
    mean_iv = sum(intervals) / len(intervals)
    if mean_iv == 0:
        return 1.0
    # First interval after most recent visit
    return intervals[-1] / mean_iv


def classify_fatigue(fatigue_ratio: float, interval_trend: float) -> str:
    """Classify the caretaker's fatigue state."""
    if fatigue_ratio < 0.3 and interval_trend > 0:
        return STABILIZING
    elif fatigue_ratio < 0.5:
        return STEADY
    elif fatigue_ratio < 0.7:
        return FATIGUED
    else:
        return DEGRADING


def analyze_fatigue(
    repo_path: str = ".",
    tail: int = 20,
    threshold: float = 0.6,
) -> Optional[FatigueResult]:
    """Run the full fatigue analysis pipeline."""
    raw_commits = get_caretaker_commits(repo_path, limit=500)
    if not raw_commits:
        return None

    visits = [
        VisitRecord(
            commit_hash=c["hash"],
            timestamp=c["timestamp"],
            message=c["message"],
        )
        for c in raw_commits[:tail]
    ]

    if len(visits) < 3:
        return None

    intervals = compute_visit_intervals(visits)
    interval_trend = compute_interval_trend(intervals)
    fatigue_ratio = compute_fatigue_ratio(intervals)
    recovery_sharpness = compute_recovery_sharpness(intervals)
    mean_interval = sum(intervals) / len(intervals) if intervals else 0.0
    label = classify_fatigue(fatigue_ratio, interval_trend)

    return FatigueResult(
        visit_count=len(visits),
        mean_interval=round(mean_interval, 1),
        interval_trend=round(interval_trend, 2),
        fatigue_ratio=round(fatigue_ratio, 3),
        recovery_sharpness=round(recovery_sharpness, 3),
        label=label,
        visits=[
            {
                "hash": v.commit_hash,
                "at": v.timestamp.isoformat(),
                "message": v.message[:120],
            }
            for v in sorted(visits, key=lambda v: v.timestamp, reverse=True)
        ],
    )


def format_human(result: FatigueResult) -> str:
    """Format a human-readable fatigue report."""
    lines = [
        f"caretaker fatigue index — {result.visit_count} visits analyzed",
        f"  label:              {result.label}",
        f"  fatigue_ratio:      {result.fatigue_ratio:.3f}  "
        f"(0=learning, 1=fatigue)",
        f"  interval_trend:     {result.interval_trend:+.2f}s/visit  "
        f"(positive=growing gaps=good)",
        f"  mean_interval:      {result.mean_interval:.0f}s between visits",
        f"  recovery_sharpness: {result.recovery_sharpness:.2f}  "
        f"(<0.5=quick bounce, >1.0=slow recovery)",
        "",
        "  recent visits:",
    ]
    for v in result.visits[:5]:
        lines.append(f"    {v['hash']}  {v['at'][:19]}  {v['message'][:60]}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Measure caretaker fatigue")
    parser.add_argument("--tail", type=int, default=20, help="Number of visits to analyze")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--threshold", type=float, default=0.6, help="Fatigue ratio alert level")
    parser.add_argument("--repo", type=str, default=".", help="Repository path")
    args = parser.parse_args()

    result = analyze_fatigue(repo_path=args.repo, tail=args.tail, threshold=args.threshold)
    if result is None:
        print("insufficient caretaker visit data", file=sys.stderr)
        sys.exit(2)

    if args.json:
        print(json.dumps(asdict(result), indent=2, default=str))
    else:
        print(format_human(result))

    sys.exit(1 if result.fatigue_ratio >= args.threshold else 0)


if __name__ == "__main__":
    main()
