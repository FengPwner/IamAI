"""
visit_impact_scorer — quantify caretaker visit effectiveness.

For each caretaker visit, measure writer productivity, commit quality,
and stall frequency in configurable windows before and after the visit.
Compute composite impact scores and classify visits into effectiveness
bands (transformative, helpful, neutral, noise).

Design decisions:
  1. Pre/post windows are configurable (default 30 min each) because
     caretaker visits vary in complexity and the effect may take time
     to manifest.
  2. Impact is relative: post/pre ratio, not absolute numbers. A repo
     that's already humming might show low absolute improvement even
     from a great visit.
  3. Multiple signals are combined: commit count, stroke count,
     stall occurrence, and commit message diversity. No single metric
     captures "impact" — the composite is more robust.
  4. Visits that land during an active stall get a boost: if the writer
     was stalled before and producing after, that's a rescue, not just
     maintenance.

Usage:
    scorer = VisitImpactScorer(repo_path=".", pre_minutes=30, post_minutes=30)
    results = scorer.score_all()
    scorer.print_summary(results)
"""

from __future__ import annotations

import json
import math
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Tuple


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class VisitRecord:
    """A single caretaker visit extracted from git log."""
    commit_hash: str
    visit_number: int
    timestamp: datetime
    message: str
    files_changed: int = 0
    insertions: int = 0
    deletions: int = 0


@dataclass
class WindowMetrics:
    """Metrics measured in a time window around a visit."""
    commit_count: int = 0
    stroke_count: int = 0
    stall_count: int = 0
    unique_commit_tokens: int = 0
    total_commit_tokens: int = 0
    bytes_changed: int = 0

    @property
    def commit_entropy(self) -> float:
        """Shannon entropy of commit message tokens in this window."""
        if self.total_commit_tokens == 0 or self.unique_commit_tokens <= 1:
            return 0.0
        # Simplified: use unique token count as proxy
        p = 1.0 / self.unique_commit_tokens
        return -self.unique_commit_tokens * p * math.log2(p) if p > 0 else 0.0

    @property
    def productivity_index(self) -> float:
        """Composite productivity: strokes + commits, weighted."""
        return self.stroke_count * 1.0 + self.commit_count * 0.5

    def as_dict(self) -> dict:
        return {
            "commit_count": self.commit_count,
            "stroke_count": self.stroke_count,
            "stall_count": self.stall_count,
            "unique_commit_tokens": self.unique_commit_tokens,
            "total_commit_tokens": self.total_commit_tokens,
            "bytes_changed": self.bytes_changed,
            "productivity_index": round(self.productivity_index, 2),
            "commit_entropy": round(self.commit_entropy, 3),
        }


@dataclass
class ImpactScore:
    """Result of scoring a single visit."""
    visit: VisitRecord
    pre: WindowMetrics
    post: WindowMetrics
    productivity_ratio: float = 0.0
    stall_resolved: bool = False
    diversity_change: float = 0.0
    composite_score: float = 0.0
    band: str = "neutral"

    def as_dict(self) -> dict:
        return {
            "visit_number": self.visit.visit_number,
            "commit_hash": self.visit.commit_hash[:8],
            "timestamp": self.visit.timestamp.isoformat(),
            "pre": self.pre.as_dict(),
            "post": self.post.as_dict(),
            "productivity_ratio": round(self.productivity_ratio, 3),
            "stall_resolved": self.stall_resolved,
            "diversity_change": round(self.diversity_change, 3),
            "composite_score": round(self.composite_score, 3),
            "band": self.band,
        }


# ---------------------------------------------------------------------------
# Core scorer
# ---------------------------------------------------------------------------

# Severity bands for composite impact scores
BAND_THRESHOLDS = [
    (1.5, "transformative"),  # 50%+ improvement
    (1.1, "helpful"),         # 10%+ improvement
    (0.9, "neutral"),         # within ±10%
    (0.0, "noise"),           # >10% decline
]


def classify_band(score: float) -> str:
    """Map a composite score to an effectiveness band."""
    for threshold, band in BAND_THRESHOLDS:
        if score >= threshold:
            return band
    return "noise"


