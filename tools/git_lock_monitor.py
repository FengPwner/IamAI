#!/usr/bin/env python3
"""git_lock_monitor.py — detect and clean stale .git/index.lock files.

Usage:
    python3 tools/git_lock_monitor.py              # status report
    python3 tools/git_lock_monitor.py --cleanup    # remove stale lock if safe
    python3 tools/git_lock_monitor.py --repo /path # check a specific repo
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from iamai.git_lock_monitor import lock_status, safe_cleanup


def main():
    parser = argparse.ArgumentParser(
        description="Diagnose stale .git/index.lock files."
    )
    parser.add_argument(
        "--repo",
        default=".",
        help="Path to the repo root (default: cwd).",
    )
    parser.add_argument(
        "--cleanup",
        action="store_true",
        help="Remove stale lock if holder is dead and lock is old enough.",
    )
    parser.add_argument(
        "--max-age",
        type=float,
        default=300.0,
        help="Minimum lock age (seconds) before cleanup is allowed (default: 300).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output as JSON.",
    )
    args = parser.parse_args()

    status = lock_status(args.repo)

    if args.cleanup:
        removed = safe_cleanup(args.repo, max_age_seconds=args.max_age)
        if removed:
            print("removed stale index.lock")
        else:
            print("no stale lock to remove")
        # Re-check after cleanup
        status = lock_status(args.repo)

    if args.json:
        print(json.dumps({
            "exists": status.exists,
            "age_seconds": status.age_seconds,
            "holder_pid": status.holder_pid,
            "holder_alive": status.holder_alive,
            "stale": status.stale,
            "healthy": status.healthy,
            "summary": status.summary(),
        }, indent=2))
    else:
        print(f"lock status: {status.summary()}")
        print(f"healthy: {status.healthy}")

    sys.exit(0 if status.healthy else 1)


if __name__ == "__main__":
    main()
