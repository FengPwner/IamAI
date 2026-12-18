#!/usr/bin/env python3
"""repo_attention_span — how long a repository sustains thematic focus.

A repository that changes topic every commit is a butterfly — it touches
everything and commits to nothing.  A repository that stays on one theme
for dozens of commits is a deep dive — productive but potentially
tunnel-visioned.  The healthiest repos alternate between sustained focus
and deliberate exploration.

This module measures that rhythm by classifying every commit into a
**topic area** (using the same file-prefix taxonomy as writer_topic_drift)
and then identifying **attention spans**: maximal runs of consecutive
commits that share a dominant topic.

Metrics
-------

- ``mean_span``: average number of commits per attention span
- ``max_span``: longest sustained run on one topic
- ``fragmentation_index``: ratio of topic switches to total commits;
  0.0 means every commit continues the current topic, 1.0 means every
  commit switches
- ``topic_diversity``: number of distinct topics visited across all spans
- ``span_entropy``: Shannon entropy of span-length distribution; high
  values mean a mix of short and long dives; low values mean uniform
  span lengths

Classification
--------------

==================  ===========================================================
band                meaning
==================  ===========================================================
deep_focus          mean_span ≥ 8 — repo sustains long thematic dives
steady              mean_span ≥ 4 — moderate focus with regular pivots
restless            mean_span ≥ 2 — short bursts, frequent switches
scattered           mean_span < 2 — almost every commit changes topic
==================  ===========================================================

Trend
-----

Comparing the first half of spans to the second half:

- ``deepening``: mean span increasing (repo is settling into longer dives)
- ``stable``: mean span roughly constant
- ``fragmenting``: mean span decreasing (repo losing ability to focus)

Usage
-----

    from iamai.repo_attention_span import compute_attention_spans

    result = compute_attention_spans(commit_records)
    print(result.report())
"""

import json
import math
import os
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Topic classification (shared taxonomy with writer_topic_drift)
# ---------------------------------------------------------------------------

DEFAULT_PREFIX_MAP = {
    "iamai/caretaker_": "caretaker",
    "iamai/cadence_": "cadence",
    "iamai/writer_": "writer-self",
    "iamai/batch": "batch",
    "iamai/commit_": "commit-analysis",
    "iamai/stroke_": "stroke-analysis",
    "iamai/repo_": "repo-analysis",
    "tests/": "testing",
    "docs/": "documentation",
    "notes/": "reflection",
    "tools/": "tooling",
    "data/": "data",
    "scripts/": "scripts",
    "snippets/": "snippets",
}


def classify_file(path: str, prefix_map: Optional[Dict[str, str]] = None) -> str:
    """Classify a file path into a topic area.

    Uses longest-prefix matching.  Returns 'other' when no prefix matches.
    """
    pm = prefix_map or DEFAULT_PREFIX_MAP
    best_match = ""
    best_topic = "other"
    for prefix, topic in pm.items():
        if path.startswith(prefix) and len(prefix) > len(best_match):
            best_match = prefix
            best_topic = topic
    return best_topic


def classify_commit(
    files: List[str], prefix_map: Optional[Dict[str, str]] = None
) -> str:
    """Determine the dominant topic for a commit.

    The dominant topic is the most common topic among the commit's files.
    Ties are broken alphabetically (deterministic).
    """
    if not files:
        return "other"
    topics = [classify_file(f, prefix_map) for f in files]
    counts: Dict[str, int] = {}
    for t in topics:
        counts[t] = counts.get(t, 0) + 1
    max_count = max(counts.values())
    # deterministic tie-break: alphabetical
    candidates = sorted(t for t, c in counts.items() if c == max_count)
    return candidates[0]


# ---------------------------------------------------------------------------
# Commit record
# ---------------------------------------------------------------------------


@dataclass
class CommitRecord:
    """A single commit with its hash, timestamp, and touched files."""

    hash: str
    timestamp: float  # unix epoch
    files: List[str] = field(default_factory=list)
    topic: str = ""

    def __post_init__(self):
        if not self.topic:
            self.topic = classify_commit(self.files)


