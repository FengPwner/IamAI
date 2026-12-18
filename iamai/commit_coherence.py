#!/usr/bin/env python3
"""commit_coherence — measure how topically unified a single commit is.

While *commit_churn* asks "how much code changed?" and *commit_breadth* asks
"how many files?", coherence asks **"do these changes belong together?"**

A commit that touches `iamai/writer_momentum.py` and `tests/test_writer_momentum.py`
is **focused** — both files serve the same feature.  A commit that modifies
`notes/history.md`, `tools/run_both.sh`, `iamai/cadence_drift.py`, and
`docs/GARDEN.md` is **scattered** — four unrelated concerns welded into one
SHA.

Why it matters
--------------

Scattered commits are the fossil record of attention fragmentation.  In an
autonomous writing system the caretaker occasionally bundles a restart, a
new feature, a note, and a metrics update into a single "catch-up" commit.
That's fine once; when it becomes the norm the commit log stops being
useful as a navigation tool.  Coherence scoring makes the drift visible.

Signals
-------

- **directory affinity**: fraction of changed files sharing a parent directory.
- **category affinity**: fraction sharing a logical category (tools, iamai,
  notes, docs, data, tests).
- **size balance**: Gini coefficient of insertions+deletions across files.
- **composite score**: weighted blend → focused / related / mixed / scattered.

Classifications
===============

==========  ============================================================
label       meaning
==========  ============================================================
focused     nearly all files share directory and category
related     files share category but span directories
mixed       some overlap, some scatter
scattered   files span many categories with little affinity
==========  ============================================================

Usage::

    from iamai.commit_coherence import score_commit, coherence_report

    files = [
        ("iamai/writer_momentum.py", 120, 30),
        ("tests/test_writer_momentum.py", 200, 10),
    ]
    result = score_commit(files)
    print(coherence_report(result))
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Dict, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Category boundaries — top-level directories and their logical group.
CATEGORY_MAP: Dict[str, str] = {
    "iamai": "core",
    "tools": "ops",
    "tests": "test",
    "notes": "notes",
    "docs": "docs",
    "data": "data",
    "lib": "core",
    "scripts": "ops",
}

# Weight configuration for composite score.
W_DIR_AFFINITY = 0.35
W_CAT_AFFINITY = 0.35
W_SIZE_BALANCE = 0.15
W_DEPTH_BONUS  = 0.15

# Classification thresholds (on 0–1 composite score, higher = more coherent).
FOCUSED_THRESHOLD  = 0.75
RELATED_THRESHOLD  = 0.50
MIXED_THRESHOLD    = 0.30
# Below MIXED_THRESHOLD → scattered


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class FileChange:
    """One file's contribution to a commit."""
    path: str
    insertions: int = 0
    deletions: int = 0

    @property
    def total_lines(self) -> int:
        return self.insertions + self.deletions

    @property
    def directory(self) -> str:
        """Immediate parent directory (empty string for root-level files)."""
        p = PurePosixPath(self.path)
        return str(p.parent) if len(p.parts) > 1 else ""

    @property
    def top_level(self) -> str:
        """Top-level directory (empty string for root-level files)."""
        p = PurePosixPath(self.path)
        return p.parts[0] if len(p.parts) > 1 else ""

    @property
    def category(self) -> str:
        """Logical category derived from top-level directory."""
        return CATEGORY_MAP.get(self.top_level, "other")

    @property
    def depth(self) -> int:
        """Nesting depth (root files = 0, iamai/foo.py = 1, …)."""
        return len(PurePosixPath(self.path).parts) - 1


@dataclass
class CoherenceResult:
    """Complete coherence analysis for one commit."""
    file_count: int
    dir_affinity: float       # 0–1, fraction sharing most common directory
    cat_affinity: float       # 0–1, fraction sharing most common category
    size_balance: float       # 0–1, 1 = perfectly balanced
    depth_bonus: float        # 0–1, deeper = more likely related
    composite: float          # 0–1 weighted blend
    classification: str       # focused / related / mixed / scattered
    dominant_directory: str
    dominant_category: str
    category_breakdown: Dict[str, int] = field(default_factory=dict)

    @property
    def is_coherent(self) -> bool:
        return self.classification in ("focused", "related")

    @property
    def is_scattered(self) -> bool:
        return self.classification == "scattered"


