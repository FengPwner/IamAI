#!/usr/bin/env python3
"""cadence_sovereignty_index.py — measure how self-sustaining the writing cadence is.

the writing system aims for a steady rhythm: one stroke every 15 seconds,
automatically committed every 10 minutes. but external events disrupt this:

  - container recycling kills the writer process
  - manual "visit" commits indicate human intervention was needed
  - catch-up commits mean the batch system fell behind
  - long gaps between strokes mean the writer stalled

the cadence sovereignty index answers one question:

    "what fraction of the system's rhythm is self-sustained,
     free from human rescue or infrastructure intervention?"

formula:
    auto_ratio      = auto_commits / total_commits
    continuity_score = 1 - (stall_time / total_time)
    cadence_sovereignty = 0.6 * auto_ratio + 0.4 * continuity_score

values:
    1.0  — fully sovereign. no human intervention, no stalls.
    0.8  — mostly autonomous. occasional infrastructure hiccups.
    0.5  — half the rhythm depends on external rescue. concerning.
    0.2  — heavily dependent on human caretaking. fragile.
    0.0  — no autonomous cadence at all. the system is inert.

classifications:
    sovereign    >= 0.8
    resilient    >= 0.6 and < 0.8
    dependent    >= 0.4 and < 0.6
    fragile      >= 0.2 and < 0.4
    inert        <  0.2

input:
    git log                (commit messages to classify auto vs. manual)
    data/strokes.jsonl     (stroke timestamps for stall detection)

usage:
    python3 tools/cadence_sovereignty_index.py
    python3 tools/cadence_sovereignty_index.py --hours 24
    python3 tools/cadence_sovereignty_index.py --json
    python3 tools/cadence_sovereignty_index.py --remedy

exit codes:
    0 — sovereign or resilient (>= 0.6)
    1 — dependent (>= 0.4 and < 0.6)
    2 — fragile or inert (< 0.4)
    3 — error
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any


REPO = Path(__file__).resolve().parent.parent
STROKES_PATH = REPO / "data" / "strokes.jsonl"


# ---------------------------------------------------------------------------
# Timestamp parsing
# ---------------------------------------------------------------------------

def parse_iso(s: str) -> datetime | None:
    """Parse an ISO-8601 timestamp string into a timezone-aware datetime."""
    if not s:
        return None
    s = s.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    for fmt in (
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M:%S.%f",
    ):
        try:
            dt = datetime.strptime(s, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# Git helpers
# ---------------------------------------------------------------------------

def run_git(*args: str) -> tuple[int, str]:
    """Run a git command and return (exit_code, stdout)."""
    result = subprocess.run(
        ["git"] + list(args),
        capture_output=True,
        text=True,
        cwd=str(REPO),
    )
    return result.returncode, result.stdout.strip()


def get_commits_in_window(hours: float) -> list[dict[str, str]]:
    """Get commits within the time window with subject and timestamp."""
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    code, out = run_git(
        "log", "--oneline", "--format=%H|%ai|%s", f"--since={since}"
    )
    if code != 0 or not out:
        return []
    commits = []
    for line in out.splitlines():
        parts = line.split("|", 2)
        if len(parts) == 3:
            commits.append({
                "sha": parts[0][:8],
                "time": parts[1].strip(),
                "subject": parts[2].strip(),
            })
    return commits


def classify_commit(subject: str) -> str:
    """Classify a commit as 'auto', 'visit', or 'manual'.

    auto:    catch-up commits, hourly monitor, batch commits
    visit:   numbered visit commits (human-triggered but scripted)
    manual:  everything else (direct human commits)
    """
    lower = subject.lower()
    # auto commits
    if any(kw in lower for kw in [
        "catch-up", "hourly monitor", "auto-commit",
        "batch", "auto commit"
    ]):
        return "auto"
    # visit commits
    if re.search(r"visit\s+\d+", lower):
        return "visit"
    # everything else is manual
    return "manual"


# ---------------------------------------------------------------------------
# Stroke analysis
# ---------------------------------------------------------------------------

def load_strokes_in_window(hours: float) -> list[datetime]:
    """Load stroke timestamps within the time window."""
    if not STROKES_PATH.exists():
        return []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    timestamps = []
    with open(STROKES_PATH, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
                at = entry.get("at", "")
                dt = parse_iso(at)
                if dt and dt >= cutoff:
                    timestamps.append(dt)
            except (json.JSONDecodeError, KeyError):
                continue
    timestamps.sort()
    return timestamps


def compute_stall_time(timestamps: list[datetime], cadence_s: float = 15.0) -> float:
    """Compute total stall time (gaps exceeding 2x nominal cadence)."""
    if len(timestamps) < 2:
        return 0.0
    threshold = cadence_s * 2  # 30 seconds
    total_stall = 0.0
    for i in range(1, len(timestamps)):
        gap = (timestamps[i] - timestamps[i - 1]).total_seconds()
        if gap > threshold:
            total_stall += gap
    return total_stall


def compute_longest_gap(timestamps: list[datetime]) -> float:
    """Find the longest gap between consecutive strokes."""
    if len(timestamps) < 2:
        return 0.0
    gaps = []
    for i in range(1, len(timestamps)):
        gap = (timestamps[i] - timestamps[i - 1]).total_seconds()
        gaps.append(gap)
    return max(gaps) if gaps else 0.0


# ---------------------------------------------------------------------------
# Index computation
# ---------------------------------------------------------------------------

def compute_index(
    hours: float = 24.0,
) -> dict[str, Any]:
    """Compute the cadence sovereignty index."""
    commits = get_commits_in_window(hours)
    total_commits = len(commits)

    # classify commits
    classified = [(c, classify_commit(c["subject"])) for c in commits]
    auto_commits = sum(1 for _, t in classified if t == "auto")
    visit_commits = sum(1 for _, t in classified if t == "visit")
    manual_commits = sum(1 for _, t in classified if t == "manual")

    # auto ratio: auto + visit are "system-driven", manual is "human-driven"
    system_driven = auto_commits + visit_commits
    auto_ratio = system_driven / total_commits if total_commits > 0 else 0.0

    # stroke continuity
    timestamps = load_strokes_in_window(hours)
    total_seconds = hours * 3600
    stall_seconds = compute_stall_time(timestamps)
    continuity_score = max(0.0, 1.0 - (stall_seconds / total_seconds)) if total_seconds > 0 else 0.0

    # composite index
    csi = 0.6 * auto_ratio + 0.4 * continuity_score

    # classify
    if csi >= 0.8:
        classification = "SOVEREIGN"
    elif csi >= 0.6:
        classification = "RESILIENT"
    elif csi >= 0.4:
        classification = "DEPENDENT"
    elif csi >= 0.2:
        classification = "FRAGILE"
    else:
        classification = "INERT"

    # longest gap for context
    longest_gap = compute_longest_gap(timestamps)

    # trend: compare first half vs second half
    mid = len(timestamps) // 2
    if mid > 10:
        first_half_stall = compute_stall_time(timestamps[:mid])
        second_half_stall = compute_stall_time(timestamps[mid:])
        half_window = (hours * 3600) / 2
        first_continuity = 1.0 - (first_half_stall / half_window) if half_window > 0 else 0
        second_continuity = 1.0 - (second_half_stall / half_window) if half_window > 0 else 0
        if second_continuity > first_continuity + 0.05:
            trend = "improving"
        elif second_continuity < first_continuity - 0.05:
            trend = "degrading"
        else:
            trend = "stable"
    else:
        trend = "insufficient_data"

    return {
        "cadence_sovereignty_index": round(csi, 4),
        "classification": classification,
        "auto_ratio": round(auto_ratio, 4),
        "continuity_score": round(continuity_score, 4),
        "total_commits": total_commits,
        "auto_commits": auto_commits,
        "visit_commits": visit_commits,
        "manual_commits": manual_commits,
        "total_strokes": len(timestamps),
        "stall_seconds": round(stall_seconds, 1),
        "longest_gap_seconds": round(longest_gap, 1),
        "window_hours": hours,
        "trend": trend,
    }


# ---------------------------------------------------------------------------
# Output formatting
# ---------------------------------------------------------------------------

def format_human(data: dict[str, Any]) -> str:
    """Format the index as human-readable text."""
    lines = [
        "",
        "Cadence Sovereignty Index",
        "─" * 45,
        f"Period:                  {data['window_hours']}h",
        f"Total commits:           {data['total_commits']}",
        f"  auto commits:          {data['auto_commits']}",
        f"  visit commits:         {data['visit_commits']}",
        f"  manual commits:        {data['manual_commits']}",
        f"Auto ratio:              {data['auto_ratio']:.2%}",
        f"",
        f"Total strokes:           {data['total_strokes']}",
        f"Stall time:              {data['stall_seconds']:.0f}s",
        f"Longest gap:             {data['longest_gap_seconds']:.0f}s",
        f"Continuity score:        {data['continuity_score']:.2%}",
        f"",
        f"Cadence sovereignty:     {data['cadence_sovereignty_index']:.4f}",
        f"Classification:          {data['classification']}",
        f"Trend:                   {data['trend']}",
        "",
    ]
    return "\n".join(lines)


def get_remedy(data: dict[str, Any]) -> str:
    """Generate recovery recommendations based on classification."""
    csi = data["cadence_sovereignty_index"]
    lines = ["Remediation:"]

    if csi < 0.4:
        lines.append("  - CRITICAL: system is heavily dependent on human intervention")
        lines.append("  - check if writer_loop.py and commit_batch.py are running")
        lines.append("  - verify container is not being recycled too aggressively")
        lines.append("  - consider increasing the caretaker auto-restart frequency")
    elif csi < 0.6:
        lines.append("  - WARNING: system needs more autonomous cadence")
        lines.append("  - review restart friction — each rescue adds dependency")
        lines.append("  - ensure push pipeline is reliable (see ghost_push_index)")
    elif csi < 0.8:
        lines.append("  - mostly resilient. monitor manual commit ratio.")
        lines.append("  - occasional visits are fine; sustained manual commits are not.")
    else:
        lines.append("  - healthy. the system sustains its own rhythm.")
        lines.append("  - keep monitoring; sovereignty can degrade silently.")

    if data["trend"] == "degrading":
        lines.append("  - TREND ALERT: sovereignty is declining over the window")
        lines.append("  - compare with restart_friction_index for root cause")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Measure cadence sovereignty of the writing system."
    )
    parser.add_argument(
        "--hours", type=float, default=24.0,
        help="time window in hours (default: 24)"
    )
    parser.add_argument(
        "--json", action="store_true",
        help="output as JSON"
    )
    parser.add_argument(
        "--remedy", action="store_true",
        help="include remediation advice"
    )
    args = parser.parse_args()

    try:
        data = compute_index(hours=args.hours)
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(3)

    if args.json:
        print(json.dumps(data, indent=2))
    else:
        print(format_human(data))
        if args.remedy:
            print(get_remedy(data))

    # exit code based on classification
    csi = data["cadence_sovereignty_index"]
    if csi >= 0.6:
        sys.exit(0)
    elif csi >= 0.4:
        sys.exit(1)
    else:
        sys.exit(2)


if __name__ == "__main__":
    main()
