"""commit_surface_tension — measure how broadly commits touch the file tree.

Each commit has a *surface area* (how many distinct files / directories it
touches) and a *depth* (how many insertions + deletions per file).  A
healthy long-running writer should exhibit consistent surface tension:
neither spraying tiny edits across hundreds of files (high area, low
depth) nor burrowing deep into one file for hours (low area, high depth).

Metrics
-------

1. **breadth** — fraction of tracked files touched by the commit.
   Normalised to [0, 1].

2. **concentration** — Herfindahl–Hirschman Index of per-file line
   changes.  A commit that changes 10 lines in one file scores 1.0;
   a commit that spreads 10 lines across 10 files scores ~0.1.

3. **churn** — total lines changed (insertions + deletions) divided by
   total tracked lines.  High churn relative to tree size may signal
   a large refactor or an automated sweep.

4. **dispersion** — number of distinct top-level directories touched.
   Scored against the total number of top-level directories.

Composite tension::

    tension = W_BREADTH * breadth
            + W_CONC    * (1 - concentration)   # inverted: low conc = good
            + W_CHURN   * clamp(churn / max_churn)
            + W_DISP    * dispersion

Verdicts: ``sprawling`` | ``balanced`` | ``focused`` | ``narrow`` | ``sweep``.

Exit codes:
  0 — balanced or focused (healthy)
  1 — sprawling (too broad, shallow edits)
  2 — narrow (too deep in one area)
  3 — sweep (suspiciously large surface)
  4 — error
"""

from __future__ import annotations

import math
import subprocess
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

# ── defaults ─────────────────────────────────────────────────────────────

DEFAULT_EXPECTED_BREADTH = 0.05       # expect ~5% of tree per commit
DEFAULT_MAX_CHURN = 0.10              # 10% of tree lines = max reasonable churn
DEFAULT_W_BREADTH = 0.25
DEFAULT_W_CONCENTRATION = 0.25
DEFAULT_W_CHURN = 0.20
DEFAULT_W_DISPERSION = 0.30


# ── helpers ───────────────────────────────────────────────────────────────

def _clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    """Clamp *value* to [lo, hi]."""
    if value < lo:
        return lo
    if value > hi:
        return hi
    return value


def _safe_div(numerator: float, denominator: float, default: float = 0.0) -> float:
    """Division that returns *default* on zero denominator."""
    if denominator == 0:
        return default
    return numerator / denominator


def _top_dir(path: str) -> str:
    """Return the first directory component of *path*, or '.' for root files."""
    parts = path.replace("\\", "/").split("/")
    if len(parts) <= 1:
        return "."
    return parts[0]


# ── stat parsing ─────────────────────────────────────────────────────────

def parse_diff_stat(stat_lines: Sequence[str]) -> Dict[str, int]:
    """Parse ``git diff --numstat`` output into {path: lines_changed}.

    Each line looks like: ``<ins>\\t<del>\\t<path>``
    Binary files show ``-`` for ins/del; these are counted as 0.
    """
    result: Dict[str, int] = {}
    for line in stat_lines:
        line = line.strip()
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        ins_s, del_s, path = parts[0], parts[1], parts[2]
        ins = 0 if ins_s == "-" else int(ins_s)
        dels = 0 if del_s == "-" else int(del_s)
        # Handle renames: "old => new" or "{old => new}/path"
        if " => " in path:
            # Simplified: take the new path
            path = path.split(" => ")[-1].rstrip("}")
            if "/" in path:
                path = path.rsplit("/", 1)[-1] if "}" not in path else path
        result[path] = ins + dels
    return result


# ── scoring functions ────────────────────────────────────────────────────

def breadth_score(files_touched: int, total_tracked: int,
                  expected: float = DEFAULT_EXPECTED_BREADTH) -> float:
    """Score how much of the tree a commit covers.

    Returns 1.0 when the commit touches approximately the expected
    fraction; lower when it touches far less, capped at 1.0 when more.
    """
    if total_tracked == 0:
        return 0.0
    actual = files_touched / total_tracked
    return _clamp(actual / expected) if expected > 0 else 0.0


