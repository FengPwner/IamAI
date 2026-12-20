#!/usr/bin/env python3
"""commit_window_classifier.py — classify hourly time windows by commit activity.

The IamAI writer-batch pipeline runs 24/7.  Its commit rate isn't uniform:
some hours are highly active (writer producing strokes, batch committing),
some are idle (container recycled, processes stalled), and some show burst
patterns (recovery catch-up after a gap).

This tool segments the last N hours into fixed-width windows and classifies
each window into one of five categories:

  - **active:**    ≥ 3 commits spread across the window (healthy cadence)
  - **burst:**     ≥ 3 commits but > 60% arrived in the first quarter
                   (catch-up behaviour after a stall or restart)
  - **quiet:**     1-2 commits (writer running slowly or near-stalled)
  - **idle:**      0 commits (processes down or container recycled)
  - **recovery:**  commits present AND preceded by an idle window
                   (restart boundary — first commits after silence)

The classification helps caretaker visits understand *when* the repo was
healthy versus when it needed intervention.

Usage:
    python3 tools/commit_window_classifier.py
    python3 tools/commit_window_classifier.py --hours 48 --bucket 30
    python3 tools/commit_window_classifier.py --json

Exit codes:
    0 — analysis complete
    1 — git error or not a repo
    2 — unexpected error
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import List, Dict, Any

REPO = Path(__file__).resolve().parent.parent

# Classification labels
ACTIVE = "active"
BURST = "burst"
QUIET = "quiet"
IDLE = "idle"
RECOVERY = "recovery"

# Thresholds
ACTIVE_MIN_COMMITS = 3
BURST_CONCENTRATION = 0.60  # 60% in first quarter


def get_commit_timestamps(repo_path: Path, hours: float) -> List[datetime]:
    """Get commit timestamps from git log within the time window.

    Returns a list of timezone-aware datetime objects, sorted oldest first.
    """
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    since_str = since.strftime("%Y-%m-%dT%H:%M:%S")

    result = subprocess.run(
        ["git", "log", f"--since={since_str}", "--format=%aI", "--reverse"],
        capture_output=True, text=True, cwd=str(repo_path),
    )
    if result.returncode != 0:
        return []

    timestamps = []
    for line in result.stdout.strip().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            dt = datetime.fromisoformat(line)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            timestamps.append(dt)
        except (ValueError, TypeError):
            continue
    return timestamps


def build_windows(hours: float, bucket_minutes: int,
                  now: datetime | None = None) -> List[Dict[str, Any]]:
    """Build empty time windows covering the last `hours` hours.

    Each window is a dict with:
      - start: datetime (inclusive)
      - end:   datetime (exclusive)
      - commits: list of commit timestamps (initially empty)
    """
    if now is None:
        now = datetime.now(timezone.utc)
    window_start = now - timedelta(hours=hours)
    # Align to bucket boundary
    minute = window_start.minute
    aligned_minute = (minute // bucket_minutes) * bucket_minutes
    window_start = window_start.replace(
        minute=aligned_minute, second=0, microsecond=0
    )

    windows = []
    current = window_start
    while current < now:
        window_end = current + timedelta(minutes=bucket_minutes)
        windows.append({
            "start": current,
            "end": window_end,
            "commits": [],
        })
        current = window_end
    return windows


def assign_commits_to_windows(
    windows: List[Dict[str, Any]],
    commits: List[datetime],
) -> List[Dict[str, Any]]:
    """Place each commit into its corresponding time window."""
    commit_idx = 0
    for w in windows:
        start = w["start"]
        end = w["end"]
        while commit_idx < len(commits) and commits[commit_idx] < end:
            if commits[commit_idx] >= start:
                w["commits"].append(commits[commit_idx])
            commit_idx += 1
    return windows


def classify_window(
    window: Dict[str, Any],
    prev_window: Dict[str, Any] | None = None,
) -> str:
    """Classify a single time window by its commit pattern.

    Parameters:
        window:       dict with "commits" list
        prev_window:  the preceding window (for recovery detection)

    Returns one of: ACTIVE, BURST, QUIET, IDLE, RECOVERY
    """
    n = len(window["commits"])

    if n == 0:
        return IDLE

    # Recovery: commits present and previous window was idle
    if prev_window is not None and len(prev_window["commits"]) == 0:
        return RECOVERY

    if n < ACTIVE_MIN_COMMITS:
        return QUIET

    # Check burst concentration: are most commits in the first quarter?
    # Need at least 4 commits for a meaningful quarter-based analysis.
    if n >= 4:
        first_commit = window["commits"][0]
        last_commit = window["commits"][-1]
        total_span = (last_commit - first_commit).total_seconds()
        if total_span > 0:
            quarter_time = total_span / 4.0
            first_quarter_count = sum(
                1 for c in window["commits"]
                if (c - first_commit).total_seconds() <= quarter_time
            )
            concentration = first_quarter_count / n
            if concentration >= BURST_CONCENTRATION:
                return BURST

    return ACTIVE


def analyse(
    repo_path: Path | None = None,
    hours: float = 24.0,
    bucket_minutes: int = 60,
) -> List[Dict[str, Any]]:
    """Run the full window classification analysis.

    Returns a list of dicts, one per window, with keys:
      start, end, commit_count, classification
    """
    if repo_path is None:
        repo_path = REPO

    commits = get_commit_timestamps(repo_path, hours)
    windows = build_windows(hours, bucket_minutes)
    assign_commits_to_windows(windows, commits)

    results = []
    prev = None
    for w in windows:
        label = classify_window(w, prev)
        results.append({
            "start": w["start"].isoformat(),
            "end": w["end"].isoformat(),
            "commit_count": len(w["commits"]),
            "classification": label,
        })
        prev = w

    return results


def format_table(results: List[Dict[str, Any]]) -> str:
    """Format results as a human-readable table."""
    if not results:
        return "No windows to display."

    lines = []
    header = f"{'Window':>24s}  {'Commits':>7s}  {'Class':>10s}"
    lines.append(header)
    lines.append("-" * len(header))

    for r in results:
        start = r["start"]
        # Show just HH:MM for readability
        try:
            dt = datetime.fromisoformat(start)
            time_str = dt.strftime("%m-%d %H:%M")
        except (ValueError, TypeError):
            time_str = start[:16]
        lines.append(
            f"{time_str:>24s}  {r['commit_count']:>7d}  {r['classification']:>10s}"
        )

    # Summary
    from collections import Counter
    counts = Counter(r["classification"] for r in results)
    total = len(results)
    lines.append("")
    lines.append(f"Total windows: {total}")
    for label in [ACTIVE, BURST, QUIET, IDLE, RECOVERY]:
        c = counts.get(label, 0)
        pct = (c / total * 100) if total > 0 else 0
        lines.append(f"  {label:>10s}: {c:>3d}  ({pct:.0f}%)")

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Classify time windows by commit activity pattern."
    )
    parser.add_argument(
        "--hours", type=float, default=24.0,
        help="Look back this many hours (default: 24)."
    )
    parser.add_argument(
        "--bucket", type=int, default=60,
        help="Window width in minutes (default: 60)."
    )
    parser.add_argument(
        "--json", action="store_true", dest="as_json",
        help="Output as JSON."
    )
    parser.add_argument(
        "--repo", type=str, default=None,
        help="Path to git repo (default: IamAI repo root)."
    )

    args = parser.parse_args()
    repo_path = Path(args.repo) if args.repo else REPO

    if not (repo_path / ".git").is_dir():
        print(f"Error: {repo_path} is not a git repository.", file=sys.stderr)
        return 1

    results = analyse(repo_path, args.hours, args.bucket)

    if args.as_json:
        print(json.dumps(results, indent=2))
    else:
        print(format_table(results))

    return 0


if __name__ == "__main__":
    sys.exit(main())
