#!/usr/bin/env python3
"""
repo_churn_detector.py — detect file churn in recent commit history.

File churn means the same files are being modified repeatedly across
consecutive commits. High churn signals wasted effort: the writer keeps
touching the same code without producing lasting changes. This is distinct
from repo_coherence (which measures topical drift) and repo_echo (which
detects message repetition) — churn operates at the file level.

metrics (each 0–25, total 0–100):
  1. repeat_touch_rate    — fraction of file touches that hit a file
                            already touched within the window
  2. hot_file_concentration — Gini coefficient of per-file touch counts;
                            high Gini = a few files absorb all changes
  3. churn_depth           — how many times the most-churned file was
                            modified (normalised against window size)
  4. progress_ratio        — fraction of touched files that appear in
                            ≤ 2 commits (low = lots of rework)

grading:
  0–25   CLEAN       — each commit touches fresh territory
  26–50  MILD_CHURN  — some re-touching, acceptable for iterative work
  51–75  HEAVY_CHURN — same files modified repeatedly, progress suspect
  76–100 SEVERE_CHURN — near-total file recycling, writer likely stuck

usage:
    python3 scripts/repo_churn_detector.py [--repo PATH] [--window N]
    python3 scripts/repo_churn_detector.py --json

exit codes:
    0 = CLEAN or MILD_CHURN (healthy)
    1 = HEAVY_CHURN (warning)
    2 = SEVERE_CHURN (alert)
"""

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Tuple


# ── helpers ──────────────────────────────────────────────────────────

def run_git(repo: str, *args: str) -> str:
    """Run a git command and return stdout."""
    result = subprocess.run(
        ["git", "-C", repo] + list(args),
        capture_output=True, text=True, timeout=30,
    )
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def get_commit_file_lists(repo: str, window: int = 30) -> List[List[str]]:
    """Return per-commit file lists for the last N commits.

    Each element is a list of file paths modified in that commit.
    """
    # Get commit hashes first
    hashes_raw = run_git(repo, "log", f"--max-count={window}", "--format=%H")
    if not hashes_raw:
        return []
    hashes = [h.strip() for h in hashes_raw.splitlines() if h.strip()]

    result = []
    for h in hashes:
        files_raw = run_git(repo, "diff-tree", "--no-commit-id", "--root", "-r", "--name-only", h)
        files = [f.strip() for f in files_raw.splitlines() if f.strip()]
        result.append(files)
    return result


# ── metrics ──────────────────────────────────────────────────────────

def compute_repeat_touch_rate(commit_files: List[List[str]]) -> float:
    """Fraction of file touches that revisit a file seen earlier in window.

    Returns 0.0–1.0 (higher = more churn).
    """
    seen: set = set()
    total = 0
    repeats = 0
    for files in commit_files:
        for f in files:
            total += 1
            if f in seen:
                repeats += 1
            seen.add(f)
    if total == 0:
        return 0.0
    return repeats / total


def compute_hot_file_concentration(commit_files: List[List[str]]) -> float:
    """Gini coefficient of per-file touch counts.

    Returns 0.0–1.0 (higher = more concentrated on few files).
    """
    counts = Counter()
    for files in commit_files:
        for f in files:
            counts[f] += 1

    if len(counts) <= 1:
        return 0.0 if not counts else 1.0

    values = sorted(counts.values())
    n = len(values)
    total = sum(values)
    if total == 0:
        return 0.0

    # Gini formula
    cumulative = 0.0
    weighted_sum = 0.0
    for i, v in enumerate(values):
        cumulative += v
        weighted_sum += (i + 1) * v

    gini = (2.0 * weighted_sum) / (n * total) - (n + 1.0) / n
    return max(0.0, min(1.0, gini))


def compute_churn_depth(commit_files: List[List[str]]) -> float:
    """Max times any single file was touched, normalised by window size.

    Returns 0.0–1.0 (higher = deeper churn on one file).
    """
    if not commit_files:
        return 0.0
    counts = Counter()
    for files in commit_files:
        for f in files:
            counts[f] += 1

    if not counts:
        return 0.0

    max_touches = max(counts.values())
    window = len(commit_files)
    # Normalise: touching a file in every commit = 1.0
    return min(1.0, max_touches / max(window, 1))


