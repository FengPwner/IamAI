#!/usr/bin/env python3
"""commit_touch_breadth — measure how many distinct repo areas each commit affects.

An automated writing system that commits frequently can fall into two
failure modes: *narrow* commits that keep touching the same single file
(indicating the writer is stuck in a loop), or *sprawling* commits that
modify many unrelated areas at once (indicating poor change discipline).

This module quantifies **touch breadth** — the number of distinct
top-level directories a commit modifies — and classifies both individual
commits and trends across a sequence.

Design
------

1. **Per-commit breadth** — Count distinct top-level path components
   across all files changed by a commit.  A file at the repo root
   (e.g. ``README.md``) counts as its own bucket (``"."``).

2. **Breadth classification** — Each commit is labelled:

   =========  ===========================================================
   label       meaning
   =========  ===========================================================
   narrow      breadth == 1 — single-area, surgical change
   focused     breadth == 2 — coordinated two-area change
   broad       breadth 3–4 — multi-area, acceptable for batch commits
   sprawling   breadth >= 5 — many areas touched; risk of unfocused work
   =========  ===========================================================

3. **Trend analysis** — Given a sequence of breadth values, compare the
   early window (first 30 %) against the late window (last 30 %).

   ===========  ====================================================
   label         meaning
   ===========  ====================================================
   tightening    late mean − early mean <= −0.3 — commits narrowing
   stable        abs(delta) < 0.3 — breadth steady
   widening      delta >= 0.3 — commits getting broader over time
   ===========  ====================================================

4. **Full report** — Combines statistics, trend, and examples of
   the broadest commits for review.

Public API
----------

- ``top_level_dir(path)`` — extract top-level component from a file path
- ``commit_breadth(files)`` — count distinct top-level dirs for one commit
- ``classify_breadth(n)`` — label a breadth count
- ``classify_trend(delta)`` — label a trend delta
- ``breadth_trend(breadths, window_pct)`` — compute trend across a sequence
- ``breadth_stats(breadths)`` — summary statistics
- ``breadth_report(commit_breadths)`` — full report dict
"""

from __future__ import annotations

import statistics
from collections import Counter
from typing import Any


# ---------------------------------------------------------------------------
# Top-level directory extraction
# ---------------------------------------------------------------------------

def top_level_dir(path: str) -> str:
    """Return the top-level directory component of *path*.

    Files at the repo root (no ``/`` in the path) return ``"."``.

    Examples
    --------
    >>> top_level_dir("src/main.py")
    'src'
    >>> top_level_dir("README.md")
    '.'
    >>> top_level_dir("tests/unit/test_foo.py")
    'tests'
    """
    if not path or "/" not in path:
        return "."
    return path.split("/")[0]


# ---------------------------------------------------------------------------
# Per-commit breadth
# ---------------------------------------------------------------------------

def commit_breadth(files: list[str]) -> int:
    """Return the number of distinct top-level directories touched.

    An empty file list yields 0.

    Examples
    --------
    >>> commit_breadth(["src/a.py", "src/b.py", "tests/test_a.py"])
    2
    >>> commit_breadth(["README.md"])
    1
    >>> commit_breadth([])
    0
    """
    if not files:
        return 0
    return len({top_level_dir(f) for f in files})


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

def classify_breadth(n: int) -> str:
    """Classify a single breadth count.

    ==========  =====================
    range       label
    ==========  =====================
    0           ``"empty"``
    1           ``"narrow"``
    2           ``"focused"``
    3–4         ``"broad"``
    >= 5        ``"sprawling"``
    ==========  =====================
    """
    if n <= 0:
        return "empty"
    if n == 1:
        return "narrow"
    if n == 2:
        return "focused"
    if n <= 4:
        return "broad"
    return "sprawling"


def classify_trend(delta: float) -> str:
    """Classify a trend delta (late_mean − early_mean).

    ==========  =============================================
    range       label
    ==========  =============================================
    <= −0.3     ``"tightening"`` — commits narrowing
    < 0.3       ``"stable"`` — breadth steady
    >= 0.3      ``"widening"`` — commits getting broader
    ==========  =============================================
    """
    if delta <= -0.3:
        return "tightening"
    if delta >= 0.3:
        return "widening"
    return "stable"