# ---------------------------------------------------------------------------
# Affinity helpers
# ---------------------------------------------------------------------------

def _mode_fraction(values: Sequence[str]) -> Tuple[str, float]:
    """Return (most_common_value, fraction_of_total) for a list of strings."""
    if not values:
        return ("", 0.0)
    counts = Counter(values)
    top_val, top_count = counts.most_common(1)[0]
    return (top_val, top_count / len(values))


def _gini_balance(values: Sequence[float]) -> float:
    """Gini coefficient → convert to balance (1 - Gini).

    0 = perfectly equal, 1 = maximally unequal.
    Balance = 1 - Gini, so 1 = perfectly balanced.
    """
    n = len(values)
    if n <= 1:
        return 1.0
    total = sum(values)
    if total == 0:
        return 1.0
    sorted_vals = sorted(values)
    cumulative = 0.0
    weighted_sum = 0.0
    for i, v in enumerate(sorted_vals, 1):
        cumulative += v
        weighted_sum += (2 * i - n - 1) * v
    gini = weighted_sum / (n * total)
    return max(0.0, min(1.0, 1.0 - gini))


def _depth_score(changes: Sequence[FileChange]) -> float:
    """Average depth, normalized.  Deeper files are more likely part of a
    coherent feature (root-level files tend to be config/meta).

    0 depth → 0.0, depth ≥ 3 → 1.0, linear in between.
    """
    if not changes:
        return 0.0
    avg_depth = sum(c.depth for c in changes) / len(changes)
    return min(1.0, avg_depth / 3.0)


# ---------------------------------------------------------------------------
# Core scoring
# ---------------------------------------------------------------------------

def _parse_input(
    files: Sequence[Tuple[str, int, int] | FileChange | str],
) -> List[FileChange]:
    """Accept flexible input formats and normalize to FileChange list."""
    result = []
    for f in files:
        if isinstance(f, FileChange):
            result.append(f)
        elif isinstance(f, tuple):
            result.append(FileChange(path=f[0], insertions=f[1], deletions=f[2]))
        elif isinstance(f, str):
            result.append(FileChange(path=f))
        else:
            raise TypeError(f"unsupported file spec: {type(f)}")
    return result


def score_commit(
    files: Sequence[Tuple[str, int, int] | FileChange | str],
    *,
    w_dir: float = W_DIR_AFFINITY,
    w_cat: float = W_CAT_AFFINITY,
    w_size: float = W_SIZE_BALANCE,
    w_depth: float = W_DEPTH_BONUS,
) -> CoherenceResult:
    """Score a single commit's coherence.

    Parameters
    ----------
    files : sequence
        Each element is a ``FileChange``, a ``(path, insertions, deletions)``
        tuple, or a bare path string.
    w_dir, w_cat, w_size, w_depth : float
        Weights for the composite score.  Must sum to ~1.0.

    Returns
    -------
    CoherenceResult
    """
    changes = _parse_input(files)
    n = len(changes)

    if n == 0:
        return CoherenceResult(
            file_count=0,
            dir_affinity=0.0,
            cat_affinity=0.0,
            size_balance=1.0,
            depth_bonus=0.0,
            composite=0.0,
            classification="scattered",
            dominant_directory="",
            dominant_category="",
        )

    if n == 1:
        c = changes[0]
        return CoherenceResult(
            file_count=1,
            dir_affinity=1.0,
            cat_affinity=1.0,
            size_balance=1.0,
            depth_bonus=_depth_score(changes),
            composite=1.0,
            classification="focused",
            dominant_directory=c.directory,
            dominant_category=c.category,
            category_breakdown={c.category: 1},
        )

    # Directory affinity
    dirs = [c.directory for c in changes]
    dom_dir, dir_aff = _mode_fraction(dirs)

    # Category affinity
    cats = [c.category for c in changes]
    dom_cat, cat_aff = _mode_fraction(cats)
    cat_breakdown = dict(Counter(cats))

    # Size balance (Gini of total lines per file)
    sizes = [max(c.total_lines, 1) for c in changes]  # floor at 1 to avoid 0
    size_bal = _gini_balance(sizes)

    # Depth bonus
    depth_bon = _depth_score(changes)

    # Composite
    composite = (
        w_dir * dir_aff
        + w_cat * cat_aff
        + w_size * size_bal
        + w_depth * depth_bon
    )

    # Classify
    if composite >= FOCUSED_THRESHOLD:
        classification = "focused"
    elif composite >= RELATED_THRESHOLD:
        classification = "related"
    elif composite >= MIXED_THRESHOLD:
        classification = "mixed"
    else:
        classification = "scattered"

    return CoherenceResult(
        file_count=n,
        dir_affinity=round(dir_aff, 4),
        cat_affinity=round(cat_aff, 4),
        size_balance=round(size_bal, 4),
        depth_bonus=round(depth_bon, 4),
        composite=round(composite, 4),
        classification=classification,
        dominant_directory=dom_dir,
        dominant_category=dom_cat,
        category_breakdown=cat_breakdown,
    )


