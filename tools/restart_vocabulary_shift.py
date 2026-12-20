#!/usr/bin/env python3
"""restart_vocabulary_shift.py — measure vocabulary discontinuity across restarts.

When the writer process is restarted it may resume with a different
thematic focus than it had before the stop. This tool detects restart
points (gaps in the stroke stream larger than a configurable threshold)
and measures how much the writer's vocabulary shifted across each one.

For every restart point the tool extracts two windows of strokes:

    pre_window   — the N strokes immediately before the gap
    post_window  — the N strokes immediately after the gap

It then computes the Jaccard similarity of the meaningful-word sets
(lowercased, stopword-filtered, min 3 chars) between the two windows.

    shift = 1 - Jaccard(pre_words, post_words)

Classification:

    CONTINUITY     shift < 0.5    writer resumed on similar topics
    DRIFT          shift < 0.7    moderate topic change, acceptable
    PIVOT          shift < 0.85   significant topic change
    RESET          shift >= 0.85  nearly total vocabulary replacement

Usage:
    python3 tools/restart_vocabulary_shift.py
    python3 tools/restart_vocabulary_shift.py --gap-minutes 60 --window 20
    python3 tools/restart_vocabulary_shift.py --json

Exit codes:
    0  all restarts show CONTINUITY or DRIFT
    1  one or more restarts show PIVOT or RESET
    2  error (no strokes, bad arguments, no restarts found)
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent
DEFAULT_STROKES = REPO / "data" / "strokes.jsonl"

# Common English stopwords (minimal set for speed).
STOPWORDS = frozenset(
    "a an the and or but not is are was were be been being have has had do "
    "does did will would shall should can could may might must this that "
    "these those it its i me my we our you your he she they them their "
    "what which who whom how when where why all each every both few many "
    "much some any no nor so if then than too very just about also into "
    "over after before between through during with from for to of at by "
    "as on in up out down off now here there more most less least own "
    "same other new old good bad long short right "
    "early late first last next only still even also already yet"
    .split()
)

CLASSIFICATIONS = {
    "CONTINUITY": (0.0, 0.5),
    "DRIFT": (0.5, 0.7),
    "PIVOT": (0.7, 0.85),
    "RESET": (0.85, 1.01),
}


def parse_timestamp(ts: str) -> datetime:
    """Parse an ISO 8601 timestamp string to a timezone-aware datetime."""
    ts = ts.strip()
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    return datetime.fromisoformat(ts)


def extract_words(text: str) -> set:
    """Extract meaningful words from text (lowercased, >= 3 chars, no stopwords)."""
    import re
    words = set()
    # Split on non-alphanumeric characters so "restart-escalation"
    # becomes ["restart", "escalation"] instead of "restartescalation".
    for token in re.split(r"[^a-z0-9]+", text.lower()):
        if len(token) >= 3 and token not in STOPWORDS:
            words.add(token)
    return words


def load_strokes(path: Path) -> List[dict]:
    """Load strokes from a JSONL file."""
    strokes = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                strokes.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return strokes


def find_restart_points(
    strokes: List[dict], gap_seconds: float
) -> List[Tuple[int, int, float]]:
    """Find indices where gaps exceed the threshold.

    Returns list of (pre_idx, post_idx, gap_seconds) tuples.
    pre_idx is the last stroke before the gap,
    post_idx is the first stroke after the gap.
    """
    restarts = []
    for i in range(1, len(strokes)):
        try:
            t_before = parse_timestamp(strokes[i - 1]["at"])
            t_after = parse_timestamp(strokes[i]["at"])
        except (KeyError, ValueError):
            continue
        gap = (t_after - t_before).total_seconds()
        if gap > gap_seconds:
            restarts.append((i - 1, i, gap))
    return restarts


def window_words(
    strokes: List[dict], center_idx: int, window: int, direction: str
) -> set:
    """Collect all meaningful words from a window of strokes.

    direction: 'pre' collects strokes [center_idx - window + 1 .. center_idx]
               'post' collects strokes [center_idx .. center_idx + window - 1]
    """
    all_words: set = set()
    if direction == "pre":
        start = max(0, center_idx - window + 1)
        end = center_idx + 1
    else:
        start = center_idx
        end = min(len(strokes), center_idx + window)

    for i in range(start, end):
        text = strokes[i].get("text", "")
        all_words |= extract_words(text)
    return all_words


def classify_shift(shift: float) -> str:
    """Classify a vocabulary shift score."""
    for label, (lo, hi) in CLASSIFICATIONS.items():
        if lo <= shift < hi:
            return label
    return "RESET"


@dataclass
class RestartShift:
    """Result for one restart point."""

    pre_idx: int
    post_idx: int
    gap_seconds: float
    pre_word_count: int
    post_word_count: int
    shared_count: int
    jaccard: float
    shift: float
    classification: str


def compute_restart_shifts(
    strokes: List[dict],
    gap_seconds: float = 1800.0,
    window: int = 20,
) -> List[RestartShift]:
    """Compute vocabulary shift for every restart point."""
    restarts = find_restart_points(strokes, gap_seconds)
    results = []
    for pre_idx, post_idx, gap in restarts:
        pre_words = window_words(strokes, pre_idx, window, "pre")
        post_words = window_words(strokes, post_idx, window, "post")

        union = pre_words | post_words
        intersection = pre_words & post_words
        jaccard = len(intersection) / len(union) if union else 0.0
        shift = 1.0 - jaccard

        results.append(
            RestartShift(
                pre_idx=pre_idx,
                post_idx=post_idx,
                gap_seconds=round(gap, 1),
                pre_word_count=len(pre_words),
                post_word_count=len(post_words),
                shared_count=len(intersection),
                jaccard=round(jaccard, 4),
                shift=round(shift, 4),
                classification=classify_shift(shift),
            )
        )
    return results


def worst_classification(shifts: List[RestartShift]) -> str:
    """Return the worst classification among all shifts."""
    severity = {"CONTINUITY": 0, "DRIFT": 1, "PIVOT": 2, "RESET": 3}
    if not shifts:
        return "CONTINUITY"
    return max(shifts, key=lambda s: severity.get(s.classification, 0)).classification


def format_report(shifts: List[RestartShift]) -> str:
    """Format a human-readable report."""
    if not shifts:
        return "No restart points found in the stroke stream."
    lines = [f"Restart vocabulary shift analysis — {len(shifts)} restart(s) detected\n"]
    for i, s in enumerate(shifts, 1):
        gap_min = s.gap_seconds / 60
        lines.append(
            f"  restart {i}: gap {gap_min:.0f}m | "
            f"pre {s.pre_word_count} words, post {s.post_word_count} words, "
            f"shared {s.shared_count} | "
            f"Jaccard {s.jaccard:.3f} | shift {s.shift:.3f} | {s.classification}"
        )
    worst = worst_classification(shifts)
    lines.append(f"\n  worst: {worst}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Restart vocabulary shift analysis")
    parser.add_argument("--strokes", type=Path, default=DEFAULT_STROKES)
    parser.add_argument("--gap-minutes", type=float, default=30.0)
    parser.add_argument("--window", type=int, default=20)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if args.window < 2:
        print("error: --window must be >= 2", file=sys.stderr)
        sys.exit(2)

    strokes = load_strokes(args.strokes)
    if len(strokes) < args.window * 2:
        print("error: not enough strokes for analysis", file=sys.stderr)
        sys.exit(2)

    gap_seconds = args.gap_minutes * 60
    shifts = compute_restart_shifts(strokes, gap_seconds, args.window)

    if args.json:
        print(
            json.dumps(
                [
                    {
                        "pre_idx": s.pre_idx,
                        "post_idx": s.post_idx,
                        "gap_seconds": s.gap_seconds,
                        "pre_word_count": s.pre_word_count,
                        "post_word_count": s.post_word_count,
                        "shared_count": s.shared_count,
                        "jaccard": s.jaccard,
                        "shift": s.shift,
                        "classification": s.classification,
                    }
                    for s in shifts
                ],
                indent=2,
            )
        )
    else:
        print(format_report(shifts))

    worst = worst_classification(shifts)
    severity = {"CONTINUITY": 0, "DRIFT": 1, "PIVOT": 2, "RESET": 3}
    sys.exit(1 if severity.get(worst, 0) >= 2 else 0)


if __name__ == "__main__":
    main()
