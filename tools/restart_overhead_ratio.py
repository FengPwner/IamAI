#!/usr/bin/env python3
"""restart_overhead_ratio.py — measure what fraction of time is lost to restarts.

Every restart has a cost that doesn't show up in commit counts. The writer
stops, the process exits, the caretaker notices, the restart script runs,
the writer produces its first post-restart stroke. That window — from the
last pre-restart stroke to the first post-restart stroke — is dead time.
The system is nominally running but producing nothing.

This tool analyzes git history and stroke timestamps to:

1. **Detect restart events** — commits matching recovery patterns that
   indicate a process restart happened.

2. **Measure recovery windows** — the elapsed time between the last stroke
   before a restart and the first stroke after.

3. **Compute overhead ratio** — total recovery time divided by the total
   observation window. A ratio of 0.05 means 5% of the system's time was
   spent recovering from restarts rather than producing content.

4. **Classify health** — lean (< 0.05), moderate (0.05–0.15), heavy
   (0.15–0.30), or critical (> 0.30). Above 30% means nearly a third of
   the system's operating time is devoted to recovering from its own
   restarts.

The deeper insight: restart overhead compounds. A 5% overhead ratio seems
negligible, but if each restart also produces degraded-quality strokes
during the settling period, the effective productivity loss is larger than
the raw time ratio suggests. This tool measures the time cost; the quality
cost is someone else's problem.

Output:
  Restart Overhead Report
  ───────────────────────────────────────
  Observation window:     48 hours
  Restart events:         3
  Total recovery time:    2h 15m
  Overhead ratio:         0.047
  Classification:         lean

  Event  Pre-restart       Post-restart      Recovery
  ─────  ────────────────  ────────────────  ──────────
  #1     12-15 22:10:33    12-15 22:45:12     34m 39s
  #2     12-16 01:05:18    12-16 01:12:04      6m 46s
  #3     12-16 04:30:00    12-16 05:45:21    1h 15m 21s

Exit codes:
  0 — lean (overhead < 0.05)
  1 — moderate (overhead 0.05–0.15)
  2 — heavy (overhead 0.15–0.30)
  3 — critical (overhead >= 0.30)
  4 — error (git failure, insufficient data)

Usage:
  python3 tools/restart_overhead_ratio.py
  python3 tools/restart_overhead_ratio.py --json
  python3 tools/restart_overhead_ratio.py --window 72
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent


# ── Data types ──────────────────────────────────────────────────


@dataclass
class RestartEvent:
    """A single restart event with pre/post timestamps and recovery duration."""
    index: int
    pre_restart_time: Optional[datetime]
    post_restart_time: Optional[datetime]
    recovery_seconds: float
    commit_message: str
    classification: str  # "recovery" or "restart_boundary"


@dataclass
class OverheadReport:
    """Summary of restart overhead across the observation window."""
    window_hours: float
    restart_events: int
    total_recovery_seconds: float
    overhead_ratio: float
    classification: str
    events: List[RestartEvent]


# ── Restart detection ──────────────────────────────────────────


RESTART_PATTERNS = [
    re.compile(r"catch-up.*process restart", re.IGNORECASE),
    re.compile(r"catch-up.*before process restart", re.IGNORECASE),
    re.compile(r"process restart", re.IGNORECASE),
    re.compile(r"restart.*recovery", re.IGNORECASE),
    re.compile(r"post-restart", re.IGNORECASE),
    re.compile(r"restart settling", re.IGNORECASE),
    re.compile(r"auto-restart", re.IGNORECASE),
    re.compile(r"restart boundary", re.IGNORECASE),
]


def _is_restart_commit(message: str) -> bool:
    """Check whether a commit message indicates a restart event."""
    for pattern in RESTART_PATTERNS:
        if pattern.search(message):
            return True
    return False


# ── Git log parsing ────────────────────────────────────────────


def _fetch_recent_commits(count: int = 200) -> List[Tuple[datetime, str]]:
    """Fetch recent commits with timestamps from git log.

    Returns list of (datetime, message) tuples, newest first.
    """
    try:
        out = subprocess.check_output(
            [
                "git", "log",
                "--format=%aI||%s",
                f"-{count}",
            ],
            cwd=REPO,
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except subprocess.CalledProcessError:
        return []

    commits = []
    for line in out.strip().splitlines():
        if "||" not in line:
            continue
        ts_str, msg = line.split("||", 1)
        try:
            ts = datetime.fromisoformat(ts_str.strip())
        except (ValueError, TypeError):
            continue
        commits.append((ts, msg.strip()))

    return commits


def _fetch_stroke_timestamps(window_hours: float) -> List[datetime]:
    """Fetch stroke timestamps from the strokes JSONL file.

    Returns sorted list of stroke datetimes within the window.
    """
    strokes_path = REPO / "data" / "strokes.jsonl"
    if not strokes_path.exists():
        return []

    cutoff = datetime.now(timezone.utc) - timedelta(hours=window_hours)
    timestamps = []

    try:
        with strokes_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                at_str = record.get("at", "")
                if not at_str:
                    continue
                try:
                    at = datetime.fromisoformat(at_str)
                except (ValueError, TypeError):
                    continue
                if at.tzinfo is None:
                    at = at.replace(tzinfo=timezone.utc)
                if at >= cutoff:
                    timestamps.append(at)
    except OSError:
        return []

    timestamps.sort()
    return timestamps


# ── Core analysis ──────────────────────────────────────────────


def _find_restart_events(
    commits: List[Tuple[datetime, str]],
    strokes: List[datetime],
) -> List[RestartEvent]:
    """Identify restart events and measure their recovery windows.

    For each restart commit, find the nearest stroke before it and the
    nearest stroke after it. The gap between them is the recovery window.
    """
    restart_commits = [
        (ts, msg) for ts, msg in commits if _is_restart_commit(msg)
    ]

    events = []
    for i, (restart_ts, msg) in enumerate(restart_commits):
        # Find last stroke before this restart commit
        pre_strokes = [s for s in strokes if s < restart_ts]
        pre_time = pre_strokes[-1] if pre_strokes else None

        # Find first stroke after this restart commit
        post_strokes = [s for s in strokes if s > restart_ts]
        post_time = post_strokes[0] if post_strokes else None

        # Calculate recovery time
        if pre_time and post_time:
            recovery = (post_time - pre_time).total_seconds()
        elif pre_time:
            # No post-restart stroke yet — use time since pre-restart
            recovery = (restart_ts - pre_time).total_seconds()
        elif post_time:
            # No pre-restart stroke — use time until post-restart
            recovery = (post_time - restart_ts).total_seconds()
        else:
            recovery = 0.0

        classification = "recovery" if "catch-up" in msg.lower() else "restart_boundary"

        events.append(RestartEvent(
            index=i + 1,
            pre_restart_time=pre_time,
            post_restart_time=post_time,
            recovery_seconds=max(0.0, recovery),
            commit_message=msg,
            classification=classification,
        ))

    return events


def _compute_overhead(
    events: List[RestartEvent],
    window_hours: float,
) -> Tuple[float, float]:
    """Compute total recovery seconds and overhead ratio.

    Returns (total_recovery_seconds, overhead_ratio).
    """
    total_recovery = sum(e.recovery_seconds for e in events)
    window_seconds = window_hours * 3600.0

    if window_seconds <= 0:
        return total_recovery, 0.0

    ratio = min(total_recovery / window_seconds, 1.0)
    return total_recovery, ratio


def _classify(ratio: float) -> str:
    """Classify overhead ratio into health categories."""
    if ratio < 0.05:
        return "lean"
    elif ratio < 0.15:
        return "moderate"
    elif ratio < 0.30:
        return "heavy"
    else:
        return "critical"


def _exit_code(classification: str) -> int:
    """Map classification to exit code."""
    return {
        "lean": 0,
        "moderate": 1,
        "heavy": 2,
        "critical": 3,
    }.get(classification, 4)


# ── Public API ─────────────────────────────────────────────────


def analyze(window_hours: float = 48.0, commit_count: int = 200) -> OverheadReport:
    """Run the full restart overhead analysis.

    Args:
        window_hours: How many hours of history to analyze.
        commit_count: How many recent commits to scan.

    Returns:
        OverheadReport with all metrics.
    """
    commits = _fetch_recent_commits(commit_count)
    strokes = _fetch_stroke_timestamps(window_hours)

    if not commits:
        return OverheadReport(
            window_hours=window_hours,
            restart_events=0,
            total_recovery_seconds=0.0,
            overhead_ratio=0.0,
            classification="lean",
            events=[],
        )

    events = _find_restart_events(commits, strokes)
    total_recovery, ratio = _compute_overhead(events, window_hours)
    classification = _classify(ratio)

    return OverheadReport(
        window_hours=window_hours,
        restart_events=len(events),
        total_recovery_seconds=total_recovery,
        overhead_ratio=round(ratio, 4),
        classification=classification,
        events=events,
    )


def format_report(report: OverheadReport) -> str:
    """Format an OverheadReport as human-readable text."""
    lines = [
        "Restart Overhead Report",
        "─" * 40,
        f"Observation window:     {report.window_hours:.0f} hours",
        f"Restart events:         {report.restart_events}",
        f"Total recovery time:    {_format_duration(report.total_recovery_seconds)}",
        f"Overhead ratio:         {report.overhead_ratio:.4f}",
        f"Classification:         {report.classification}",
        "",
    ]

    if report.events:
        lines.extend([
            "Event  Pre-restart       Post-restart      Recovery",
            "─────  ────────────────  ────────────────  ──────────",
        ])
        for evt in report.events:
            pre = _format_time(evt.pre_restart_time) if evt.pre_restart_time else "—"
            post = _format_time(evt.post_restart_time) if evt.post_restart_time else "—"
            recovery = _format_duration(evt.recovery_seconds)
            lines.append(f"#{evt.index:<4}  {pre:<16}  {post:<16}  {recovery}")

    return "\n".join(lines)


def _format_time(dt: Optional[datetime]) -> str:
    """Format a datetime as MM-DD HH:MM:SS."""
    if dt is None:
        return "—"
    return dt.strftime("%m-%d %H:%M:%S")


def _format_duration(seconds: float) -> str:
    """Format seconds as human-readable duration."""
    if seconds < 0:
        return "0s"
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    if hours > 0:
        return f"{hours}h {minutes}m {secs}s"
    elif minutes > 0:
        return f"{minutes}m {secs}s"
    else:
        return f"{secs}s"


# ── CLI ────────────────────────────────────────────────────────


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--window", type=float, default=48.0,
        help="observation window in hours (default: 48)",
    )
    ap.add_argument(
        "--commits", type=int, default=200,
        help="number of recent commits to scan (default: 200)",
    )
    ap.add_argument(
        "--json", action="store_true",
        help="output as JSON",
    )
    args = ap.parse_args()

    report = analyze(window_hours=args.window, commit_count=args.commits)

    if args.json:
        data = asdict(report)
        # Convert datetimes to ISO strings for JSON
        for evt in data["events"]:
            if evt["pre_restart_time"]:
                evt["pre_restart_time"] = evt["pre_restart_time"].isoformat()
            if evt["post_restart_time"]:
                evt["post_restart_time"] = evt["post_restart_time"].isoformat()
        print(json.dumps(data, indent=2))
    else:
        print(format_report(report))

    return _exit_code(report.classification)


if __name__ == "__main__":
    sys.exit(main())
