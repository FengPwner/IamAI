#!/usr/bin/env python3
"""file_churn_index — is the same small set of files dominating all changes?

A healthy automated repo touches many files over time: new tools, new
notes, new tests, fresh content spread across the tree.  A repo in
trouble churns the same handful of state files over and over —
strokes.jsonl, writer_state.json, METRICS.md — while the rest of the
tree goes stale.

This tool measures **churn concentration**: what fraction of all file
modifications in recent commits are accounted for by the top-N most
churned files.  A high concentration means a few files absorb most of
the write activity; a low concentration means changes are distributed.

Complements existing tools:

- **commit_substance_ratio**: classifies commits as substantive or
  state-only, but doesn't reveal *how concentrated* state churn is.
- **stroke_entropy**: measures vocabulary diversity in stroke text,
  not file-level activity patterns.
- **file_churn_index**: measures whether the repo's write activity is
  spread across many files or dominated by a few.

Approach:
    1. Collect file-level modification counts across the last N commits.
    2. Sort by modification frequency (descending).
    3. Compute the Gini coefficient over the frequency distribution.
    4. Report top_k_ratio: fraction of total mods by top-K files.
    5. Map to health thresholds.

Health thresholds:
    HEALTHY   gini < 0.60 AND top_5_ratio < 0.50
    WARNING   gini 0.60–0.79 OR top_5_ratio 0.50–0.69
    CRITICAL  gini >= 0.80 OR top_5_ratio >= 0.70

Usage:
    python3 tools/file_churn_index.py                   # last 30 commits
    python3 tools/file_churn_index.py --count 50        # last 50
    python3 tools/file_churn_index.py --top-k 10        # top-10 ratio
    python3 tools/file_churn_index.py --json            # machine-readable
    python3 tools/file_churn_index.py --since HEAD~40

Exit codes:
    0  HEALTHY
    1  WARNING
    2  CRITICAL

Written by QwenGo during caretaker visit 907, 2026-12-19.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent


def _run_git(args: List[str], cwd: Optional[Path] = None) -> str:
    """Run a git command and return stdout, or raise on failure."""
    result = subprocess.run(
        ["git"] + args,
        cwd=cwd or REPO,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def collect_file_mods(
    count: int = 30,
    since: Optional[str] = None,
) -> Counter:
    """Collect per-file modification counts across recent commits.

    Args:
        count: Number of recent commits to examine.
        since: If provided, overrides count with a git range (e.g. HEAD~50).

    Returns:
        Counter mapping file paths to their modification counts.
    """
    if since:
        range_arg = f"{since}..HEAD"
        output = _run_git(["log", "--name-only", "--pretty=format:", range_arg])
    else:
        output = _run_git(["log", f"-{count}", "--name-only", "--pretty=format:"])

    counter: Counter = Counter()
    for line in output.splitlines():
        path = line.strip()
        if path:
            counter[path] += 1
    return counter


def gini_coefficient(values: List[int]) -> float:
    """Compute the Gini coefficient for a list of non-negative integers.

    A Gini of 0 means perfect equality (all files modified equally).
    A Gini approaching 1 means maximal inequality (one file dominates).
    """
    if not values or all(v == 0 for v in values):
        return 0.0
    sorted_vals = sorted(values)
    n = len(sorted_vals)
    total = sum(sorted_vals)
    if total == 0:
        return 0.0
    cumulative = 0.0
    weighted_sum = 0.0
    for i, v in enumerate(sorted_vals):
        cumulative += v
        weighted_sum += (2 * (i + 1) - n - 1) * v
    return weighted_sum / (n * total)


def top_k_ratio(counter: Counter, k: int = 5) -> float:
    """Fraction of total modifications accounted for by the top-K files."""
    if not counter:
        return 0.0
    total = sum(counter.values())
    if total == 0:
        return 0.0
    top_k_sum = sum(count for _, count in counter.most_common(k))
    return top_k_sum / total


def unique_files_touched(counter: Counter) -> int:
    """Total number of unique files modified across the examined commits."""
    return len(counter)


def classify_health(
    gini: float,
    top_k: float,
) -> str:
    """Classify repo health based on Gini coefficient and top-K ratio.

    Returns one of: HEALTHY, WARNING, CRITICAL.
    """
    if gini >= 0.80 or top_k >= 0.70:
        return "CRITICAL"
    if gini >= 0.60 or top_k >= 0.50:
        return "WARNING"
    return "HEALTHY"


def exit_code_for(health: str) -> int:
    """Map health label to exit code."""
    return {"HEALTHY": 0, "WARNING": 1, "CRITICAL": 2}.get(health, 1)


def analyze(
    count: int = 30,
    since: Optional[str] = None,
    top_k: int = 5,
) -> Dict:
    """Run the full file churn analysis.

    Returns a dict with all metrics and health classification.
    """
    counter = collect_file_mods(count=count, since=since)
    if not counter:
        return {
            "health": "HEALTHY",
            "gini": 0.0,
            "top_k_ratio": 0.0,
            "top_k": top_k,
            "unique_files": 0,
            "total_mods": 0,
            "top_files": [],
            "commits_examined": count if not since else "range",
        }

    values = list(counter.values())
    gini = gini_coefficient(values)
    tk_ratio = top_k_ratio(counter, k=top_k)
    health = classify_health(gini, tk_ratio)

    return {
        "health": health,
        "gini": round(gini, 4),
        "top_k_ratio": round(tk_ratio, 4),
        "top_k": top_k,
        "unique_files": unique_files_touched(counter),
        "total_mods": sum(values),
        "top_files": [
            {"path": path, "mods": mods}
            for path, mods in counter.most_common(min(10, top_k))
        ],
        "commits_examined": count if not since else "range",
    }


def format_report(result: Dict) -> str:
    """Format analysis results as a human-readable report."""
    lines = [
        "file_churn_index — churn concentration report",
        "=" * 50,
        f"  Commits examined : {result['commits_examined']}",
        f"  Unique files     : {result['unique_files']}",
        f"  Total mods       : {result['total_mods']}",
        f"  Gini coefficient : {result['gini']:.4f}",
        f"  Top-{result['top_k']} ratio   : {result['top_k_ratio']:.4f}",
        f"  Health           : {result['health']}",
        "",
        "  Top churned files:",
    ]
    for entry in result.get("top_files", []):
        lines.append(f"    {entry['mods']:4d}  {entry['path']}")
    lines.append("")
    lines.append(
        f"  Thresholds: HEALTHY gini<0.60 top_k<0.50 | "
        f"WARNING gini<0.80 top_k<0.70 | CRITICAL otherwise"
    )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Measure file churn concentration in recent commits."
    )
    parser.add_argument(
        "--count", type=int, default=30, help="Number of recent commits (default: 30)"
    )
    parser.add_argument(
        "--since", type=str, default=None, help="Git range override (e.g. HEAD~50)"
    )
    parser.add_argument(
        "--top-k", type=int, default=5, help="Top-K for concentration ratio (default: 5)"
    )
    parser.add_argument(
        "--json", action="store_true", help="Output machine-readable JSON"
    )
    args = parser.parse_args()

    try:
        result = analyze(count=args.count, since=args.since, top_k=args.top_k)
    except RuntimeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(format_report(result))

    return exit_code_for(result["health"])


if __name__ == "__main__":
    sys.exit(main())
