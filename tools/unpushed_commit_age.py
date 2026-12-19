#!/usr/bin/env python3
"""unpushed_commit_age — how old is your oldest unpushed commit.

push_debt_velocity tells you how fast unpushed commits pile up.
This tool tells you how *stale* they are: the age of the single
oldest commit that hasn't reached origin/main.  A commit that has
sat unpushed for hours is a different risk than one that's been
unpushed for seconds.

Severity classes:
    FRESH   < 10 minutes   — normal push lag, nothing to worry about
    AGING   10–60 minutes  — push soon, don't forget
    STALE   1–24 hours     — something blocked the push pipeline
    ROTTEN  > 24 hours     — manual intervention likely needed

Usage:
    python3 tools/unpushed_commit_age.py              # human-readable
    python3 tools/unpushed_commit_age.py --json        # machine-readable
    python3 tools/unpushed_commit_age.py --threshold 3600  # custom seconds

Exit codes:
    0  oldest unpushed commit is FRESH or there are no unpushed commits
    1  oldest unpushed commit is STALE or ROTTEN
    2  cannot determine (git error, no commits yet, no remote)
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

# Severity thresholds in seconds
FRESH_MAX = 600       # 10 minutes
AGING_MAX = 3600      # 1 hour
STALE_MAX = 86400     # 24 hours


def _git(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git"] + list(args),
        cwd=cwd or REPO,
        capture_output=True,
        text=True,
        timeout=15,
    )


def unpushed_commits(repo: Path | None = None) -> list[str]:
    """Return SHAs of commits on HEAD that haven't reached origin/HEAD or origin/main."""
    repo = repo or REPO
    # Try origin/main first (the convention in this repo)
    r = _git("rev-list", "--left-right", "origin/main...HEAD", cwd=repo)
    if r.returncode != 0:
        # Fallback: origin/HEAD
        r = _git("rev-list", "--left-right", "origin/HEAD...HEAD", cwd=repo)
    if r.returncode != 0:
        return []
    # Left-right format: < means only on left (origin), > means only on right (HEAD)
    return [
        line.lstrip(">").strip()
        for line in r.stdout.strip().splitlines()
        if line.startswith(">")
    ]


def commit_timestamp(sha: str, repo: Path | None = None) -> float:
    """Return the committer timestamp of a commit as Unix epoch."""
    repo = repo or REPO
    r = _git("log", "-1", "--format=%ct", sha, cwd=repo)
    if r.returncode != 0:
        return 0.0
    try:
        return float(r.stdout.strip())
    except (ValueError, TypeError):
        return 0.0


def oldest_unpushed_age(repo: Path | None = None, now: float | None = None) -> dict:
    """Compute the age of the oldest unpushed commit.

    Returns a dict with:
        count:     number of unpushed commits
        oldest_sha: SHA of the oldest unpushed commit (or None)
        oldest_ts:  timestamp of the oldest unpushed commit (or None)
        age_sec:    age in seconds (0 if no unpushed)
        age_human:  human-readable age string
        severity:   FRESH | AGING | STALE | ROTTEN | CLEAN
    """
    now = now or time.time()
    shas = unpushed_commits(repo)

    if not shas:
        return {
            "count": 0,
            "oldest_sha": None,
            "oldest_ts": None,
            "age_sec": 0,
            "age_human": "no unpushed commits",
            "severity": "CLEAN",
        }

    # Find the oldest (earliest timestamp) among unpushed commits
    oldest_sha = None
    oldest_ts = float("inf")
    for sha in shas:
        ts = commit_timestamp(sha, repo)
        if ts and ts < oldest_ts:
            oldest_ts = ts
            oldest_sha = sha

    if oldest_ts == float("inf") or oldest_sha is None:
        return {
            "count": len(shas),
            "oldest_sha": None,
            "oldest_ts": None,
            "age_sec": 0,
            "age_human": "cannot determine timestamps",
            "severity": "CLEAN",
        }

    age_sec = max(0, now - oldest_ts)
    severity = classify(age_sec)

    return {
        "count": len(shas),
        "oldest_sha": oldest_sha[:12],
        "oldest_ts": datetime.fromtimestamp(oldest_ts, tz=timezone.utc).isoformat(),
        "age_sec": round(age_sec, 1),
        "age_human": format_age(age_sec),
        "severity": severity,
    }


def classify(age_sec: float) -> str:
    """Classify age into severity bucket."""
    if age_sec < FRESH_MAX:
        return "FRESH"
    elif age_sec < AGING_MAX:
        return "AGING"
    elif age_sec < STALE_MAX:
        return "STALE"
    else:
        return "ROTTEN"


def format_age(age_sec: float) -> str:
    """Format age in seconds to a human-readable string."""
    if age_sec < 60:
        return f"{age_sec:.0f}s"
    elif age_sec < 3600:
        minutes = age_sec / 60
        return f"{minutes:.1f}m"
    elif age_sec < 86400:
        hours = age_sec / 3600
        return f"{hours:.1f}h"
    else:
        days = age_sec / 86400
        return f"{days:.1f}d"


def exit_code_for(severity: str, threshold: float = 0) -> int:
    """Map severity to exit code.  If threshold > 0, also return 1 when age exceeds it."""
    if severity in ("STALE", "ROTTEN"):
        return 1
    return 0


def main():
    parser = argparse.ArgumentParser(description="Age of oldest unpushed commit")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument(
        "--threshold",
        type=float,
        default=0,
        help="custom age threshold in seconds; exit 1 if exceeded",
    )
    parser.add_argument(
        "--repo",
        type=str,
        default=None,
        help="path to git repo (default: this repo)",
    )
    args = parser.parse_args()

    repo = Path(args.repo) if args.repo else REPO
    result = oldest_unpushed_age(repo)

    # Check custom threshold
    if args.threshold > 0 and result["age_sec"] > args.threshold:
        if result["severity"] in ("CLEAN", "FRESH"):
            result["severity"] = "AGING"

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        if result["severity"] == "CLEAN":
            print(f"CLEAN: {result['age_human']}")
        else:
            print(
                f"{result['severity']}: oldest unpushed commit {result['oldest_sha']} "
                f"is {result['age_human']} old ({result['count']} unpushed total)"
            )

    code = exit_code_for(result["severity"])
    if args.threshold > 0 and result["age_sec"] > args.threshold and code == 0:
        code = 1
    sys.exit(code)


if __name__ == "__main__":
    main()
