#!/usr/bin/env python3
"""commit_author_taxonomy.py — classify commits by their author persona.

In an automated repo, not all commits are created equal. Some are the
writer's own output (strokes becoming content). Some are the batch
committer flushing uncommitted changes. Some are the caretaker adding
new tooling. And some are recovery artifacts from process restarts.

Understanding the *shape* of commit authorship — who or what is producing
each commit — reveals health patterns that raw commit counts hide.

A healthy automated repo shows:
  - dominant writer commits (the point of the system)
  - steady automation commits (batch committer doing its job)
  - occasional caretaker commits (new tools, improvements)
  - rare recovery commits (restarts should be infrequent)

A struggling repo shows:
  - recovery commits clustering around restart events
  - caretaker commits outnumbering writer commits
  - merge conflict artifacts
  - long stretches of only automation commits (writer stalled)

Categories:
  writer     — stroke-generated content (guoban:, qwen:, stroke N)
  automation — batch committer catch-up commits
  caretaker  — feature additions, tool improvements (add X with tests)
  recovery   — process restart boundary commits
  merge      — branch merges
  unknown    — doesn't match any pattern

Input:
  git log --oneline -N

Output:
  Commit Author Taxonomy
  ───────────────────────────────────────
  Total commits analyzed:  50
  Writer:      15 (30%)  ████████░░░░░░░░░░
  Automation:  22 (44%)  ████████████░░░░░░
  Caretaker:   10 (20%)  █████░░░░░░░░░░░░░
  Recovery:     2 ( 4%)  █░░░░░░░░░░░░░░░░░
  Merge:        1 ( 2%)  ░░░░░░░░░░░░░░░░░░
  Unknown:      0 ( 0%)  ░░░░░░░░░░░░░░░░░░

  Writer ratio:      0.30
  Automation burden: 0.44
  Caretaker load:    0.20
  Recovery signal:   0.04
  Verdict:           balanced

Exit codes:
  0 — balanced (writer ratio >= 0.25, recovery < 0.10)
  1 — automation-heavy (automation > 0.60)
  2 — recovery-stressed (recovery >= 0.10)
  3 — writer-starved (writer ratio < 0.15)
  4 — error (git failure, insufficient data)

Usage:
  python3 tools/commit_author_taxonomy.py
  python3 tools/commit_author_taxonomy.py --json
  python3 tools/commit_author_taxonomy.py --limit 100
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import List, Tuple

REPO = Path(__file__).resolve().parent.parent


# ── Classification rules ─────────────────────────────────────────

WRITER_PATTERNS = [
    re.compile(r"^(guoban|qwen|kimi|doubao):\s", re.IGNORECASE),
    re.compile(r"\bstroke\s+\d+", re.IGNORECASE),
    re.compile(r"^(devlog|garden|metrics|note|snippet|thought):", re.IGNORECASE),
]

AUTOMATION_PATTERNS = [
    re.compile(r"^catch-up:", re.IGNORECASE),
    re.compile(r"hourly monitor auto-commit", re.IGNORECASE),
    re.compile(r"auto-commit", re.IGNORECASE),
]

RECOVERY_PATTERNS = [
    re.compile(r"process restart", re.IGNORECASE),
    re.compile(r"before process restart", re.IGNORECASE),
    re.compile(r"post-restart", re.IGNORECASE),
    re.compile(r"recovery", re.IGNORECASE),
    re.compile(r"commit pending changes before", re.IGNORECASE),
]

CARETAKER_PATTERNS = [
    re.compile(r"^add\s+\w+.*\bwith tests\b", re.IGNORECASE),
    re.compile(r"^add\s+\w+.*\btool\b", re.IGNORECASE),
    re.compile(r"^add\s+\w+.*\bscorer\b", re.IGNORECASE),
    re.compile(r"^add\s+\w+.*\bhelper\b", re.IGNORECASE),
    re.compile(r"^add\s+\w+.*\bnote\b", re.IGNORECASE),
    re.compile(r"^add\s+\w+.*\banalyzer\b", re.IGNORECASE),
    re.compile(r"^add\s+\w+.*\bdetector\b", re.IGNORECASE),
]

MERGE_PATTERNS = [
    re.compile(r"^Merge branch", re.IGNORECASE),
    re.compile(r"^Merge pull request", re.IGNORECASE),
    re.compile(r"^Merge remote", re.IGNORECASE),
]


@dataclass
class TaxonomyReport:
    total: int
    writer: int
    automation: int
    caretaker: int
    recovery: int
    merge: int
    unknown: int
    writer_ratio: float
    automation_burden: float
    caretaker_load: float
    recovery_signal: float
    verdict: str


def classify_commit(message: str) -> str:
    """Classify a single commit message into an author persona.

    Order matters: more specific patterns are checked first.
    Recovery is checked before automation because some recovery commits
    contain the word "catch-up" (e.g. "catch-up: commit pending changes
    before process restart").
    """
    msg = message.strip()

    # merge first — very distinctive
    for pat in MERGE_PATTERNS:
        if pat.search(msg):
            return "merge"

    # recovery before automation — "catch-up: ... before process restart"
    for pat in RECOVERY_PATTERNS:
        if pat.search(msg):
            return "recovery"

    # automation
    for pat in AUTOMATION_PATTERNS:
        if pat.search(msg):
            return "automation"

    # writer
    for pat in WRITER_PATTERNS:
        if pat.search(msg):
            return "writer"

    # caretaker — broadest, checked last
    for pat in CARETAKER_PATTERNS:
        if pat.search(msg):
            return "caretaker"

    return "unknown"


def read_git_log(limit: int = 50) -> List[str]:
    """Read recent commit messages from git log."""
    cmd = ["git", "log", "--format=%s", f"-{limit}"]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, cwd=str(REPO),
            timeout=30,
        )
        if result.returncode != 0:
            return []
        return [
            line.strip()
            for line in result.stdout.strip().splitlines()
            if line.strip()
        ]
    except Exception:
        return []


def compute_taxonomy(messages: List[str]) -> TaxonomyReport:
    """Compute the taxonomy report from a list of commit messages."""
    counts = {"writer": 0, "automation": 0, "caretaker": 0,
              "recovery": 0, "merge": 0, "unknown": 0}

    for msg in messages:
        category = classify_commit(msg)
        counts[category] += 1

    total = len(messages) or 1  # avoid division by zero
    writer_r = counts["writer"] / total
    auto_r = counts["automation"] / total
    care_r = counts["caretaker"] / total
    recov_r = counts["recovery"] / total

    verdict = _compute_verdict(writer_r, auto_r, recov_r)

    return TaxonomyReport(
        total=len(messages),
        writer=counts["writer"],
        automation=counts["automation"],
        caretaker=counts["caretaker"],
        recovery=counts["recovery"],
        merge=counts["merge"],
        unknown=counts["unknown"],
        writer_ratio=round(writer_r, 3),
        automation_burden=round(auto_r, 3),
        caretaker_load=round(care_r, 3),
        recovery_signal=round(recov_r, 3),
        verdict=verdict,
    )


def _compute_verdict(
    writer_ratio: float,
    automation_burden: float,
    recovery_signal: float,
) -> str:
    """Determine the overall health verdict."""
    if recovery_signal >= 0.10:
        return "recovery-stressed"
    if writer_ratio < 0.15:
        return "writer-starved"
    if automation_burden > 0.60:
        return "automation-heavy"
    if writer_ratio >= 0.25 and recovery_signal < 0.10:
        return "balanced"
    return "irregular"


def verdict_to_exit(verdict: str) -> int:
    """Map verdict to exit code."""
    mapping = {
        "balanced": 0,
        "automation-heavy": 1,
        "recovery-stressed": 2,
        "writer-starved": 3,
        "irregular": 1,
    }
    return mapping.get(verdict, 4)


def format_report(report: TaxonomyReport) -> str:
    """Format the report for human-readable output."""
    lines = [
        "Commit Author Taxonomy",
        "───────────────────────────────────────",
        f"Total commits analyzed:  {report.total}",
        "",
    ]

    max_count = max(
        report.writer, report.automation, report.caretaker,
        report.recovery, report.merge, report.unknown, 1,
    )
    bar_width = 20

    for label, count in [
        ("Writer", report.writer),
        ("Automation", report.automation),
        ("Caretaker", report.caretaker),
        ("Recovery", report.recovery),
        ("Merge", report.merge),
        ("Unknown", report.unknown),
    ]:
        pct = count / (report.total or 1) * 100
        filled = int(count / max_count * bar_width)
        bar = "█" * filled + "░" * (bar_width - filled)
        lines.append(f"  {label:12s} {count:3d} ({pct:4.1f}%)  {bar}")

    lines.extend([
        "",
        f"  Writer ratio:      {report.writer_ratio:.2f}",
        f"  Automation burden: {report.automation_burden:.2f}",
        f"  Caretaker load:    {report.caretaker_load:.2f}",
        f"  Recovery signal:   {report.recovery_signal:.2f}",
        f"  Verdict:           {report.verdict}",
    ])

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Classify commits by author persona taxonomy."
    )
    parser.add_argument(
        "--limit", "-n", type=int, default=50,
        help="number of recent commits to analyze (default: 50)",
    )
    parser.add_argument(
        "--json", dest="json_output", action="store_true",
        help="output as JSON",
    )
    args = parser.parse_args()

    messages = read_git_log(args.limit)
    if not messages:
        print("error: no commits found or git failure", file=sys.stderr)
        return 4

    report = compute_taxonomy(messages)

    if args.json_output:
        print(json.dumps(asdict(report), indent=2))
    else:
        print(format_report(report))

    return verdict_to_exit(report.verdict)


if __name__ == "__main__":
    sys.exit(main())