# ---------------------------------------------------------------------------
# Batch analysis: score multiple commits at once
# ---------------------------------------------------------------------------

def score_history(
    commits: Sequence[Sequence[Tuple[str, int, int] | FileChange | str]],
) -> List[CoherenceResult]:
    """Score an ordered series of commits (oldest first or newest first)."""
    return [score_commit(c) for c in commits]


def coherence_trend(
    results: Sequence[CoherenceResult], window: int = 10
) -> str:
    """Classify the trend of coherence scores over recent commits.

    Returns one of: ``improving``, ``declining``, ``stable``.
    """
    if len(results) < 2:
        return "insufficient_data"

    scores = [r.composite for r in results]

    if len(scores) >= window * 2:
        recent = scores[-window:]
        older = scores[-window * 2 : -window]
    else:
        mid = len(scores) // 2
        recent = scores[mid:]
        older = scores[:mid]

    if not older or not recent:
        return "insufficient_data"

    avg_recent = sum(recent) / len(recent)
    avg_older = sum(older) / len(older)
    delta = avg_recent - avg_older

    if delta > 0.05:
        return "improving"
    elif delta < -0.05:
        return "declining"
    return "stable"


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def coherence_report(result: CoherenceResult) -> str:
    """Human-readable one-liner for a single commit score."""
    return (
        f"coherence={result.composite:.2f} ({result.classification}) "
        f"| {result.file_count} files "
        f"| dir_aff={result.dir_affinity:.2f} cat_aff={result.cat_affinity:.2f} "
        f"| dominant={result.dominant_directory or '(root)'}:{result.dominant_category} "
        f"| cats={result.category_breakdown}"
    )


def coherence_summary(results: Sequence[CoherenceResult]) -> str:
    """Summary across a batch of commits."""
    if not results:
        return "no commits to analyze"

    n = len(results)
    avg = sum(r.composite for r in results) / n
    focused = sum(1 for r in results if r.classification == "focused")
    related = sum(1 for r in results if r.classification == "related")
    mixed = sum(1 for r in results if r.classification == "mixed")
    scattered = sum(1 for r in results if r.classification == "scattered")
    trend = coherence_trend(results)

    return (
        f"coherence over {n} commits: avg={avg:.2f} trend={trend}\n"
        f"  focused={focused} related={related} mixed={mixed} scattered={scattered}"
    )


# ---------------------------------------------------------------------------
# CLI (optional — works as a standalone tool too)
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import subprocess
    import sys

    def _get_recent_commits(n: int = 20) -> List[List[Tuple[str, int, int]]]:
        """Parse `git log --numstat` for the last N commits."""
        out = subprocess.run(
            ["git", "log", f"--max-count={n}", "--numstat", "--format=COMMIT_SEP"],
            capture_output=True, text=True,
        ).stdout

        commits: List[List[Tuple[str, int, int]]] = []
        current: List[Tuple[str, int, int]] = []

        for line in out.splitlines():
            line = line.strip()
            if line == "COMMIT_SEP":
                if current:
                    commits.append(current)
                    current = []
                continue
            if not line or line.startswith("commit ") or line.startswith("Author:"):
                continue
            parts = line.split("\t")
            if len(parts) >= 3:
                try:
                    ins = int(parts[0]) if parts[0] != "-" else 0
                    dels = int(parts[1]) if parts[1] != "-" else 0
                    current.append((parts[2], ins, dels))
                except (ValueError, IndexError):
                    continue
        if current:
            commits.append(current)
        return commits

    commits = _get_recent_commits()
    results = score_history(commits)
    for i, r in enumerate(results):
        print(coherence_report(r))
    print()
    print(coherence_summary(results))
