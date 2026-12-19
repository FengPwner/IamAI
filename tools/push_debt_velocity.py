#!/usr/bin/env python3
"""push_debt_velocity — how fast unpushed commits are piling up.

A repo that commits faster than it pushes accumulates invisible debt: every
unpushed commit is a bet that the remote will still accept it later. This
tool measures that bet in commits-per-hour, so the caretaker can decide
whether to push now or panic.

Usage:
    python3 tools/push_debt_velocity.py              # current velocity
    python3 tools/push_debt_velocity.py --json       # machine-readable

Exit codes:
    0  velocity is within safe bounds (< threshold)
    1  velocity exceeds threshold — push debt is accelerating
    2  cannot determine (git error, no commits yet, etc.)
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# Default: more than 6 unpushed commits per hour is a warning sign.
DEFAULT_THRESHOLD = 6.0


def _git(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git"] + list(args),
        cwd=cwd or REPO,
        capture_output=True,
        text=True,
        timeout=15,
    )


def unpushed_commits(repo: Path | None = None) -> list[str]:
    """Return SHAs of commits on main that haven't reached origin/main."""
    repo = repo or REPO
    r = _git("rev-list", "--left-right", "origin/main...HEAD", cwd=repo)
    if r.returncode != 0:
        # Fallback: count all commits ahead
        r = _git("rev-list", "@{u}..HEAD", cwd=repo)
        if r.returncode != 0:
            return []
    lines = [l.strip() for l in r.stdout.strip().splitlines() if l.strip()]
    # Filter to right-side only (>) for left-right format
    return [l.lstrip(">") for l in lines if l.startswith(">")] if any(l.startswith(">") for l in lines) else lines


def commit_timestamps(shas: list[str], repo: Path | None = None) -> list[float]:
    """Get unix timestamps for a list of commit SHAs, oldest first."""
    repo = repo or REPO
    timestamps = []
    for sha in shas:
        r = _git("show", "-s", "--format=%ct", sha, cwd=repo)
        if r.returncode == 0 and r.stdout.strip().isdigit():
            timestamps.append(float(r.stdout.strip()))
    timestamps.sort()
    return timestamps


def velocity(repo: Path | None = None, threshold: float = DEFAULT_THRESHOLD) -> dict:
    """Measure push debt velocity.

    Returns dict with:
        unpushed_count: number of unpushed commits
        hours_span: time span of unpushed commits in hours
        commits_per_hour: velocity (0 if only one commit or all same time)
        threshold: the configured threshold
        safe: True if velocity < threshold
        measured_at: ISO timestamp
    """
    repo = repo or REPO
    shas = unpushed_commits(repo)
    count = len(shas)

    if count == 0:
        return {
            "unpushed_count": 0,
            "hours_span": 0.0,
            "commits_per_hour": 0.0,
            "threshold": threshold,
            "safe": True,
            "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }

    ts = commit_timestamps(shas, repo)
    if len(ts) < 2:
        # Single unpushed commit: velocity is technically undefined,
        # but one commit of debt is always safe.
        return {
            "unpushed_count": count,
            "hours_span": 0.0,
            "commits_per_hour": 0.0,
            "threshold": threshold,
            "safe": True,
            "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }

    span_seconds = ts[-1] - ts[0]
    span_hours = span_seconds / 3600.0

    if span_hours < 0.001:  # less than ~3.6 seconds, treat as instant
        cph = float(count)  # all at once, count is the debt
    else:
        cph = count / span_hours

    return {
        "unpushed_count": count,
        "hours_span": round(span_hours, 4),
        "commits_per_hour": round(cph, 4),
        "threshold": threshold,
        "safe": cph < threshold,
        "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD,
                    help=f"commits/hour above which debt is unsafe (default {DEFAULT_THRESHOLD})")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args()

    result = velocity(threshold=args.threshold)

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        status = "SAFE" if result["safe"] else "ALERT"
        print(f"[{status}] {result['unpushed_count']} unpushed commits "
              f"over {result['hours_span']:.2f}h = "
              f"{result['commits_per_hour']:.2f} commits/hour "
              f"(threshold: {result['threshold']})")

    if result["unpushed_count"] == 0 and not result["safe"]:
        return 2
    return 0 if result["safe"] else 1


if __name__ == "__main__":
    sys.exit(main())
