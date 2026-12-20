#!/usr/bin/env python3
"""git_lock_health.py — monitor .git/index.lock as a heartbeat indicator.

In a repo that commits every ten minutes, the lock file is a kind of
heartbeat. Its presence means git is *doing something*. A lock that
appears and vanishes in under a second is a healthy heartbeat. A lock
that persists is a cardiac event.

This tool checks the lock file's age and classifies repo health:
  - NO_LOCK:    no lock file present — git is idle (normal between commits)
  - HEALTHY:    lock exists but is fresh (< 2s old) — commit in progress
  - WARNING:    lock exists and aging (2–10s) — commit taking longer than usual
  - STALE:      lock exists and old (> 10s) — likely a stuck or crashed git
  - ORPHANED:   lock exists with no active git process — safe to remove

Usage:
    python3 tools/git_lock_health.py
    python3 tools/git_lock_health.py --repo /path/to/IamAI
    python3 tools/git_lock_health.py --stale-threshold 30   # seconds
    python3 tools/git_lock_health.py --json

Exit codes:
    0 — healthy (no lock, or fresh lock)
    1 — warning (aging lock)
    2 — stale or orphaned lock
    3 — cannot determine (repo not found)
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from dataclasses import dataclass, asdict
from pathlib import Path


# Status constants
NO_LOCK = "no_lock"
HEALTHY = "healthy"
WARNING = "warning"
STALE = "stale"
ORPHANED = "orphaned"

# Default thresholds in seconds
DEFAULT_FRESH_THRESHOLD = 2.0    # under this = healthy commit in progress
DEFAULT_STALE_THRESHOLD = 10.0   # over this = stale / stuck


@dataclass
class LockHealthResult:
    """Result of a lock health check."""
    status: str            # no_lock | healthy | warning | stale | orphaned
    lock_exists: bool
    lock_age_seconds: float  # -1 if no lock
    lock_path: str
    repo_path: str
    git_pid_alive: bool | None  # None if no lock
    recommendation: str


def find_repo_root(start: Path | None = None) -> Path | None:
    """Walk up from start (or cwd) to find a git repo root."""
    p = start or Path.cwd()
    for parent in [p] + list(p.parents):
        if (parent / ".git").is_dir():
            return parent
    return None


def check_git_process_alive(lock_path: Path) -> bool | None:
    """Try to determine if a git process holds this lock.

    Reads the lock file — some git versions write the PID inside.
    Returns True if a PID is found and alive, False if PID found but dead,
    None if no PID could be read.
    """
    if not lock_path.exists():
        return None

    try:
        content = lock_path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None

    # Some lock files contain just a PID, others contain "PID\0..."
    # Try to extract a numeric PID
    pid_str = content.split("\0")[0].split("\n")[0].strip()
    try:
        pid = int(pid_str)
    except (ValueError, TypeError):
        return None

    if pid <= 0:
        return None

    # Check if process exists (signal 0 doesn't kill, just checks)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        # Process exists but we can't signal it
        return True


def check_lock_health(
    repo_path: Path,
    fresh_threshold: float = DEFAULT_FRESH_THRESHOLD,
    stale_threshold: float = DEFAULT_STALE_THRESHOLD,
    now: float | None = None,
) -> LockHealthResult:
    """Check the health of a git repo's index.lock file.

    Args:
        repo_path: path to the git repo root
        fresh_threshold: seconds — lock younger than this is "healthy"
        stale_threshold: seconds — lock older than this is "stale"
        now: override current time (for testing), as epoch float

    Returns:
        LockHealthResult with status and details
    """
    if now is None:
        now = time.time()

    lock_path = repo_path / ".git" / "index.lock"
    lock_path_str = str(lock_path)
    repo_path_str = str(repo_path)

    if not lock_path.exists():
        return LockHealthResult(
            status=NO_LOCK,
            lock_exists=False,
            lock_age_seconds=-1,
            lock_path=lock_path_str,
            repo_path=repo_path_str,
            git_pid_alive=None,
            recommendation="no lock file — git is idle, all clear",
        )

    # Lock exists — measure its age
    try:
        mtime = lock_path.stat().st_mtime
    except OSError:
        return LockHealthResult(
            status=STALE,
            lock_exists=True,
            lock_age_seconds=-1,
            lock_path=lock_path_str,
            repo_path=repo_path_str,
            git_pid_alive=None,
            recommendation="cannot stat lock file — filesystem issue, investigate",
        )

    age = now - mtime
    pid_alive = check_git_process_alive(lock_path)

    # Determine status
    if pid_alive is False:
        status = ORPHANED
        recommendation = (
            f"lock is {age:.1f}s old but no git process holds it — "
            f"safe to remove: rm {lock_path_str}"
        )
    elif age <= fresh_threshold:
        status = HEALTHY
        recommendation = "fresh lock — commit in progress, do not touch"
    elif age <= stale_threshold:
        status = WARNING
        recommendation = (
            f"lock aging at {age:.1f}s — commit may be slow "
            f"(large repo, filesystem pressure)"
        )
    else:
        status = STALE
        if pid_alive is True:
            recommendation = (
                f"lock is {age:.1f}s old with live git process — "
                f"commit is hung, investigate before removing"
            )
        else:
            # pid_alive is None — couldn't read PID
            recommendation = (
                f"lock is {age:.1f}s old, no PID readable — "
                f"likely stale, consider removing after verifying no git is running"
            )

    return LockHealthResult(
        status=status,
        lock_exists=True,
        lock_age_seconds=round(age, 2),
        lock_path=lock_path_str,
        repo_path=repo_path_str,
        git_pid_alive=pid_alive,
        recommendation=recommendation,
    )


def format_report(result: LockHealthResult) -> str:
    """Format a LockHealthResult as a human-readable string."""
    icon = {
        NO_LOCK: "CLEAR",
        HEALTHY: "OK",
        WARNING: "WARN",
        STALE: "STALE",
        ORPHANED: "ORPHAN",
    }.get(result.status, "?")

    lines = [f"[{icon}] git lock health"]

    if not result.lock_exists:
        lines.append("  no index.lock — git is idle")
    else:
        lines.append(f"  lock age: {result.lock_age_seconds}s")
        pid_str = {
            True: "alive",
            False: "dead",
            None: "unknown",
        }.get(result.git_pid_alive, "?")
        lines.append(f"  git process: {pid_str}")

    lines.append(f"  verdict: {result.recommendation}")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", type=Path, default=None,
                     help="path to git repo root (default: auto-detect)")
    ap.add_argument("--fresh-threshold", type=float, default=DEFAULT_FRESH_THRESHOLD,
                     help=f"seconds for fresh lock (default: {DEFAULT_FRESH_THRESHOLD})")
    ap.add_argument("--stale-threshold", type=float, default=DEFAULT_STALE_THRESHOLD,
                     help=f"seconds for stale lock (default: {DEFAULT_STALE_THRESHOLD})")
    ap.add_argument("--json", action="store_true",
                     help="output JSON instead of text")
    args = ap.parse_args()

    repo = args.repo or find_repo_root()
    if repo is None:
        print("ERROR: not inside a git repository", file=sys.stderr)
        return 3

    result = check_lock_health(
        repo_path=repo,
        fresh_threshold=args.fresh_threshold,
        stale_threshold=args.stale_threshold,
    )

    if args.json:
        print(json.dumps(asdict(result), indent=2))
    else:
        print(format_report(result))

    if result.status in (STALE, ORPHANED):
        return 2
    elif result.status == WARNING:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