def concentration_index(per_file_changes: Dict[str, int]) -> float:
    """Compute Herfindahl–Hirschman Index of line-change concentration.

    Returns a value in [0, 1].  1.0 = all changes in one file.
    Lower = more spread out.
    """
    total = sum(per_file_changes.values())
    if total == 0:
        return 0.0
    shares = [v / total for v in per_file_changes.values()]
    return sum(s * s for s in shares)


def churn_score(total_changed: int, total_tracked_lines: int,
                max_churn: float = DEFAULT_MAX_CHURN) -> float:
    """Score how much of the tree's content is being rewritten.

    Returns a clamped ratio of lines changed to total tracked lines,
    normalised against *max_churn*.
    """
    if total_tracked_lines == 0:
        return 0.0
    actual = total_changed / total_tracked_lines
    return _clamp(actual / max_churn) if max_churn > 0 else 0.0


def dispersion_score(dirs_touched: int, total_top_dirs: int) -> float:
    """Score how many top-level directories the commit spans.

    Returns 1.0 when all top-level dirs are touched; lower otherwise.
    """
    if total_top_dirs == 0:
        return 0.0
    return _clamp(dirs_touched / total_top_dirs)


# ── composite ────────────────────────────────────────────────────────────

@dataclass
class TensionResult:
    """Result of a single-commit surface tension analysis."""

    breadth: float
    concentration: float
    churn: float
    dispersion: float
    files_touched: int
    total_changed: int
    dirs_touched: int
    top_dirs: List[str] = field(default_factory=list)
    w_breadth: float = DEFAULT_W_BREADTH
    w_concentration: float = DEFAULT_W_CONCENTRATION
    w_churn: float = DEFAULT_W_CHURN
    w_dispersion: float = DEFAULT_W_DISPERSION

    @property
    def tension(self) -> float:
        """Composite tension score in [0, 1]."""
        return (
            self.w_breadth * self.breadth
            + self.w_concentration * (1.0 - self.concentration)
            + self.w_churn * self.churn
            + self.w_dispersion * self.dispersion
        )

    @property
    def verdict(self) -> str:
        """Classify the commit's surface pattern."""
        t = self.tension
        if self.concentration > 0.8 and self.files_touched <= 2:
            return "narrow"
        if self.breadth > 0.8 and self.churn > 0.6:
            return "sweep"
        if t >= 0.7:
            return "sprawling"
        if t >= 0.4:
            return "balanced"
        return "focused"

    @property
    def exit_code(self) -> int:
        """Map verdict to process exit code."""
        mapping = {
            "balanced": 0,
            "focused": 0,
            "sprawling": 1,
            "narrow": 2,
            "sweep": 3,
        }
        return mapping.get(self.verdict, 4)

    def summary(self) -> Dict:
        """Return a compact dict summary."""
        return {
            "tension": round(self.tension, 4),
            "verdict": self.verdict,
            "breadth": round(self.breadth, 4),
            "concentration": round(self.concentration, 4),
            "churn": round(self.churn, 4),
            "dispersion": round(self.dispersion, 4),
            "files_touched": self.files_touched,
            "total_changed": self.total_changed,
            "dirs_touched": self.dirs_touched,
        }


