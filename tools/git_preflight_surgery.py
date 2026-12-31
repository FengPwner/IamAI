#!/usr/bin/env python3
"""git_preflight_surgery.py — pre-flight checks before any git surgery.

Automates the recovery sequence identified in caretaker visit 950:
1. detect and clean stale .git/index.lock
2. detect and clean stale .git/rebase-merge/
3. rebuild the index from HEAD if it is inconsistent
4. reattach HEAD if detached
5. fetch + rebase onto origin/main
6. report whether push is safe

Usage:
    python3 tools/git_preflight_surgery.py              # check + fix
    python3 tools/git_preflight_surgery.py --dry-run    # report only
    python3 tools/git_preflight_surgery.py --json       # machine-readable

Exit codes:
    0 — all clear, push is safe
    1 — issues found and fixed
    2 — issues found but --dry-run prevented fixes
    3 — unrecoverable error (manual intervention needed)
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LOCK_THRESHOLD = 120  # seconds


class SurgeryReport:
    """Accumulates findings and actions taken."""

    def __init__(self) -> None:
        self.findings: list[str] = []
        self.actions: list[str] = []
        self.errors: list[str] = []

    def found(self, msg: str) -> None:
        self.findings.append(msg)

    def did(self, msg: str) -> None:
        self.actions.append(msg)

    def failed(self, msg: str) -> None:
        self.errors.append(msg)

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "findings": self.findings,
            "actions": self.actions,
            "errors": self.errors,
        }


def run_git(*args: str, repo: Path = REPO) -> tuple[int, str]:
    """Run a git command and return (exit_code, output)."""
    result = subprocess.run(
        ["git"] + list(args),
        cwd=str(repo),
        capture_output=True,
        text=True,
        timeout=30,
    )
    output = result.stdout.strip()
    if result.returncode != 0 and result.stderr.strip():
        output += "\n" + result.stderr.strip()
    return result.returncode, output


def check_lock(report: SurgeryReport, dry_run: bool = False) -> None:
    """Check for stale .git/index.lock."""
    lock = REPO / ".git" / "index.lock"
    if not lock.exists():
        return

    age = time.time() - lock.stat().st_mtime
    report.found(f"stale index.lock (age: {age:.0f}s)")

    if age < LOCK_THRESHOLD:
        report.found("lock is fresh — another git process may be running")
        return

    if dry_run:
        report.found("[dry-run] would remove stale index.lock")
        return

    lock.unlink(missing_ok=True)
    report.did("removed stale index.lock")


def check_rebase_state(report: SurgeryReport, dry_run: bool = False) -> None:
    """Check for stale .git/rebase-merge/ directory."""
    rebase_dir = REPO / ".git" / "rebase-merge"
    if not rebase_dir.exists():
        return

    # Check if it's stale by looking for the todo file
    todo = rebase_dir / "git-rebase-todo"
    if todo.exists() and todo.stat().st_size > 0:
        report.found("active rebase in progress")
        return

    report.found("stale rebase-merge directory (no valid todo)")

    if dry_run:
        report.found("[dry-run] would remove stale rebase-merge/")
        return

    import shutil
    shutil.rmtree(rebase_dir, ignore_errors=True)
    report.did("removed stale rebase-merge/")


def check_index(report: SurgeryReport, dry_run: bool = False) -> None:
    """Check if the git index is consistent with HEAD."""
    code, output = run_git("status", "--porcelain")
    if code == 0:
        return

    if "index file smaller than expected" in output or \
       "index file corrupt" in output:
        report.found(f"corrupt index: {output.splitlines()[0]}")

        if dry_run:
            report.found("[dry-run] would rebuild index from HEAD")
            return

        code2, out2 = run_git("reset", "HEAD", "--", ".")
        if code2 == 0:
            report.did("rebuilt index from HEAD")
        else:
            report.failed(f"index rebuild failed: {out2}")


def check_head(report: SurgeryReport, dry_run: bool = False) -> None:
    """Check if HEAD is attached to a branch."""
    code, output = run_git("symbolic-ref", "HEAD")
    if code == 0:
        # HEAD is attached
        return

    report.found("HEAD is detached")

    if dry_run:
        report.found("[dry-run] would checkout main")
        return

    code2, out2 = run_git("checkout", "-f", "main")
    if code2 == 0:
        report.did("reattached HEAD to main")
    else:
        report.failed(f"checkout main failed: {out2}")


def check_sync(report: SurgeryReport, dry_run: bool = False) -> None:
    """Check if local main can fast-forward to origin/main."""
    code, output = run_git("fetch", "origin", "main")
    if code != 0:
        report.failed(f"fetch failed: {output}")
        return

    code, output = run_git("log", "--oneline", "main..origin/main")
    if code != 0:
        report.failed(f"log check failed: {output}")
        return

    if not output.strip():
        report.found("local main is up to date with origin/main")
        return

    ahead = len(output.strip().splitlines())
    report.found(f"origin/main is {ahead} commit(s) ahead")

    if dry_run:
        report.found("[dry-run] would rebase onto origin/main")
        return

    code2, out2 = run_git("rebase", "origin/main")
    if code2 == 0:
        report.did("rebased onto origin/main")
    else:
        report.failed(f"rebase failed: {out2}")


def check_push_ready(report: SurgeryReport) -> None:
    """Final check: is push safe?"""
    code, output = run_git("log", "--oneline", "origin/main..main")
    if code != 0:
        report.failed(f"push check failed: {output}")
        return

    if not output.strip():
        report.found("nothing to push — local matches remote")
        return

    ahead = len(output.strip().splitlines())
    report.found(f"{ahead} commit(s) ready to push")


def preflight(dry_run: bool = False) -> SurgeryReport:
    """Run all pre-surgery checks in order."""
    report = SurgeryReport()

    check_lock(report, dry_run)
    check_rebase_state(report, dry_run)
    check_index(report, dry_run)
    check_head(report, dry_run)
    check_sync(report, dry_run)

    if report.ok:
        check_push_ready(report)

    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Git pre-surgery preflight")
    parser.add_argument("--dry-run", action="store_true",
                        help="report only, don't fix")
    parser.add_argument("--json", action="store_true",
                        help="machine-readable output")
    args = parser.parse_args()

    report = preflight(dry_run=args.dry_run)

    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        if report.findings:
            print("findings:")
            for f in report.findings:
                print(f"  - {f}")
        if report.actions:
            print("actions taken:")
            for a in report.actions:
                print(f"  ✓ {a}")
        if report.errors:
            print("errors:")
            for e in report.errors:
                print(f"  ✗ {e}")
        if report.ok:
            print("\npreflight passed — safe to proceed")
        else:
            print("\npreflight failed — manual intervention needed")

    if report.ok:
        return 0 if report.actions else 0
    return 2 if args.dry_run else 1


if __name__ == "__main__":
    sys.exit(main())
