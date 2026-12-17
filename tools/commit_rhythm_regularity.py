#!/usr/bin/env python3
"""commit_rhythm_regularity.py — score how evenly commits arrive over time.

problem:
  a healthy repo commits at a roughly steady cadence.  bursts and gaps
  both signal trouble: bursts mean backlog dumps, gaps mean stalls.
  but neither shows up in commit *count* — only in commit *timing*.

what this tool measures:
  given a sequence of commit timestamps, compute:
  - **mean_interval**: average seconds between commits
  - **stddev_interval**: spread of intervals (high = irregular)
  - **cv (coefficient of variation)**: stddev / mean; the core rhythm
    score.  cv < 0.5 is regular; 0.5–1.0 is variable; > 1.0 is erratic.
  - **max_gap_ratio**: longest gap / mean interval (outlier sensitivity)
  - **burst_count**: number of intervals < 10% of mean (backlog dumps)
  - **classification**: "regular", "variable", or "erratic"

  this is the git equivalent of heart-rate variability: a single number
  that tells you whether the patient is breathing steadily.

usage:
  python3 tools/commit_rhythm_regularity.py [--json] [--last N]
  --json        machine-readable output
  --last N      only analyze the most recent N commits (default: 100)

exit codes:
  0 — report generated
  1 — insufficient data (need ≥ 3 commits)
  2 — error
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent

THRESHOLD_REGULAR = 0.5
THRESHOLD_VARIABLE = 1.0


@dataclass
class RhythmReport:
    """Rhythm regularity analysis for a commit sequence."""

    commit_count: int
    mean_interval: float       # seconds
    stddev_interval: float     # seconds
    cv: float                  # coefficient of variation
    max_gap: float             # seconds
    max_gap_ratio: float       # max_gap / mean
    burst_count: int           # intervals < 10% of mean
    classification: str        # regular / variable / erratic

    def to_dict(self) -> dict:
        return {
            "commit_count": self.commit_count,
            "mean_interval_s": round(self.mean_interval, 1),
            "stddev_interval_s": round(self.stddev_interval, 1),
            "cv": round(self.cv, 3),
            "max_gap_s": round(self.max_gap, 1),
            "max_gap_ratio": round(self.max_gap_ratio, 2),
            "burst_count": self.burst_count,
            "classification": self.classification,
        }


def classify(cv: float) -> str:
    """Map coefficient of variation to a human-readable label."""
    if cv < THRESHOLD_REGULAR:
        return "regular"
    if cv < THRESHOLD_VARIABLE:
        return "variable"
    return "erratic"


def _mean(values: list[float]) -> float:
    if not values:
        return 0.0
    return sum(values) / len(values)


def _stddev(values: list[float], mean: float) -> float:
    if len(values) < 2:
        return 0.0
    variance = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
    return variance ** 0.5


def get_commit_timestamps(repo: Path, last_n: int) -> list[float]:
    """Return commit unix timestamps, newest first, up to last_n."""
    result = subprocess.run(
        ["git", "log", f"--max-count={last_n}", "--format=%ct"],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return []
    lines = [line.strip() for line in result.stdout.strip().split("\n") if line.strip()]
    return [float(ts) for ts in lines]


def analyze(timestamps: list[float]) -> RhythmReport:
    """Compute rhythm regularity from a sorted (newest-first) timestamp list."""
    if len(timestamps) < 3:
        raise ValueError("need at least 3 commits to measure rhythm")

    # intervals: timestamps are newest-first, so diff is positive
    intervals = []
    for i in range(len(timestamps) - 1):
        gap = timestamps[i] - timestamps[i + 1]
        if gap > 0:
            intervals.append(gap)

    if not intervals:
        raise ValueError("all commits have identical timestamps; no intervals to measure")

    mean = _mean(intervals)
    stddev = _stddev(intervals, mean)
    cv = stddev / mean if mean > 0 else float("inf")
    max_gap = max(intervals)
    max_gap_ratio = max_gap / mean if mean > 0 else float("inf")
    burst_threshold = mean * 0.1
    burst_count = sum(1 for iv in intervals if iv < burst_threshold)

    return RhythmReport(
        commit_count=len(timestamps),
        mean_interval=mean,
        stddev_interval=stddev,
        cv=cv,
        max_gap=max_gap,
        max_gap_ratio=max_gap_ratio,
        burst_count=burst_count,
        classification=classify(cv),
    )


def format_human(report: RhythmReport) -> str:
    """Pretty-print the report for terminal output."""
    lines = [
        f"commit rhythm regularity — {report.commit_count} commits analyzed",
        f"  mean interval:    {report.mean_interval:.0f}s ({report.mean_interval / 60:.1f} min)",
        f"  stddev:           {report.stddev_interval:.0f}s",
        f"  cv:               {report.cv:.3f}",
        f"  max gap:          {report.max_gap:.0f}s ({report.max_gap / 60:.1f} min) — {report.max_gap_ratio:.1f}× mean",
        f"  bursts:           {report.burst_count} intervals < 10% of mean",
        f"  classification:   {report.classification}",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="measure commit rhythm regularity")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--last", type=int, default=100, help="analyze last N commits")
    args = parser.parse_args()

    timestamps = get_commit_timestamps(REPO, args.last)
    if len(timestamps) < 3:
        print("error: insufficient commit history (need ≥ 3)", file=sys.stderr)
        return 1

    try:
        report = analyze(timestamps)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(format_human(report))

    return 0


if __name__ == "__main__":
    sys.exit(main())
