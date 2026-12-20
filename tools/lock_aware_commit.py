#!/usr/bin/env python3
"""lock_aware_commit.py — commit with lock health awareness.

Visit 925 built git_lock_health.py as an instrument. Visit 926 wires it
into the commit decision loop. Before attempting a git commit, this tool
checks the lock file's health and acts on the diagnosis:

  NO_LOCK   → proceed immediately (git is idle)
  HEALTHY   → wait briefly for the in-flight commit to finish, then proceed
  WARNING   → wait up to --wait seconds for the lock to clear
  STALE     → remove the lock (safe: PID is dead or lock is ancient), then proceed
  ORPHANED  → remove the lock (PID is dead), then proceed

If pending changes exist after the lock is clear, performs a commit with
the given message. If no changes are pending, exits cleanly.

Usage:
    python3 tools/lock_aware_commit.py -m "caretaker visit 926: ..."
    python3 tools/lock_aware_commit.py --dry-run          # diagnose only
    python3 tools/lock_aware_commit.py --wait 30           # max wait for warning
    python3 tools/lock_aware_commit.py --json              # machine-readable

Exit codes:
    0 — commit succeeded (or nothing to commit)
    1 — commit failed (git error after lock cleared)
    2 — lock could not be resolved (wait timeout, permission error)
    3 — not in a git repository

Written by QwenGo during caretaker visit 926, 2026-12-20.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, asdict
from pathlib import Path

# Import the health checker from the same tools/ directory.
_TOOLS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(_TOOLS_DIR))
from git_lock_health import (
    check_lock_health,
    find_repo_root,
    NO_LOCK,
    HEALTHY,
    WARNING,
    STALE,
    ORPHANED,
)


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class CommitResult:
    """Outcome of a lock-aware commit attempt."""
    lock_status_before: str       # health status before intervention
    lock_action_taken: str        # none | waited | removed | failed
    lock_wait_seconds: float      # time spent waiting for lock to clear
    commit_attempted: bool        # whether git commit was invoked
    commit_success: bool          # whether the commit succeeded
    commit_hash: str              # short hash if committed, else ""
    files_committed: int          # number of files in the commit
    message: str                  # human-readable summary


# ---------------------------------------------------------------------------
# Lock resolution
# ---------------------------------------------------------------------------

def _remove_lock(repo: Path) -> bool:
    """Remove .git/index.lock. Returns True on success."""
    lock = repo / ".git" / "index.lock"
    try:
        if lock.exists():
            lock.unlink()
        return True
    except OSError:
        return False


def _wait_for_lock_clear(repo: Path, max_wait: float, poll: float = 1.0) -> tuple[bool, float]:
    """Poll until lock disappears or max_wait is exceeded.

    Returns (cleared: bool, elapsed: float).
    """
    elapsed = 0.0
    lock = repo / ".git" / "index.lock"
    while elapsed < max_wait:
        if not lock.exists():
            return True, elapsed
        time.sleep(poll)
        elapsed += poll
    # Final check
    return not lock.exists(), elapsed


def resolve_lock(
    repo: Path,
    max_wait: float = 15.0,
    fresh_threshold: float = 2.0,
    stale_threshold: float = 10.0,
) -> tuple[str, str, float]:
    """Diagnose lock health and take action.

    Returns (status_before, action_taken, wait_seconds).
    """
    result = check_lock_health(
        repo_path=repo,
        fresh_threshold=fresh_threshold,
        stale_threshold=stale_threshold,
    )
    status = result.status

    if status == NO_LOCK:
        return status, "none", 0.0

    if status == HEALTHY:
        # A commit is in progress. Wait for it to finish.
        cleared, elapsed = _wait_for_lock_clear(repo, max_wait=max_wait, poll=0.5)
        action = "waited" if cleared else "failed"
        return status, action, elapsed

    if status == WARNING:
        # Lock is aging but may still be a slow commit. Wait.
        cleared, elapsed = _wait_for_lock_clear(repo, max_wait=max_wait, poll=1.0)
        if cleared:
            return status, "waited", elapsed
        # Timed out — treat as stale and remove.
        removed = _remove_lock(repo)
        return status, "removed" if removed else "failed", elapsed

    if status in (STALE, ORPHANED):
        # Lock is stuck. Remove it.
        removed = _remove_lock(repo)
        return status, "removed" if removed else "failed", 0.0

    # Unknown status — should not happen.
    return status, "none", 0.0


# ---------------------------------------------------------------------------
# Pending changes detection
# ---------------------------------------------------------------------------

def has_pending_changes(repo: Path) -> int:
    """Return the number of files with uncommitted changes."""
    try:
        out = subprocess.run(
            ["git", "status", "--porcelain"],
            capture_output=True, text=True, cwd=str(repo), timeout=10,
        )
        if out.returncode != 0:
            return 0
        lines = [l for l in out.stdout.strip().splitlines() if l.strip()]
        return len(lines)
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return 0


# ---------------------------------------------------------------------------
# Commit
# ---------------------------------------------------------------------------

def do_commit(repo: Path, message: str) -> tuple[bool, str, int]:
    """Stage all changes and commit. Returns (success, hash, file_count)."""
    try:
        # Stage everything
        add = subprocess.run(
            ["git", "add", "-A"],
            capture_output=True, text=True, cwd=str(repo), timeout=30,
        )
        if add.returncode != 0:
            return False, "", 0

        # Count staged files
        diff = subprocess.run(
            ["git", "diff", "--cached", "--name-only"],
            capture_output=True, text=True, cwd=str(repo), timeout=10,
        )
        file_count = len([l for l in diff.stdout.strip().splitlines() if l.strip()])

        if file_count == 0:
            return True, "", 0  # nothing to commit is not an error

        commit = subprocess.run(
            ["git", "commit", "-m", message],
            capture_output=True, text=True, cwd=str(repo), timeout=30,
        )
        if commit.returncode != 0:
            return False, "", file_count

        # Extract short hash
        log = subprocess.run(
            ["git", "log", "--oneline", "-1"],
            capture_output=True, text=True, cwd=str(repo), timeout=5,
        )
        short_hash = log.stdout.strip().split()[0] if log.stdout.strip() else ""
        return True, short_hash, file_count

    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False, "", 0


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def lock_aware_commit(
    repo: Path | None = None,
    message: str = "lock-aware auto-commit",
    max_wait: float = 15.0,
    dry_run: bool = False,
) -> CommitResult:
    """Full flow: diagnose lock → resolve → commit if pending."""
    repo = repo or find_repo_root()
    if repo is None:
        return CommitResult(
            lock_status_before="unknown",
            lock_action_taken="none",
            lock_wait_seconds=0.0,
            commit_attempted=False,
            commit_success=False,
            commit_hash="",
            files_committed=0,
            message="not in a git repository",
        )

    status, action, waited = resolve_lock(repo, max_wait=max_wait)

    if dry_run:
        pending = has_pending_changes(repo)
        return CommitResult(
            lock_status_before=status,
            lock_action_taken=action,
            lock_wait_seconds=round(waited, 2),
            commit_attempted=False,
            commit_success=False,
            commit_hash="",
            files_committed=pending,
            message=f"dry-run: lock was {status}, action={action}, {pending} file(s) pending",
        )

    if action == "failed":
        return CommitResult(
            lock_status_before=status,
            lock_action_taken=action,
            lock_wait_seconds=round(waited, 2),
            commit_attempted=False,
            commit_success=False,
            commit_hash="",
            files_committed=0,
            message=f"lock could not be resolved (was {status})",
        )

    pending = has_pending_changes(repo)
    if pending == 0:
        return CommitResult(
            lock_status_before=status,
            lock_action_taken=action,
            lock_wait_seconds=round(waited, 2),
            commit_attempted=False,
            commit_success=True,
            commit_hash="",
            files_committed=0,
            message="no pending changes",
        )

    success, hash_, count = do_commit(repo, message)
    return CommitResult(
        lock_status_before=status,
        lock_action_taken=action,
        lock_wait_seconds=round(waited, 2),
        commit_attempted=True,
        commit_success=success,
        commit_hash=hash_,
        files_committed=count,
        message=f"committed {count} file(s)" if success else "commit failed",
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-m", "--message", default="lock-aware auto-commit",
                    help="commit message")
    ap.add_argument("--repo", type=Path, default=None,
                    help="path to git repo root (default: auto-detect)")
    ap.add_argument("--wait", type=float, default=15.0,
                    help="max seconds to wait for a healthy/warning lock (default: 15)")
    ap.add_argument("--dry-run", action="store_true",
                    help="diagnose lock only, do not commit")
    ap.add_argument("--json", action="store_true",
                    help="output JSON result")
    args = ap.parse_args()

    repo = args.repo or find_repo_root()
    if repo is None:
        print("ERROR: not inside a git repository", file=sys.stderr)
        return 3

    result = lock_aware_commit(
        repo=repo,
        message=args.message,
        max_wait=args.wait,
        dry_run=args.dry_run,
    )

    if args.json:
        print(json.dumps(asdict(result), indent=2))
    else:
        icon = "OK" if result.commit_success else "FAIL"
        print(f"[{icon}] lock_aware_commit")
        print(f"  lock was: {result.lock_status_before}")
        print(f"  action:   {result.lock_action_taken} ({result.lock_wait_seconds}s)")
        print(f"  commit:   {'yes' if result.commit_attempted else 'no'}", end="")
        if result.commit_hash:
            print(f" ({result.commit_hash}, {result.files_committed} files)")
        else:
            print()
        print(f"  result:   {result.message}")

    if result.lock_action_taken == "failed":
        return 2
    if result.commit_attempted and not result.commit_success:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