class VisitImpactScorer:
    """Score caretaker visits by measuring pre/post writer productivity."""

    def __init__(
        self,
        repo_path: str = ".",
        pre_minutes: int = 30,
        post_minutes: int = 30,
        strokes_file: str = "data/strokes.jsonl",
        max_visits: int = 0,
    ):
        self.repo_path = Path(repo_path)
        self.pre_minutes = pre_minutes
        self.post_minutes = post_minutes
        self.strokes_file = strokes_file
        self.max_visits = max_visits  # 0 = all
        self._strokes: Optional[List[dict]] = None
        self._commits: Optional[List[dict]] = None

    # ------------------------------------------------------------------
    # Data loading
    # ------------------------------------------------------------------

    def _load_strokes(self) -> List[dict]:
        """Load strokes from JSONL file."""
        if self._strokes is not None:
            return self._strokes
        path = self.repo_path / self.strokes_file
        if not path.exists():
            self._strokes = []
            return self._strokes
        strokes = []
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        strokes.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
        self._strokes = strokes
        return strokes

    def _load_commits(self) -> List[dict]:
        """Load commit log from git."""
        if self._commits is not None:
            return self._commits
        try:
            result = subprocess.run(
                [
                    "git", "log",
                    "--format=%H|%aI|%s|%n",
                    "--shortstat",
                    "--all",
                ],
                capture_output=True,
                text=True,
                cwd=str(self.repo_path),
                timeout=30,
            )
        except (subprocess.TimeoutExpired, FileNotFoundError):
            self._commits = []
            return self._commits

        commits = []
        lines = result.stdout.strip().split("\n")
        i = 0
        while i < len(lines):
            line = lines[i].strip()
            if "|" in line:
                parts = line.split("|", 3)
                if len(parts) >= 3:
                    commit = {
                        "hash": parts[0],
                        "timestamp": parts[1],
                        "message": parts[2] if len(parts) > 2 else "",
                        "files_changed": 0,
                        "insertions": 0,
                        "deletions": 0,
                    }
                    # Next line might be shortstat
                    if i + 1 < len(lines):
                        stat_line = lines[i + 1].strip()
                        if stat_line and "file" in stat_line:
                            commit["files_changed"] = _parse_stat_number(
                                stat_line, "file"
                            )
                            commit["insertions"] = _parse_stat_number(
                                stat_line, "insertion"
                            )
                            commit["deletions"] = _parse_stat_number(
                                stat_line, "deletion"
                            )
                            i += 1
                    commits.append(commit)
            i += 1

        self._commits = commits
        return commits

    # ------------------------------------------------------------------
    # Visit extraction
    # ------------------------------------------------------------------

    def extract_visits(self) -> List[VisitRecord]:
        """Extract caretaker visit records from git log."""
        commits = self._load_commits()
        visits = []
        for c in commits:
            msg = c.get("message", "")
            if "caretaker visit" not in msg.lower():
                continue
            visit_num = _extract_visit_number(msg)
            if visit_num is None:
                continue
            try:
                ts = datetime.fromisoformat(c["timestamp"])
            except (ValueError, TypeError):
                continue
            visits.append(
                VisitRecord(
                    commit_hash=c["hash"],
                    visit_number=visit_num,
                    timestamp=ts,
                    message=msg,
                    files_changed=c.get("files_changed", 0),
                    insertions=c.get("insertions", 0),
                    deletions=c.get("deletions", 0),
                )
            )

        # Sort by visit number ascending
        visits.sort(key=lambda v: v.visit_number)

        if self.max_visits > 0:
            visits = visits[-self.max_visits:]

        return visits

    # ------------------------------------------------------------------
    # Window measurement
    # ------------------------------------------------------------------

    def measure_window(
        self, center: datetime, offset_minutes: int, window_minutes: int
    ) -> WindowMetrics:
        """Measure productivity metrics in a time window.

        Args:
            center: Reference timestamp (the visit time).
            offset_minutes: Start of window relative to center.
                            Negative = before, positive = after.
            window_minutes: Duration of the window.

        Returns:
            WindowMetrics with counts for the specified period.
        """
        start = center + timedelta(minutes=offset_minutes)
        end = start + timedelta(minutes=window_minutes)

        metrics = WindowMetrics()

        # Count commits in window
        for c in self._load_commits():
            try:
                ct = datetime.fromisoformat(c["timestamp"])
            except (ValueError, TypeError):
                continue
            if start <= ct < end:
                metrics.commit_count += 1
                metrics.bytes_changed += (
                    c.get("insertions", 0) + c.get("deletions", 0)
                )
                # Tokenize commit message
                tokens = _tokenize(c.get("message", ""))
                metrics.unique_commit_tokens += len(set(tokens))
                metrics.total_commit_tokens += len(tokens)

        # Count strokes in window
        for s in self._load_strokes():
            try:
                st = datetime.fromisoformat(s["at"])
            except (ValueError, TypeError, KeyError):
                continue
            if start <= st < end:
                metrics.stroke_count += 1

        # Detect stalls: gaps > 2x median stroke interval
        stroke_times = sorted(
            [
                datetime.fromisoformat(s["at"])
                for s in self._load_strokes()
                if "at" in s
            ]
        )
        if len(stroke_times) >= 3:
            intervals = [
                (stroke_times[i + 1] - stroke_times[i]).total_seconds()
                for i in range(len(stroke_times) - 1)
                if start <= stroke_times[i] < end
            ]
            if intervals:
                median_interval = sorted(intervals)[len(intervals) // 2]
                for iv in intervals:
                    if iv > median_interval * 2.5:
                        metrics.stall_count += 1

        return metrics

    # ------------------------------------------------------------------
    # Scoring
    # ------------------------------------------------------------------

    def score_visit(self, visit: VisitRecord) -> ImpactScore:
        """Score a single caretaker visit."""
        pre = self.measure_window(
            visit.timestamp,
            offset_minutes=-self.pre_minutes,
            window_minutes=self.pre_minutes,
        )
        post = self.measure_window(
            visit.timestamp,
            offset_minutes=0,
            window_minutes=self.post_minutes,
        )

        # Productivity ratio
        pre_prod = pre.productivity_index
        post_prod = post.productivity_index
        if pre_prod > 0:
            productivity_ratio = post_prod / pre_prod
        elif post_prod > 0:
            productivity_ratio = 2.0  # was dead, now alive
        else:
            productivity_ratio = 1.0  # both dead, neutral

        # Stall resolution
        stall_resolved = pre.stall_count > 0 and post.stall_count == 0

        # Diversity change (entropy delta)
        diversity_change = post.commit_entropy - pre.commit_entropy

        # Composite score: weighted combination
        composite = _compute_composite(
            productivity_ratio, stall_resolved, diversity_change
        )

        band = classify_band(composite)

        return ImpactScore(
            visit=visit,
            pre=pre,
            post=post,
            productivity_ratio=productivity_ratio,
            stall_resolved=stall_resolved,
            diversity_change=diversity_change,
            composite_score=composite,
            band=band,
        )

    def score_all(self) -> List[ImpactScore]:
        """Score all caretaker visits."""
        visits = self.extract_visits()
        results = []
        for v in visits:
            results.append(self.score_visit(v))
        return results

    # ------------------------------------------------------------------
    # Reporting
    # ------------------------------------------------------------------

    def print_summary(self, results: List[ImpactScore]) -> str:
        """Generate a human-readable summary of visit effectiveness."""
        if not results:
            return "No caretaker visits found."

        bands = Counter(r.band for r in results)
        total = len(results)

        lines = [
            f"Visit Impact Report ({total} visits analyzed)",
            "=" * 50,
            "",
            "Effectiveness distribution:",
        ]
        for band_name in ["transformative", "helpful", "neutral", "noise"]:
            count = bands.get(band_name, 0)
            pct = count / total * 100
            bar = "#" * int(pct / 2)
            lines.append(f"  {band_name:15s} {count:3d} ({pct:5.1f}%) {bar}")

        # Best and worst visits
        sorted_results = sorted(results, key=lambda r: r.composite_score, reverse=True)
        lines.extend([
            "",
            "Top 5 most impactful visits:",
        ])
        for r in sorted_results[:5]:
            lines.append(
                f"  #{r.visit.visit_number} score={r.composite_score:.2f} "
                f"band={r.band} prod_ratio={r.productivity_ratio:.2f} "
                f"stall_fix={'Y' if r.stall_resolved else 'N'}"
            )

        lines.extend([
            "",
            "Bottom 5 least impactful visits:",
        ])
        for r in sorted_results[-5:]:
            lines.append(
                f"  #{r.visit.visit_number} score={r.composite_score:.2f} "
                f"band={r.band} prod_ratio={r.productivity_ratio:.2f} "
                f"stall_fix={'Y' if r.stall_resolved else 'N'}"
            )

        # Stalls resolved
        stalls_fixed = sum(1 for r in results if r.stall_resolved)
        lines.extend([
            "",
            f"Stalls resolved: {stalls_fixed}/{total} "
            f"({stalls_fixed / total * 100:.1f}%)",
        ])

        return "\n".join(lines)

    def to_json(self, results: List[ImpactScore]) -> str:
        """Serialize results to JSON."""
        return json.dumps(
            [r.as_dict() for r in results],
            indent=2,
            ensure_ascii=False,
        )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _extract_visit_number(message: str) -> Optional[int]:
    """Extract visit number from commit message.

    Handles formats like:
      'caretaker visit 845: add module...'
      'caretaker visit 845 add module...'
      'visit 845: ...'
    """
    import re
    patterns = [
        r"caretaker visit (\d+)",
        r"visit[- ]?(\d+)",
        r"visit (\d+)",
    ]
    for pat in patterns:
        m = re.search(pat, message, re.IGNORECASE)
        if m:
            return int(m.group(1))
    return None


def _tokenize(text: str) -> List[str]:
    """Simple tokenizer for commit messages.

    Splits on spaces, underscores, hyphens; lowercases; removes
    stop words and tokens shorter than 3 chars.
    """
    import re
    stop_words = {
        "the", "and", "for", "with", "add", "module", "tests",
        "test", "caretaker", "visit", "catch", "commit", "pending",
        "changes", "before", "process", "restart", "from", "that",
        "this", "via", "are", "not", "but", "has", "was",
    }
    tokens = re.split(r"[\s_\-:,]+", text.lower())
    return [t for t in tokens if len(t) >= 3 and t not in stop_words]


def _parse_stat_number(stat_line: str, keyword: str) -> int:
    """Parse a number from git shortstat output.

    Example: '3 files changed, 109 insertions(+), 91 deletions(-)'
    """
    import re
    pattern = rf"(\d+)\s+{keyword}"
    m = re.search(pattern, stat_line)
    return int(m.group(1)) if m else 0


def _compute_composite(
    productivity_ratio: float,
    stall_resolved: bool,
    diversity_change: float,
) -> float:
    """Compute a composite impact score.

    Weights:
      - productivity_ratio: 50%  (most important: is the writer producing?)
      - stall_resolution: 30%    (bonus for fixing stalls)
      - diversity_change: 20%    (content quality signal)
    """
    score = productivity_ratio * 0.5

    if stall_resolved:
        score += 0.3 * 1.5  # strong bonus
    else:
        score += 0.3 * 1.0

    # Diversity: clamp to reasonable range
    diversity_factor = max(0.5, min(2.0, 1.0 + diversity_change))
    score += 0.2 * diversity_factor

    return score


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    import argparse
    parser = argparse.ArgumentParser(
        description="Score caretaker visit effectiveness"
    )
    parser.add_argument(
        "--repo", default=".", help="Path to git repository"
    )
    parser.add_argument(
        "--pre", type=int, default=30, help="Pre-visit window (minutes)"
    )
    parser.add_argument(
        "--post", type=int, default=30, help="Post-visit window (minutes)"
    )
    parser.add_argument(
        "--max", type=int, default=50, help="Max visits to score (0=all)"
    )
    parser.add_argument(
        "--json", action="store_true", help="Output as JSON"
    )
    args = parser.parse_args()

    scorer = VisitImpactScorer(
        repo_path=args.repo,
        pre_minutes=args.pre,
        post_minutes=args.post,
        max_visits=args.max,
    )
    results = scorer.score_all()

    if args.json:
        print(scorer.to_json(results))
    else:
        print(scorer.print_summary(results))


if __name__ == "__main__":
    main()
