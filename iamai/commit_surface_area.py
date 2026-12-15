#!/usr/bin/env python3
"""commit_surface_area — measure how many subsystems each commit touches.

A self-writing repository produces commits that range from laser-focused
(touching one file in one subsystem) to sprawling (modifying files across
iamai/, tests/, notes/, docs/, tools/, and data/ in a single commit).

The surface area metric answers: **how cross-cutting is this commit?**

Subsystem Taxonomy
------------------

Files are classified into subsystems by their top-level directory:

===============  ============================================================
subsystem        paths
===============  ============================================================
``iamai``        iamai/ — core modules
``tests``        tests/ — test files
``notes``        notes/ — caretaker visits, reflections, conventions
``docs``         docs/ — DEVLOG, GARDEN, METRICS
``tools``        tools/ — operational scripts
``data``         data/ — strokes JSONL, writer state
``root``         top-level files (README, configs, etc.)
===============  ============================================================

Scoring
-------

For each commit, the surface area is::

    surface_area = len(subsystems_touched)

And the normalised breadth::

    breadth = surface_area / total_subsystems   # 0.0 – 1.0

Commits are classified:

===============  ========  ==================================================
label            breadth   meaning
===============  ========  ==================================================
``pinpoint``     0.0–0.15  single subsystem, one or two files
``focused``      0.15–0.3  one subsystem, multiple files
``spanning``     0.3–0.5   two to three subsystems
``cross_cutting`` 0.5–0.7  four or more subsystems
``sprawling``    0.7–1.0   touches nearly everything; high risk
===============  ========  ==================================================

Aggregate Health
----------------

Over a window of N commits, the average breadth reveals the repo's
operating mode:

- **< 0.2**: siloed — work stays in one area, may lack integration
- **0.2 – 0.4**: balanced — most commits are focused with occasional spans
- **0.4 – 0.6**: integrated — healthy cross-pollination
- **> 0.6**: entangled — commits are too broad, risk of cascading breakage

Orthogonality
-------------

This metric is orthogonal to:

- **commit_novelty_index** — measures *what kind* of change (growth vs
  maintenance), not *how wide* the change spreads.
- **commit_churn_index** — measures line additions/deletions, not
  subsystem diversity.
- **commit_breadth** — counts files touched; surface area counts
  *categories* of files touched.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any


# Canonical subsystem taxonomy
SUBSYSTEMS = {
    "iamai": "iamai/",
    "tests": "tests/",
    "notes": "notes/",
    "docs": "docs/",
    "tools": "tools/",
    "data": "data/",
}
TOTAL_SUBSYSTEMS = len(SUBSYSTEMS) + 1  # +1 for "root"


def classify_file(path: str) -> str:
    """Classify a file path into a subsystem.

    Parameters
    ----------
    path : str
        File path relative to repo root.

    Returns
    -------
    str
        Subsystem name: one of the SUBSYSTEMS keys, or ``"root"``.
    """
    for name, prefix in SUBSYSTEMS.items():
        if path.startswith(prefix):
            return name
    return "root"


def classify_subsystems(files: list[str]) -> set[str]:
    """Return the set of subsystems touched by a list of files.

    Parameters
    ----------
    files : list[str]
        File paths relative to repo root.

    Returns
    -------
    set[str]
        Subsystem names.
    """
    return {classify_file(f) for f in files}


def compute_surface_area(files: list[str]) -> dict[str, Any]:
    """Compute surface area metrics for a single commit.

    Parameters
    ----------
    files : list[str]
        File paths touched by the commit.

    Returns
    -------
    dict
        Keys:

        - ``file_count`` — total files touched
        - ``subsystems`` — sorted list of subsystem names
        - ``subsystem_count`` — number of distinct subsystems
        - ``breadth`` — normalised breadth (0.0 – 1.0)
        - ``label`` — human-readable classification
        - ``breakdown`` — dict mapping subsystem → file count
    """
    subsystems = classify_subsystems(files)
    breakdown: dict[str, int] = {}
    for f in files:
        s = classify_file(f)
        breakdown[s] = breakdown.get(s, 0) + 1

    breadth = len(subsystems) / TOTAL_SUBSYSTEMS if files else 0.0

    return {
        "file_count": len(files),
        "subsystems": sorted(subsystems),
        "subsystem_count": len(subsystems),
        "breadth": round(breadth, 4),
        "label": _classify_breadth(breadth),
        "breakdown": breakdown,
    }


def _classify_breadth(breadth: float) -> str:
    """Map a breadth value to a human-readable label.

    Parameters
    ----------
    breadth : float
        Normalised breadth in [0.0, 1.0].

    Returns
    -------
    str
        One of: pinpoint, focused, spanning, cross_cutting, sprawling.
    """
    if breadth <= 0.15:
        return "pinpoint"
    if breadth <= 0.3:
        return "focused"
    if breadth <= 0.5:
        return "spanning"
    if breadth <= 0.7:
        return "cross_cutting"
    return "sprawling"


def aggregate_breadth(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute aggregate breadth health over multiple commits.

    Parameters
    ----------
    results : list[dict]
        List of per-commit surface area results from ``compute_surface_area``.

    Returns
    -------
    dict
        Keys:

        - ``commit_count`` — number of commits analysed
        - ``avg_breadth`` — mean breadth across all commits
        - ``health`` — siloed / balanced / integrated / entangled
        - ``label_distribution`` — count of each label
        - ``max_breadth`` — widest single commit
        - ``min_breadth`` — narrowest single commit
    """
    if not results:
        return {
            "commit_count": 0,
            "avg_breadth": 0.0,
            "health": "empty",
            "label_distribution": {},
            "max_breadth": 0.0,
            "min_breadth": 0.0,
        }

    breadths = [r["breadth"] for r in results]
    avg = sum(breadths) / len(breadths)

    label_dist: dict[str, int] = {}
    for r in results:
        lbl = r["label"]
        label_dist[lbl] = label_dist.get(lbl, 0) + 1

    return {
        "commit_count": len(results),
        "avg_breadth": round(avg, 4),
        "health": _classify_health(avg),
        "label_distribution": label_dist,
        "max_breadth": max(breadths),
        "min_breadth": min(breadths),
    }