# ---------------------------------------------------------------------------
# Trend analysis
# ---------------------------------------------------------------------------

def breadth_trend(
    breadths: list[int],
    window_pct: float = 0.3,
) -> dict[str, Any]:
    """Analyse how touch breadth evolves over a sequence of commits.

    Parameters
    ----------
    breadths:
        Ordered list of per-commit breadth counts (oldest first).
    window_pct:
        Fraction of the sequence to use for each window (default 30 %).

    Returns
    -------
    dict with keys:

    - ``early_mean`` — mean breadth of the early window
    - ``late_mean`` — mean breadth of the late window
    - ``delta`` — ``late_mean - early_mean``
    - ``label`` — ``classify_trend(delta)``
    - ``early_count`` — number of commits in early window
    - ``late_count`` — number of commits in late window
    """
    n = len(breadths)
    if n < 2:
        return {
            "early_mean": breadths[0] if breadths else 0.0,
            "late_mean": breadths[-1] if breadths else 0.0,
            "delta": 0.0,
            "label": "stable",
            "early_count": n,
            "late_count": n,
        }

    w = max(1, int(n * window_pct))
    early = breadths[:w]
    late = breadths[-w:] if w <= n else breadths

    early_mean = statistics.mean(early)
    late_mean = statistics.mean(late)
    delta = late_mean - early_mean

    return {
        "early_mean": round(early_mean, 4),
        "late_mean": round(late_mean, 4),
        "delta": round(delta, 4),
        "label": classify_trend(delta),
        "early_count": len(early),
        "late_count": len(late),
    }


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------

def breadth_stats(breadths: list[int]) -> dict[str, Any]:
    """Compute summary statistics for a sequence of breadth values.

    Returns
    -------
    dict with keys: ``count``, ``mean``, ``median``, ``stdev``,
    ``min``, ``max``, ``distribution`` (Counter of classify_breadth labels).
    """
    if not breadths:
        return {
            "count": 0,
            "mean": 0.0,
            "median": 0.0,
            "stdev": 0.0,
            "min": 0,
            "max": 0,
            "distribution": {},
        }

    dist = Counter(classify_breadth(b) for b in breadths)

    result: dict[str, Any] = {
        "count": len(breadths),
        "mean": round(statistics.mean(breadths), 4),
        "median": round(statistics.median(breadths), 4),
        "min": min(breadths),
        "max": max(breadths),
        "distribution": dict(dist),
    }

    if len(breadths) >= 2:
        result["stdev"] = round(statistics.stdev(breadths), 4)
    else:
        result["stdev"] = 0.0

    return result


# ---------------------------------------------------------------------------
# Full report
# ---------------------------------------------------------------------------

def breadth_report(
    commit_breadths: list[tuple[str, list[str]]],
    window_pct: float = 0.3,
) -> dict[str, Any]:
    """Produce a full touch-breadth report.

    Parameters
    ----------
    commit_breadths:
        List of ``(commit_hash, file_list)`` pairs, oldest first.
    window_pct:
        Passed through to :func:`breadth_trend`.

    Returns
    -------
    dict with keys:

    - ``commit_count`` — total commits analysed
    - ``stats`` — from :func:`breadth_stats`
    - ``trend`` — from :func:`breadth_trend`
    - ``broadest`` — list of ``(hash, breadth, label)`` for top-5 broadest
    """
    if not commit_breadths:
        return {
            "commit_count": 0,
            "stats": breadth_stats([]),
            "trend": breadth_trend([], window_pct),
            "broadest": [],
        }

    breadths = [commit_breadth(files) for _, files in commit_breadths]
    labelled = [
        (h, b, classify_breadth(b))
        for (h, _), b in zip(commit_breadths, breadths)
    ]

    # Top-5 broadest commits (descending by breadth)
    broadest = sorted(labelled, key=lambda x: x[1], reverse=True)[:5]
    broadest_out = [
        {"hash": h, "breadth": b, "label": lbl} for h, b, lbl in broadest
    ]

    return {
        "commit_count": len(commit_breadths),
        "stats": breadth_stats(breadths),
        "trend": breadth_trend(breadths, window_pct),
        "broadest": broadest_out,
    }