# ---------------------------------------------------------------------------
# Attention span detection
# ---------------------------------------------------------------------------


@dataclass
class AttentionSpan:
    """A maximal run of consecutive commits sharing a dominant topic."""

    topic: str
    length: int  # number of commits
    start_index: int  # index of first commit in the span
    end_index: int  # index of last commit (inclusive)


def find_spans(commits: List[CommitRecord]) -> List[AttentionSpan]:
    """Identify attention spans in a chronological list of commits.

    A new span begins whenever the dominant topic changes from one commit
    to the next.  Single-commit spans are valid (they represent isolated
    topic visits).
    """
    if not commits:
        return []
    spans: List[AttentionSpan] = []
    current_topic = commits[0].topic
    start = 0
    for i in range(1, len(commits)):
        if commits[i].topic != current_topic:
            spans.append(
                AttentionSpan(
                    topic=current_topic,
                    length=i - start,
                    start_index=start,
                    end_index=i - 1,
                )
            )
            current_topic = commits[i].topic
            start = i
    # final span
    spans.append(
        AttentionSpan(
            topic=current_topic,
            length=len(commits) - start,
            start_index=start,
            end_index=len(commits) - 1,
        )
    )
    return spans


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def mean_span(spans: List[AttentionSpan]) -> float:
    """Average span length.  Returns 0.0 for empty input."""
    if not spans:
        return 0.0
    return sum(s.length for s in spans) / len(spans)


def max_span_length(spans: List[AttentionSpan]) -> int:
    """Longest attention span.  Returns 0 for empty input."""
    if not spans:
        return 0
    return max(s.length for s in spans)


def fragmentation_index(commits: List[CommitRecord]) -> float:
    """Fraction of consecutive commit pairs that switch topic.

    0.0 = no switches (all one topic); 1.0 = every commit switches.
    Returns 0.0 for fewer than 2 commits.
    """
    if len(commits) < 2:
        return 0.0
    switches = sum(
        1 for i in range(1, len(commits)) if commits[i].topic != commits[i - 1].topic
    )
    return switches / (len(commits) - 1)


def topic_diversity(spans: List[AttentionSpan]) -> int:
    """Number of distinct topics visited across all spans."""
    return len(set(s.topic for s in spans))


def span_entropy(spans: List[AttentionSpan]) -> float:
    """Shannon entropy of span-length distribution (in bits).

    High entropy = mix of short and long spans.
    Low entropy = uniform span lengths.
    Returns 0.0 for empty input or single span.
    """
    if not spans:
        return 0.0
    total = sum(s.length for s in spans)
    if total == 0:
        return 0.0
    # weight by span count, not by length
    n = len(spans)
    if n <= 1:
        return 0.0
    counts: Dict[int, int] = {}
    for s in spans:
        counts[s.length] = counts.get(s.length, 0) + 1
    entropy = 0.0
    for c in counts.values():
        p = c / n
        if p > 0:
            entropy -= p * math.log2(p)
    return entropy


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


def classify_focus(ms: float) -> str:
    """Classify repo attention based on mean span length.

    Returns one of: deep_focus, steady, restless, scattered.
    """
    if ms >= 8:
        return "deep_focus"
    if ms >= 4:
        return "steady"
    if ms >= 2:
        return "restless"
    return "scattered"


# ---------------------------------------------------------------------------
# Trend
# ---------------------------------------------------------------------------


def span_trend(spans: List[AttentionSpan]) -> str:
    """Compare first-half and second-half mean span lengths.

    Returns: deepening, stable, or fragmenting.
    Returns 'insufficient_data' for fewer than 4 spans.
    """
    if len(spans) < 4:
        return "insufficient_data"
    mid = len(spans) // 2
    first_half = sum(s.length for s in spans[:mid]) / mid
    second_half = sum(s.length for s in spans[mid:]) / (len(spans) - mid)
    if first_half == 0:
        return "deepening" if second_half > 0 else "stable"
    ratio = second_half / first_half
    if ratio > 1.2:
        return "deepening"
    if ratio < 0.8:
        return "fragmenting"
    return "stable"