def compute_progress_ratio(commit_files: List[List[str]]) -> float:
    """Fraction of files touched in ≤ 2 commits (i.e. not churned).

    Returns 0.0–1.0 (higher = MORE progress, lower = MORE churn).
    We invert this for the score: score = (1 - progress_ratio).
    """
    counts = Counter()
    for files in commit_files:
        for f in files:
            counts[f] += 1

    if not counts:
        return 1.0  # No files = no churn

    low_churn = sum(1 for c in counts.values() if c <= 2)
    return low_churn / len(counts)


# ── scoring ──────────────────────────────────────────────────────────

def compute_churn_score(commit_files: List[List[str]]) -> Dict[str, float]:
    """Compute all four sub-metrics and total score (0–100).

    Each sub-metric contributes 0–25 points. Higher = more churn.
    """
    repeat = compute_repeat_touch_rate(commit_files)
    concentration = compute_hot_file_concentration(commit_files)
    depth = compute_churn_depth(commit_files)
    progress = compute_progress_ratio(commit_files)

    # Convert to 0–25 scales
    s_repeat = repeat * 25.0
    s_concentration = concentration * 25.0
    s_depth = depth * 25.0
    s_progress = (1.0 - progress) * 25.0  # Invert: low progress = high churn

    total = s_repeat + s_concentration + s_depth + s_progress

    return {
        "repeat_touch_rate": round(repeat, 4),
        "hot_file_concentration": round(concentration, 4),
        "churn_depth": round(depth, 4),
        "progress_ratio": round(progress, 4),
        "score_repeat": round(s_repeat, 2),
        "score_concentration": round(s_concentration, 2),
        "score_depth": round(s_depth, 2),
        "score_progress": round(s_progress, 2),
        "total_score": round(total, 2),
    }


def grade(score: float) -> str:
    """Convert total score to a human-readable grade."""
    if score <= 25:
        return "CLEAN"
    elif score <= 50:
        return "MILD_CHURN"
    elif score <= 75:
        return "HEAVY_CHURN"
    else:
        return "SEVERE_CHURN"


def top_churned_files(commit_files: List[List[str]], top_n: int = 5) -> List[Tuple[str, int]]:
    """Return the N most-churned files with their touch counts."""
    counts = Counter()
    for files in commit_files:
        for f in files:
            counts[f] += 1
    return counts.most_common(top_n)


# ── CLI ──────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Detect file churn in recent git history."
    )
    parser.add_argument(
        "--repo", default=".", help="Path to git repository (default: cwd)"
    )
    parser.add_argument(
        "--window", type=int, default=30, help="Number of recent commits (default: 30)"
    )
    parser.add_argument(
        "--json", action="store_true", help="Output JSON instead of human-readable"
    )
    args = parser.parse_args()

    repo = str(Path(args.repo).resolve())
    commit_files = get_commit_file_lists(repo, args.window)

    if not commit_files:
        if args.json:
            print(json.dumps({"error": "no commits found"}))
        else:
            print("ERROR: no commits found")
        sys.exit(2)

    scores = compute_churn_score(commit_files)
    g = grade(scores["total_score"])
    top = top_churned_files(commit_files, 5)

    if args.json:
        output = {
            "repo": repo,
            "window": args.window,
            "commits_analyzed": len(commit_files),
            "scores": scores,
            "grade": g,
            "top_churned_files": [{"file": f, "touches": t} for f, t in top],
        }
        print(json.dumps(output, indent=2))
    else:
        print(f"Repo Churn Report — {repo}")
        print(f"Window: {args.window} commits | Analyzed: {len(commit_files)}")
        print(f"{'─' * 50}")
        print(f"  Repeat touch rate:     {scores['repeat_touch_rate']:.1%}  ({scores['score_repeat']:.1f}/25)")
        print(f"  Hot file concentration:{scores['hot_file_concentration']:.1%}  ({scores['score_concentration']:.1f}/25)")
        print(f"  Churn depth:           {scores['churn_depth']:.1%}  ({scores['score_depth']:.1f}/25)")
        print(f"  Progress ratio:        {scores['progress_ratio']:.1%}  (inverted: {scores['score_progress']:.1f}/25)")
        print(f"{'─' * 50}")
        print(f"  TOTAL SCORE: {scores['total_score']:.1f}/100  →  {g}")
        if top:
            print(f"\n  Top churned files:")
            for f, t in top:
                print(f"    {t:3d}x  {f}")

    # Exit code based on grade
    if g in ("CLEAN", "MILD_CHURN"):
        sys.exit(0)
    elif g == "HEAVY_CHURN":
        sys.exit(1)
    else:
        sys.exit(2)


if __name__ == "__main__":
    main()