def analyze_commit(
    per_file_changes: Dict[str, int],
    total_tracked: int = 2788,
    total_tracked_lines: int = 732000,
    expected_breadth: float = DEFAULT_EXPECTED_BREADTH,
    max_churn: float = DEFAULT_MAX_CHURN,
    w_breadth: float = DEFAULT_W_BREADTH,
    w_concentration: float = DEFAULT_W_CONCENTRATION,
    w_churn: float = DEFAULT_W_CHURN,
    w_dispersion: float = DEFAULT_W_DISPERSION,
) -> TensionResult:
    """Analyze a single commit's surface tension from its diff stats.

    Parameters
    ----------
    per_file_changes : dict
        Mapping of file path → total lines changed (ins + del).
    total_tracked : int
        Total number of tracked files in the repo.
    total_tracked_lines : int
        Total lines across all tracked files.
    """
    files_touched = len(per_file_changes)
    total_changed = sum(per_file_changes.values())
    dirs = {_top_dir(p) for p in per_file_changes}

    # Estimate total top-level dirs from the touched set when unknown.
    # In real usage, callers should pass the actual count.
    total_top_dirs = max(len(dirs), 1)

    b = breadth_score(files_touched, total_tracked, expected_breadth)
    c = concentration_index(per_file_changes)
    ch = churn_score(total_changed, total_tracked_lines, max_churn)
    d = dispersion_score(len(dirs), total_top_dirs)

    return TensionResult(
        breadth=b,
        concentration=c,
        churn=ch,
        dispersion=d,
        files_touched=files_touched,
        total_changed=total_changed,
        dirs_touched=len(dirs),
        top_dirs=sorted(dirs),
        w_breadth=w_breadth,
        w_concentration=w_concentration,
        w_churn=w_churn,
        w_dispersion=w_dispersion,
    )


# ── trend analysis ───────────────────────────────────────────────────────

def analyze_trend(results: Sequence[TensionResult]) -> Dict:
    """Analyze a sequence of commit tension results for trends.

    Returns a dict with:
      - mean_tension: average tension across commits
      - stdev_tension: standard deviation
      - direction: 'widening' | 'stable' | 'narrowing'
      - consistency: 0–1 score (1 = very consistent)
    """
    if not results:
        return {
            "mean_tension": 0.0,
            "stdev_tension": 0.0,
            "direction": "stable",
            "consistency": 1.0,
            "count": 0,
        }

    tensions = [r.tension for r in results]
    n = len(tensions)
    mean_t = sum(tensions) / n

    if n < 2:
        return {
            "mean_tension": round(mean_t, 4),
            "stdev_tension": 0.0,
            "direction": "stable",
            "consistency": 1.0,
            "count": n,
        }

    variance = sum((t - mean_t) ** 2 for t in tensions) / (n - 1)
    stdev_t = math.sqrt(variance)

    # Direction: compare first half mean vs second half mean
    mid = n // 2
    first_half = sum(tensions[:mid]) / mid
    second_half = sum(tensions[mid:]) / (n - mid)
    delta = second_half - first_half

    if delta > 0.05:
        direction = "widening"
    elif delta < -0.05:
        direction = "narrowing"
    else:
        direction = "stable"

    # Consistency: low CV = high consistency
    cv = _safe_div(stdev_t, mean_t, 0.0)
    consistency = 1.0 - _clamp(cv / 2.0)

    return {
        "mean_tension": round(mean_t, 4),
        "stdev_tension": round(stdev_t, 4),
        "direction": direction,
        "consistency": round(consistency, 4),
        "count": n,
    }


# ── report formatting ────────────────────────────────────────────────────

def tension_report(result: TensionResult) -> str:
    """Format a single tension result as a human-readable report."""
    lines = [
        "Commit Surface Tension Report",
        "─" * 40,
        f"  Tension score:    {result.tension:.4f}",
        f"  Verdict:          {result.verdict}",
        "",
        f"  Breadth:          {result.breadth:.4f}  ({result.files_touched} files)",
        f"  Concentration:    {result.concentration:.4f}",
        f"  Churn:            {result.churn:.4f}  ({result.total_changed} lines)",
        f"  Dispersion:       {result.dispersion:.4f}  ({result.dirs_touched} dirs)",
        "",
        f"  Top dirs: {', '.join(result.top_dirs) if result.top_dirs else '(none)'}",
    ]
    return "\n".join(lines)


def trend_report(trend: Dict) -> str:
    """Format a trend analysis as a human-readable report."""
    lines = [
        "Surface Tension Trend Report",
        "─" * 40,
        f"  Commits analyzed: {trend['count']}",
        f"  Mean tension:     {trend['mean_tension']:.4f}",
        f"  Std deviation:    {trend['stdev_tension']:.4f}",
        f"  Direction:        {trend['direction']}",
        f"  Consistency:      {trend['consistency']:.4f}",
    ]
    return "\n".join(lines)
