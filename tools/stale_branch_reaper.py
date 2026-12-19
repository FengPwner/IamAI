#!/usr/bin/env python3
"""stale_branch_reaper.py — detect and optionally clean up abandoned branches.

A repo that runs on autopilot accumulates branches the way a garden
accumulates weeds: quietly, relentlessly, until the good stuff is hard
to find. This tool identifies branches that haven't received commits
within a configurable window and classifies them by staleness severity.

Staleness thresholds:
  - WARM    (1-7 days):    recently active, probably in progress
  - STALE   (8-30 days):   no recent work, candidate for review
  - ANCIENT (31-90 days):  likely abandoned, safe to archive
  - FOSSIL  (>90 days):    effectively dead weight

Each branch produces a BranchRecord with:
  - name:       branch ref name
  - last_commit: ISO 8601 timestamp of the most recent commit
  - age_days:   days since last commit (float)
  - severity:   WARM | STALE | ANCIENT | FOSSIL
  - ahead:      commits ahead of main (0 = fully merged)
  - behind:     commits behind main
  - is_merged:  whether the branch is already merged into main

Usage:
    python3 tools/stale_branch_reaper.py
    python3 tools/stale_branch_reaper.py --json
    python3 tools/stale_branch_reaper.py --threshold 14
    python3 tools/stale_branch_reaper.py --reap --confirm

Exit codes:
    0 — no stale branches found (or reap succeeded)
    1 — stale branches detected (dry-run mode)
    2 — error (not a git repo, etc.)
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

# --- thresholds (days) ---
WARM = "WARM"
STALE = "STALE"
ANCIENT = "ANCIENT"
FOSSIL = "FOSSIL"

WARM_DAYS = 7
STALE_DAYS = 30
ANCIENT_DAYS = 90

# protected branches that are never reaped
PROTECTED = {"main", "master", "develop", "release"}


@dataclass
class BranchRecord:
    name: str
    last_commit: str
    age_days: float
    severity: str
    ahead: int
    behind: int
    is_merged: bool

    def to_dict(self) -> dict:
        return asdict(self)


def classify(age_days: float, warm: int = WARM_DAYS, stale: int = STALE_DAYS,
             ancient: int = ANCIENT_DAYS) -> str:
    """Classify branch staleness by age in days."""
    if age_days <= warm:
        return WARM
    elif age_days <= stale:
        return STALE
    elif age_days <= ancient:
        return ANCIENT
    else:
        return FOSSIL


def run_cmd(cmd: List[str], cwd: Optional[str] = None) -> subprocess.CompletedProcess:
    """Run a command and return the result."""
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, timeout=30, cwd=cwd
        )
    except (FileNotFoundError, PermissionError):
        return subprocess.CompletedProcess(
            args=cmd, returncode=127, stdout="", stderr="command not found"
        )


def get_local_branches(repo: str) -> List[str]:
    """List all local branch names."""
    result = run_cmd(
        ["git", "for-each-ref", "--format=%(refname:short)", "refs/heads/"],
        cwd=repo
    )
    if result.returncode != 0:
        return []
    return [b.strip() for b in result.stdout.strip().split("\n") if b.strip()]


def get_branch_last_commit(repo: str, branch: str) -> Optional[datetime]:
    """Get the timestamp of the most recent commit on a branch."""
    result = run_cmd(
        ["git", "log", "-1", "--format=%aI", branch],
        cwd=repo
    )
    if result.returncode != 0 or not result.stdout.strip():
        return None
    try:
        return datetime.fromisoformat(result.stdout.strip())
    except ValueError:
        return None


def get_branch_divergence(repo: str, branch: str, base: str = "main") -> tuple:
    """Return (ahead, behind) relative to base branch."""
    result = run_cmd(
        ["git", "rev-list", "--left-right", "--count", f"{base}...{branch}"],
        cwd=repo
    )
    if result.returncode != 0:
        return (0, 0)
    parts = result.stdout.strip().split()
    if len(parts) != 2:
        return (0, 0)
    try:
        return (int(parts[0]), int(parts[1]))
    except ValueError:
        return (0, 0)


def is_branch_merged(repo: str, branch: str, base: str = "main") -> bool:
    """Check if branch is merged into base."""
    result = run_cmd(
        ["git", "merge-base", "--is-ancestor", branch, base],
        cwd=repo
    )
    return result.returncode == 0


def scan(repo: str, threshold_days: int = WARM_DAYS,
         warm: int = WARM_DAYS, stale: int = STALE_DAYS,
         ancient: int = ANCIENT_DAYS, now: Optional[datetime] = None) -> List[BranchRecord]:
    """Scan all local branches and return records for those exceeding threshold."""
    if now is None:
        now = datetime.now(timezone.utc)

    branches = get_local_branches(repo)
    records = []

    for branch in branches:
        if branch in PROTECTED:
            continue

        last = get_branch_last_commit(repo, branch)
        if last is None:
            continue

        # ensure timezone-aware comparison
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)

        age = (now - last).total_seconds() / 86400.0

        if age < threshold_days:
            continue

        ahead, behind = get_branch_divergence(repo, branch)
        merged = is_branch_merged(repo, branch)

        records.append(BranchRecord(
            name=branch,
            last_commit=last.isoformat(),
            age_days=round(age, 1),
            severity=classify(age, warm, stale, ancient),
            ahead=ahead,
            behind=behind,
            is_merged=merged,
        ))

    records.sort(key=lambda r: r.age_days, reverse=True)
    return records


def reap(repo: str, records: List[BranchRecord],
         dry_run: bool = True, max_severity: str = FOSSIL) -> List[str]:
    """Delete branches that are merged and stale. Returns list of actions taken."""
    severity_order = {WARM: 0, STALE: 1, ANCIENT: 2, FOSSIL: 3}
    max_rank = severity_order.get(max_severity, 3)
    actions = []

    for rec in records:
        if not rec.is_merged:
            actions.append(f"skip {rec.name} (unmerged, {rec.age_days}d old)")
            continue
        if severity_order.get(rec.severity, 0) > max_rank:
            actions.append(f"skip {rec.name} (severity {rec.severity} exceeds max)")
            continue

        if dry_run:
            actions.append(f"would-delete {rec.name} (merged, {rec.severity}, {rec.age_days}d)")
        else:
            result = run_cmd(["git", "branch", "-d", rec.name], cwd=repo)
            if result.returncode == 0:
                actions.append(f"deleted {rec.name} (merged, {rec.severity}, {rec.age_days}d)")
            else:
                actions.append(f"failed {rec.name}: {result.stderr.strip()}")

    return actions


def format_human(records: List[BranchRecord], actions: Optional[List[str]] = None) -> str:
    """Format scan results for human consumption."""
    if not records:
        return "No stale branches found. Garden is clean."

    lines = [f"Found {len(records)} stale branch(es):\n"]
    for rec in records:
        merged_tag = " [merged]" if rec.is_merged else " [unmerged]"
        lines.append(
            f"  {rec.severity:8s} {rec.name:40s} "
            f"{rec.age_days:6.1f}d old  ahead={rec.ahead} behind={rec.behind}{merged_tag}"
        )

    if actions:
        lines.append(f"\nReap actions ({len(actions)}):")
        for a in actions:
            lines.append(f"  {a}")

    return "\n".join(lines)


def diagnose(repo: str, threshold_days: int = WARM_DAYS) -> dict:
    """Run full diagnosis and return structured result."""
    records = scan(repo, threshold_days=threshold_days)
    severity_counts = {WARM: 0, STALE: 0, ANCIENT: 0, FOSSIL: 0}
    for rec in records:
        severity_counts[rec.severity] = severity_counts.get(rec.severity, 0) + 1

    return {
        "total_branches": len(get_local_branches(repo)),
        "stale_count": len(records),
        "by_severity": severity_counts,
        "branches": [r.to_dict() for r in records],
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def main():
    parser = argparse.ArgumentParser(
        description="Detect and optionally reap stale git branches."
    )
    parser.add_argument("--repo", default=".", help="Path to git repo")
    parser.add_argument("--threshold", type=int, default=WARM_DAYS,
                        help="Minimum age in days to consider stale (default: 7)")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--reap", action="store_true",
                        help="Delete merged stale branches (dry-run by default)")
    parser.add_argument("--confirm", action="store_true",
                        help="Actually delete (requires --reap)")
    parser.add_argument("--max-severity", default=FOSSIL,
                        choices=[WARM, STALE, ANCIENT, FOSSIL],
                        help="Maximum severity to reap (default: FOSSIL)")
    args = parser.parse_args()

    repo = str(Path(args.repo).resolve())

    # verify it's a git repo
    check = run_cmd(["git", "rev-parse", "--git-dir"], cwd=repo)
    if check.returncode != 0:
        print(f"Error: {repo} is not a git repository", file=sys.stderr)
        sys.exit(2)

    records = scan(repo, threshold_days=args.threshold)

    actions = None
    if args.reap:
        dry_run = not args.confirm
        actions = reap(repo, records, dry_run=dry_run, max_severity=args.max_severity)

    if args.json:
        result = diagnose(repo, threshold_days=args.threshold)
        if actions:
            result["reap_actions"] = actions
        print(json.dumps(result, indent=2))
    else:
        print(format_human(records, actions))

    # exit 1 if stale branches found and not reaping
    if records and not (args.reap and args.confirm):
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
