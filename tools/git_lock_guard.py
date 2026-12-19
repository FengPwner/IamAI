#!/usr/bin/env python3
"""git_lock_guard.py — stale git lock detector and cleaner.

Detects .git/index.lock files left behind by crashed git processes,
determines whether the lock is stale (no owning process) or active,
and optionally removes stale locks to unblock commit pipelines.

Unlike manual `rm .git/index.lock`, this tool:
  1. Checks lock age (mtime) to distinguish fresh vs abandoned locks.
  2. Optionally verifies no git process holds the lock via fuser/lsof.
  3. Returns structured diagnostics for dashboard integration.
  4. Supports dry-run mode for safe monitoring.

Exit codes:
    0 — no lock present (clear to commit)
    1 — stale lock detected and removed (or would be removed in dry-run)
    2 — active lock (a git process is still running)
    3 — cannot determine

Usage:
    python3 tools/git_lock_guard.py
    python3 tools/git_lock_guard.py --json
    python3 tools/git_lock_guard.py --remove
    python3 tools/git_lock_guard.py --remove --age-threshold 30
    python3 tools/git_lock_guard.py --dry-run
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path


def find_repo_root(start: Path | None = None) -> Path:
    """Walk up from start (or cwd) to find the repo root."""
    p = start or Path.cwd()
    for parent in [p, *p.parents]:
        if (parent / ".git").exists():
            return parent
    return p


def get_lock_path(repo: Path) -> Path:
    """Return the path to .git/index.lock."""
    return repo / ".git" / "index.lock"


def check_lock_exists(repo: Path) -> dict:
    """Check if index.lock exists and gather metadata."""
    lock = get_lock_path(repo)
    if not lock.exists():
        return {"exists": False, "path": str(lock)}

    try:
        st = lock.stat()
        age_seconds = time.time() - st.st_mtime
        return {
            "exists": True,
            "path": str(lock),
            "size": st.st_size,
            "mtime": st.st_mtime,
            "age_seconds": round(age_seconds, 1),
        }
    except OSError as e:
        return {"exists": True, "path": str(lock), "error": str(e)}


def check_owning_process(lock_path: Path) -> dict:
    """Try to determine if a git process holds the lock.

    Uses fuser (Linux) or lsof (macOS) to check which process
    has the lock file open.
    """
    # Try fuser first (Linux)
    try:
        result = subprocess.run(
            ["fuser", str(lock_path)],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode == 0 and result.stdout.strip():
            pids = result.stdout.strip().split()
            return {"has_owner": True, "method": "fuser", "pids": pids}
        # fuser returns 1 when no process holds the file
        return {"has_owner": False, "method": "fuser"}
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass

    # Fall back to lsof
    try:
        result = subprocess.run(
            ["lsof", "-Fp", "--", str(lock_path)],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode == 0 and result.stdout.strip():
            pids = [
                line[1:] for line in result.stdout.strip().splitlines()
                if line.startswith("p")
            ]
            if pids:
                return {"has_owner": True, "method": "lsof", "pids": pids}
        return {"has_owner": False, "method": "lsof"}
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass

    return {"has_owner": None, "method": "none"}


def check_git_processes() -> list:
    """List running git processes that might be committing."""
    try:
        result = subprocess.run(
            ["ps", "aux"],
            capture_output=True, text=True, timeout=5,
        )
        git_procs = []
        for line in result.stdout.splitlines():
            if "git" in line.lower() and any(
                kw in line for kw in ["commit", "merge", "rebase", "add"]
            ):
                # Skip our own grep/ps
                if "grep" in line or "ps aux" in line:
                    continue
                git_procs.append(line.strip())
        return git_procs
    except (subprocess.TimeoutExpired, OSError):
        return []


def is_stale(lock_info: dict, owner_info: dict, age_threshold: int = 60) -> bool | None:
    """Determine if the lock is stale.

    A lock is considered stale when:
      - No process holds it AND age > age_threshold, OR
      - No process holds it AND age > age_threshold * 2 (very old)
    A lock is active when:
      - A process is found holding it
    Returns None when cannot determine.
    """
    if not lock_info.get("exists"):
        return False

    has_owner = owner_info.get("has_owner")
    age = lock_info.get("age_seconds", 0)

    if has_owner is True:
        return False  # Active lock
    if has_owner is False and age > age_threshold:
        return True  # No owner + old enough = stale
    if has_owner is False and age <= age_threshold:
        return False  # Fresh lock, might still be in use
    if has_owner is None:
        # Can't check processes; fall back to age heuristic
        if age > age_threshold * 5:
            return True  # Very old, almost certainly stale
        return None  # Ambiguous

    return None


def remove_lock(lock_path: Path, dry_run: bool = False) -> dict:
    """Remove the lock file.

    Args:
        lock_path: Path to the lock file.
        dry_run: If True, don't actually remove.

    Returns:
        Dict with success status and details.
    """
    if not lock_path.exists():
        return {"removed": False, "reason": "lock not found"}

    if dry_run:
        return {"removed": False, "dry_run": True, "would_remove": str(lock_path)}

    try:
        lock_path.unlink()
        return {"removed": True, "path": str(lock_path)}
    except OSError as e:
        return {"removed": False, "error": str(e)}


def run_guard(
    repo: Path | None = None,
    remove: bool = False,
    dry_run: bool = False,
    age_threshold: int = 60,
) -> dict:
    """Run the full lock guard check.

    Returns a structured report with lock status and any actions taken.
    """
    repo = repo or find_repo_root()
    lock_info = check_lock_exists(repo)

    if not lock_info["exists"]:
        return {
            "status": "clear",
            "exit_code": 0,
            "repo": str(repo),
            "lock": lock_info,
        }

    owner_info = check_owning_process(Path(lock_info["path"]))
    git_procs = check_git_processes()
    stale = is_stale(lock_info, owner_info, age_threshold)

    report = {
        "repo": str(repo),
        "lock": lock_info,
        "owner": owner_info,
        "git_processes": git_procs,
        "stale": stale,
    }

    if stale is True:
        if remove or dry_run:
            result = remove_lock(Path(lock_info["path"]), dry_run=dry_run)
            report["action"] = result
            report["status"] = "cleaned" if not dry_run else "would_clean"
            report["exit_code"] = 1
        else:
            report["status"] = "stale_locked"
            report["exit_code"] = 1
    elif stale is False:
        report["status"] = "active_locked"
        report["exit_code"] = 2
    else:
        report["status"] = "unknown"
        report["exit_code"] = 3

    return report


def main():
    parser = argparse.ArgumentParser(description="Git lock guard")
    parser.add_argument("--repo", type=str, help="Path to repo root")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--remove", action="store_true", help="Remove stale locks")
    parser.add_argument("--dry-run", action="store_true", help="Don't actually remove")
    parser.add_argument(
        "--age-threshold", type=int, default=60,
        help="Seconds before a lock is considered stale (default: 60)",
    )
    args = parser.parse_args()

    repo = Path(args.repo) if args.repo else None
    report = run_guard(
        repo=repo,
        remove=args.remove,
        dry_run=args.dry_run,
        age_threshold=args.age_threshold,
    )

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        status = report["status"]
        lock = report.get("lock", {})
        age = lock.get("age_seconds", "N/A")

        if status == "clear":
            print(f"✓ No lock present — clear to commit")
        elif status in ("stale_locked", "cleaned", "would_clean"):
            action = report.get("action", {})
            removed = action.get("removed", False)
            dry = action.get("dry_run", False)
            print(f"⚠ Stale lock detected (age: {age}s)")
            if removed:
                print(f"  → Lock removed: {lock['path']}")
            elif dry:
                print(f"  → Would remove: {lock['path']}")
            else:
                print(f"  → Run with --remove to clean up")
        elif status == "active_locked":
            owner = report.get("owner", {})
            print(f"⛔ Active lock (age: {age}s, owner: {owner.get('pids', 'unknown')})")
            print(f"  → A git process is still running")
        else:
            print(f"? Lock present but status unknown (age: {age}s)")
            print(f"  → Manual inspection recommended")

    sys.exit(report["exit_code"])


if __name__ == "__main__":
    main()