def _classify_health(avg_breadth: float) -> str:
    """Classify aggregate repo health from average breadth.

    Parameters
    ----------
    avg_breadth : float
        Mean breadth across a window of commits.

    Returns
    -------
    str
        One of: siloed, balanced, integrated, entangled.
    """
    if avg_breadth < 0.2:
        return "siloed"
    if avg_breadth < 0.4:
        return "balanced"
    if avg_breadth < 0.6:
        return "integrated"
    return "entangled"


def surface_area_from_git(
    repo_path: str = ".",
    count: int = 20,
) -> list[dict[str, Any]]:
    """Read recent commits from git and compute surface area for each.

    Parameters
    ----------
    repo_path : str
        Path to the git repository.
    count : int
        Number of recent commits to analyse.

    Returns
    -------
    list[dict]
        Per-commit surface area results, newest first.
    """
    repo = Path(repo_path)
    try:
        log_out = subprocess.run(
            ["git", "log", f"--max-count={count}", "--format=%H"],
            capture_output=True,
            text=True,
            cwd=repo,
            check=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        return []

    commits = [h for h in log_out.stdout.strip().splitlines() if h]
    results: list[dict[str, Any]] = []

    for sha in commits:
        try:
            diff_out = subprocess.run(
                ["git", "diff-tree", "--no-commit-id", "--root", "-r", "--name-only", sha],
                capture_output=True,
                text=True,
                cwd=repo,
                check=True,
            )
            files = [f for f in diff_out.stdout.strip().splitlines() if f]
        except subprocess.CalledProcessError:
            files = []

        result = compute_surface_area(files)
        result["commit"] = sha[:12]
        results.append(result)

    return results


def surface_area_report(
    repo_path: str = ".",
    count: int = 20,
) -> str:
    """Generate a human-readable surface area report.

    Parameters
    ----------
    repo_path : str
        Path to the git repository.
    count : int
        Number of recent commits to analyse.

    Returns
    -------
    str
        Multi-line report string.
    """
    results = surface_area_from_git(repo_path, count)
    if not results:
        return "No commits found or git unavailable."

    agg = aggregate_breadth(results)
    lines = [
        f"Commit Surface Area Report ({agg['commit_count']} commits)",
        "=" * 50,
        f"Average breadth: {agg['avg_breadth']:.3f}",
        f"Repo health:       {agg['health']}",
        f"Widest commit:     {agg['max_breadth']:.3f}",
        f"Narrowest commit:  {agg['min_breadth']:.3f}",
        "",
        "Label distribution:",
    ]
    for label, cnt in sorted(agg["label_distribution"].items()):
        lines.append(f"  {label:16s} {cnt}")

    lines.append("")
    lines.append("Recent commits:")
    for r in results[:10]:
        sha = r.get("commit", "?")
        lines.append(
            f"  {sha}  breadth={r['breadth']:.3f}  "
            f"label={r['label']}  files={r['file_count']}"
        )

    return "\n".join(lines)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Measure commit surface area (subsystem breadth)."
    )
    parser.add_argument(
        "--repo",
        default=".",
        help="Path to git repository (default: current directory).",
    )
    parser.add_argument(
        "--count",
        type=int,
        default=20,
        help="Number of recent commits to analyse (default: 20).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output raw JSON instead of human-readable report.",
    )
    args = parser.parse_args()

    results = surface_area_from_git(args.repo, args.count)
    if args.json:
        agg = aggregate_breadth(results)
        print(json.dumps({"commits": results, "aggregate": agg}, indent=2))
    else:
        print(surface_area_report(args.repo, args.count))
