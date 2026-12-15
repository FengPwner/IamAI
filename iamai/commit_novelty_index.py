#!/usr/bin/env python3
"""commit_novelty_index — measure how much of the commit stream is genuinely new.

A self-writing repository like IamAI produces hundreds of commits per day.
Most of them are maintenance: state updates, catch-up commits, backlog flushes,
documentation tweaks.  Some are genuine growth: new modules, new tests, new
notes that expand the repo's conceptual surface.

The novelty index answers one question: **what fraction of recent commits
represent actual intellectual growth rather than operational overhead?**

Commit Classification
---------------------

Each commit is classified into one of three categories based on its message
and the files it touches:

=============  ================================================================
category       meaning
=============  ================================================================
``growth``     adds new files (modules, tests, notes, scripts); the repo's
               conceptual surface is expanding
``evolution``  modifies existing code substantially (net additions > threshold
               or touches multiple file categories); the repo is deepening
``maintenance`` state updates, catch-ups, auto-commits, version bumps, config
               changes; the repo is running but not growing
=============  ================================================================

Classification Rules
--------------------

1. If the commit message contains growth keywords ("add", "new", "create",
   "introduce", "implement") AND the commit adds at least one new tracked
   file → ``growth``.
2. If the commit message contains maintenance keywords ("catch-up", "auto",
   "hourly monitor", "bump", "update state", "sync") → ``maintenance``.
3. If the commit modifies files across ≥ 2 categories (iamai/, tests/,
   notes/, docs/, scripts/) with net positive lines → ``evolution``.
4. If none of the above match → ``maintenance`` (default, because most
   commits in a self-writing repo *are* maintenance).

Index Calculation
-----------------

The index is computed over a sliding window of the last N commits::

    novelty_index = 100 * (growth_count + 0.5 * evolution_count) / total

This gives a score from 0 to 100:

=========  ======  ================================================================
band       score   meaning
=========  ======  ================================================================
expanding  60–100  healthy growth, repo is actively exploring new territory
stable     30–59   moderate growth, evolution and maintenance dominate
stagnant   10–29   mostly maintenance, growth has slowed significantly
atrophied   0–9    nearly all maintenance, repo is running but not thinking
=========  ======  ================================================================

Trend Analysis
--------------

Comparing the novelty index of the last N commits against the prior N
commits reveals the growth trajectory:

=============  ================================================================
trend          meaning
=============  ================================================================
``accelerating`` recent novelty > prior novelty by ≥ 10 points
``steady``       within ±10 points
``decelerating`` recent novelty < prior novelty by ≥ 10 points
=============  ================================================================

Public API
----------

- ``CommitRecord`` — data class for one commit
- ``classify_commit(record) -> str`` — returns "growth", "evolution", or "maintenance"
- ``novelty_index(commits) -> float`` — 0–100 novelty score
- ``novelty_report(commits) -> dict`` — full analysis with classification breakdown
- ``novelty_trend(recent, prior) -> str`` — "accelerating", "steady", "decelerating"

Usage::

    from iamai.commit_novelty_index import CommitRecord, classify_commit, novelty_index

    commits = [
        CommitRecord(
            sha="abc1234",
            message="add stroke half-life analyzer with tests and concept-decay note",
            new_files=["iamai/stroke_half_life.py", "tests/test_stroke_half_life.py",
                       "notes/stroke-half-life.md"],
            modified_files=["data/strokes.jsonl", "docs/DEVLOG.md"],
            insertions=647, deletions=601,
        ),
        CommitRecord(
            sha="def5678",
            message="catch-up: hourly monitor auto-commit",
            new_files=[],
            modified_files=["data/strokes.jsonl", "data/writer_state.qwen.json"],
            insertions=10, deletions=8,
        ),
    ]

    for c in commits:
        print(f"{c.sha[:7]}: {classify_commit(c)}")
    # abc1234: growth
    # def5678: maintenance

    print(novelty_index(commits))  # ~50.0 (1 growth out of 2)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

GROWTH_KEYWORDS = frozenset({
    "add", "new", "create", "introduce", "implement", "initial",
    "build", "generate", "design", "add feature",
})

MAINTENANCE_KEYWORDS = frozenset({
    "catch-up", "auto-commit", "auto commit", "hourly monitor",
    "bump", "update state", "sync", "merge", "rebase",
    "version bump", "chore", "fix ci", "lint", "format",
    "update lock", "process restart", "before process restart",
})

FILE_CATEGORIES = {
    "module":  re.compile(r"^iamai/"),
    "test":    re.compile(r"^tests/"),
    "note":    re.compile(r"^notes/"),
    "doc":     re.compile(r"^docs/"),
    "script":  re.compile(r"^scripts/"),
    "data":    re.compile(r"^data/"),
    "snippet": re.compile(r"^snippets/"),
}


# ---------------------------------------------------------------------------
# Data class
# ---------------------------------------------------------------------------

@dataclass
class CommitRecord:
    """Minimal commit metadata for novelty classification."""

    sha: str
    message: str
    new_files: List[str] = field(default_factory=list)
    modified_files: List[str] = field(default_factory=list)
    insertions: int = 0
    deletions: int = 0

    @property
    def total_files(self) -> int:
        return len(self.new_files) + len(self.modified_files)

    @property
    def net_lines(self) -> int:
        return self.insertions - self.deletions


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

def _message_lower(msg: str) -> str:
    """Normalize commit message for keyword matching."""
    return msg.lower().strip()


def _has_growth_signal(msg: str) -> bool:
    """Check if the message contains growth-indicating keywords."""
    lower = _message_lower(msg)
    return any(kw in lower for kw in GROWTH_KEYWORDS)


def _has_maintenance_signal(msg: str) -> bool:
    """Check if the message contains maintenance-indicating keywords."""
    lower = _message_lower(msg)
    return any(kw in lower for kw in MAINTENANCE_KEYWORDS)


def _file_category(path: str) -> Optional[str]:
    """Determine the category of a file path."""
    for cat, pattern in FILE_CATEGORIES.items():
        if pattern.search(path):
            return cat
    return None


def _categories_touched(files: List[str]) -> int:
    """Count distinct file categories in a list of paths."""
    cats = set()
    for f in files:
        c = _file_category(f)
        if c:
            cats.add(c)
    return len(cats)


def classify_commit(record: CommitRecord) -> str:
    """Classify a commit as 'growth', 'evolution', or 'maintenance'.

    Rules (applied in priority order):
    1. Growth keyword + new files → growth
    2. Maintenance keyword → maintenance
    3. ≥ 2 categories touched + positive net lines → evolution
    4. Default → maintenance
    """
    has_growth = _has_growth_signal(record.message)
    has_maint = _has_maintenance_signal(record.message)
    has_new = len(record.new_files) > 0

    # Rule 1: growth keyword AND new files
    if has_growth and has_new:
        return "growth"

    # Rule 2: explicit maintenance keyword
    if has_maint:
        return "maintenance"

    # Rule 3: multi-category modification with substance
    all_files = record.new_files + record.modified_files
    cats = _categories_touched(all_files)
    if cats >= 2 and record.net_lines > 0:
        return "evolution"

    # Rule 4: default
    return "maintenance"


# ---------------------------------------------------------------------------
# Index calculation
# ---------------------------------------------------------------------------

def novelty_index(commits: Sequence[CommitRecord]) -> float:
    """Compute the novelty index (0–100) for a sequence of commits.

    Formula::

        index = 100 * (growth + 0.5 * evolution) / total

    Returns 0.0 if the sequence is empty.
    """
    if not commits:
        return 0.0

    total = len(commits)
    counts = {"growth": 0, "evolution": 0, "maintenance": 0}
    for c in commits:
        cat = classify_commit(c)
        counts[cat] += 1

    score = 100.0 * (counts["growth"] + 0.5 * counts["evolution"]) / total
    return round(score, 2)


def classify_band(score: float) -> str:
    """Map a novelty index score to its health band."""
    if score >= 60:
        return "expanding"
    elif score >= 30:
        return "stable"
    elif score >= 10:
        return "stagnant"
    else:
        return "atrophied"


# ---------------------------------------------------------------------------
# Trend analysis
# ---------------------------------------------------------------------------

def novelty_trend(recent_score: float, prior_score: float) -> str:
    """Compare two novelty index scores to determine growth trajectory.

    Returns one of: 'accelerating', 'steady', 'decelerating'.
    """
    delta = recent_score - prior_score
    if delta >= 10:
        return "accelerating"
    elif delta <= -10:
        return "decelerating"
    else:
        return "steady"


# ---------------------------------------------------------------------------
# Full report
# ---------------------------------------------------------------------------

def novelty_report(commits: Sequence[CommitRecord]) -> Dict:
    """Generate a full novelty analysis report.

    Returns a dict with:
    - ``score``: float 0–100
    - ``band``: health band string
    - ``total``: total commits analysed
    - ``counts``: dict with growth/evolution/maintenance counts
    - ``fractions``: dict with growth/evolution/maintenance fractions
    - ``classifications``: list of (sha, category) pairs
    """
    if not commits:
        return {
            "score": 0.0,
            "band": "atrophied",
            "total": 0,
            "counts": {"growth": 0, "evolution": 0, "maintenance": 0},
            "fractions": {"growth": 0.0, "evolution": 0.0, "maintenance": 0.0},
            "classifications": [],
        }

    total = len(commits)
    counts = {"growth": 0, "evolution": 0, "maintenance": 0}
    classifications = []

    for c in commits:
        cat = classify_commit(c)
        counts[cat] += 1
        classifications.append((c.sha[:7], cat))

    score = novelty_index(commits)
    band = classify_band(score)

    return {
        "score": score,
        "band": band,
        "total": total,
        "counts": dict(counts),
        "fractions": {
            k: round(v / total, 4) for k, v in counts.items()
        },
        "classifications": classifications,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_git_log(repo_path: str = ".", n: int = 50) -> List[CommitRecord]:
    """Parse the last N commits from a git repository.

    Uses ``git log --numstat`` to extract commit metadata and file changes.
    """
    import subprocess
    import os

    sep = "---COMMIT_SEP---"
    fmt = f"{sep}%n%H%n%s"
    cmd = [
        "git", "-C", repo_path, "log",
        f"--pretty=format:{fmt}",
        "--numstat",
        f"-{n}",
    ]

    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        return []

    records = []
    blocks = result.stdout.split(sep)

    for block in blocks:
        block = block.strip()
        if not block:
            continue

        lines = block.split("\n")
        if len(lines) < 2:
            continue

        sha = lines[0].strip()
        message = lines[1].strip()

        new_files = []
        modified_files = []
        insertions = 0
        deletions = 0

        for line in lines[2:]:
            line = line.strip()
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) < 3:
                continue

            ins_str, del_str, filepath = parts[0], parts[1], parts[2]

            # Handle binary files (shown as "-")
            try:
                ins = int(ins_str)
            except ValueError:
                ins = 0
            try:
                dels = int(del_str)
            except ValueError:
                dels = 0

            insertions += ins
            deletions += dels

            # Heuristic: if a file has many additions and no prior version,
            # it's likely new. We use a simple heuristic: files with
            # insertions > 0 and no deletions are likely new.
            if dels == 0 and ins > 0:
                new_files.append(filepath)
            else:
                modified_files.append(filepath)

        records.append(CommitRecord(
            sha=sha,
            message=message,
            new_files=new_files,
            modified_files=modified_files,
            insertions=insertions,
            deletions=deletions,
        ))

    return records


def main():
    """CLI entry point."""
    import argparse
    import json
    import sys

    parser = argparse.ArgumentParser(
        description="Measure the novelty index of a git repository's commit stream."
    )
    parser.add_argument("--repo", default=".", help="Path to the git repository")
    parser.add_argument("-n", "--count", type=int, default=50,
                        help="Number of recent commits to analyse")
    parser.add_argument("--json", action="store_true",
                        help="Output as JSON")
    args = parser.parse_args()

    commits = parse_git_log(args.repo, n=args.count)
    if not commits:
        print("No commits found.", file=sys.stderr)
        sys.exit(2)

    report = novelty_report(commits)

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"novelty index: {report['score']}/100 ({report['band']})")
        print(f"commits analysed: {report['total']}")
        c = report["counts"]
        print(f"  growth:      {c['growth']:>3}  ({report['fractions']['growth']:.1%})")
        print(f"  evolution:   {c['evolution']:>3}  ({report['fractions']['evolution']:.1%})")
        print(f"  maintenance: {c['maintenance']:>3}  ({report['fractions']['maintenance']:.1%})")

    # Exit code based on band
    exit_codes = {"expanding": 0, "stable": 0, "stagnant": 1, "atrophied": 2}
    sys.exit(exit_codes.get(report["band"], 0))


if __name__ == "__main__":
    main()