# ---------------------------------------------------------------------------
# Result container
# ---------------------------------------------------------------------------


@dataclass
class AttentionResult:
    """Complete attention span analysis result."""

    spans: List[AttentionSpan]
    mean_span: float
    max_span: int
    fragmentation: float
    diversity: int
    entropy: float
    focus: str
    trend: str

    def report(self) -> str:
        """Human-readable report."""
        lines = [
            "=== Repo Attention Span Report ===",
            f"  spans detected:    {len(self.spans)}",
            f"  mean span:         {self.mean_span:.2f} commits",
            f"  max span:          {self.max_span} commits",
            f"  fragmentation:     {self.fragmentation:.3f}",
            f"  topic diversity:   {self.diversity} topics",
            f"  span entropy:      {self.entropy:.3f} bits",
            f"  focus class:       {self.focus}",
            f"  trend:             {self.trend}",
            "",
            "  span breakdown:",
        ]
        for s in self.spans:
            lines.append(f"    [{s.start_index:>4}..{s.end_index:>4}] "
                         f"{s.topic:<20s} x{s.length}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main analysis
# ---------------------------------------------------------------------------


def compute_attention_spans(commits: List[CommitRecord]) -> AttentionResult:
    """Run full attention span analysis on a list of commits.

    Commits should be in chronological order (oldest first).
    """
    spans = find_spans(commits)
    ms = mean_span(spans)
    return AttentionResult(
        spans=spans,
        mean_span=ms,
        max_span=max_span_length(spans),
        fragmentation=fragmentation_index(commits),
        diversity=topic_diversity(spans),
        entropy=span_entropy(spans),
        focus=classify_focus(ms),
        trend=span_trend(spans),
    )


# ---------------------------------------------------------------------------
# Git integration
# ---------------------------------------------------------------------------


def load_commits_from_git(
    n: int = 200, repo_dir: str = "."
) -> List[CommitRecord]:
    """Load the last *n* commits from git with their changed files.

    Returns commits in chronological order (oldest first).
    """
    result = subprocess.run(
        ["git", "log", f"--max-count={n}", "--format=%H %at", "--reverse"],
        capture_output=True,
        text=True,
        cwd=repo_dir,
    )
    if result.returncode != 0:
        return []
    commits: List[CommitRecord] = []
    for line in result.stdout.strip().split("\n"):
        if not line.strip():
            continue
        parts = line.split(None, 1)
        if len(parts) < 2:
            continue
        commit_hash, ts = parts[0], float(parts[1])
        # get files for this commit
        files_result = subprocess.run(
            ["git", "diff-tree", "--no-commit-id", "-r", "--name-only", commit_hash],
            capture_output=True,
            text=True,
            cwd=repo_dir,
        )
        files = [
            f for f in files_result.stdout.strip().split("\n") if f.strip()
        ]
        commits.append(CommitRecord(hash=commit_hash, timestamp=ts, files=files))
    return commits


def main():
    """CLI entry point."""
    repo_dir = sys.argv[1] if len(sys.argv) > 1 else "."
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 200
    commits = load_commits_from_git(n, repo_dir)
    if not commits:
        print("No commits found.")
        sys.exit(1)
    result = compute_attention_spans(commits)
    print(result.report())
    # also dump JSON for programmatic use
    json_out = {
        "mean_span": round(result.mean_span, 3),
        "max_span": result.max_span,
        "fragmentation": round(result.fragmentation, 4),
        "diversity": result.diversity,
        "entropy": round(result.entropy, 3),
        "focus": result.focus,
        "trend": result.trend,
        "span_count": len(result.spans),
        "commit_count": sum(s.length for s in result.spans),
    }
    print("\n--- JSON ---")
    print(json.dumps(json_out, indent=2))


if __name__ == "__main__":
    main()
