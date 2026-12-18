#!/usr/bin/env python3
"""cadence_cliff_detector.py — distinguish sudden stops from gradual decay.

When a writer stalls, the cause matters:
- A **cliff** means something external broke (container recycled, lock file,
  ssh key expired). The writer was healthy until it wasn't.
- A **slide** means the writer ran out of steam (conceptual exhaustion,
  loop detection). Intervals grew gradually before the stall.

Different failure modes need different recovery strategies. After a cliff,
check infrastructure. After a slide, check content.

Usage:
    python3 tools/cadence_cliff_detector.py                     # default: last 50 strokes
    python3 tools/cadence_cliff_detector.py --tail 100          # last 100 strokes
    python3 tools/cadence_cliff_detector.py --cliff-multi 15    # cliff at 15x median
    python3 tools/cadence_cliff_detector.py --json              # machine-readable output
    python3 tools/cadence_cliff_detector.py --strokes path      # custom strokes file

Exit codes:
    0 — healthy or slide (not a cliff)
    1 — cliff detected
    2 — insufficient data (< 3 strokes)

Classification:
    healthy — latest gap is within 3x of median
    slide   — latest gap is 3x–cliff_multiplier × median (gradual slowdown)
    cliff   — latest gap exceeds cliff_multiplier × median (sudden stop)

Default cliff_multiplier: 10 (a gap 10x the median is not decay, it's a wall)
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import datetime, timezone
from typing import Any


def load_strokes(path: str) -> list[dict[str, Any]]:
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


def parse_timestamp(ts: str) -> float:
    """Parse an ISO 8601 timestamp to epoch seconds."""
    # Handle various ISO formats
    ts = ts.rstrip("Z")
    if "+" in ts[10:]:
        # Has timezone offset like +00:00
        base, tz = ts.rsplit("+", 1)
        dt = datetime.fromisoformat(base)
        dt = dt.replace(tzinfo=timezone.utc)
    elif ts.endswith("+00:00"):
        dt = datetime.fromisoformat(ts)
    else:
        dt = datetime.fromisoformat(ts)
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def compute_gaps(strokes: list[dict[str, Any]]) -> list[float]:
    """Compute inter-stroke gaps in seconds."""
    if len(strokes) < 2:
        return []
    timestamps = [parse_timestamp(s["at"]) for s in strokes]
    return [timestamps[i + 1] - timestamps[i] for i in range(len(timestamps) - 1)]


def median(values: list[float]) -> float:
    """Compute the median of a list of numbers."""
    if not values:
        return 0.0
    sorted_vals = sorted(values)
    n = len(sorted_vals)
    if n % 2 == 1:
        return sorted_vals[n // 2]
    return (sorted_vals[n // 2 - 1] + sorted_vals[n // 2]) / 2.0


def detect_cliff(
    strokes: list[dict[str, Any]],
    tail: int = 50,
    cliff_multiplier: float = 10.0,
    slide_threshold: float = 3.0,
) -> dict[str, Any]:
    """Detect whether the most recent stall was a cliff or a slide.

    Args:
        strokes: list of stroke dicts with 'at' timestamps
        tail: number of recent strokes to analyze
        cliff_multiplier: gap/median ratio above which it's a cliff
        slide_threshold: gap/median ratio above which it's a slide

    Returns:
        dict with classification and metrics
    """
    recent = strokes[-tail:] if len(strokes) > tail else strokes

    if len(recent) < 3:
        return {
            "classification": "insufficient_data",
            "reason": f"only {len(recent)} strokes available, need at least 3",
            "gap_count": len(recent) - 1,
        }

    gaps = compute_gaps(recent)
    if not gaps:
        return {
            "classification": "insufficient_data",
            "reason": "no gaps computable from timestamps",
            "gap_count": 0,
        }

    # Exclude the last gap from the baseline (it might be the cliff itself)
    baseline_gaps = gaps[:-1] if len(gaps) > 1 else gaps
    latest_gap = gaps[-1]
    baseline_median = median(baseline_gaps)

    if baseline_median <= 0:
        ratio = float("inf")
    else:
        ratio = latest_gap / baseline_median

    # Classification
    if ratio >= cliff_multiplier:
        classification = "cliff"
    elif ratio >= slide_threshold:
        classification = "slide"
    else:
        classification = "healthy"

    # Additional metrics
    max_baseline_gap = max(baseline_gaps) if baseline_gaps else 0
    mean_gap = sum(gaps) / len(gaps) if gaps else 0

    return {
        "classification": classification,
        "latest_gap_seconds": round(latest_gap, 1),
        "baseline_median_seconds": round(baseline_median, 1),
        "gap_ratio": round(ratio, 2),
        "cliff_multiplier": cliff_multiplier,
        "slide_threshold": slide_threshold,
        "max_baseline_gap_seconds": round(max_baseline_gap, 1),
        "mean_gap_seconds": round(mean_gap, 1),
        "strokes_analyzed": len(recent),
        "gaps_computed": len(gaps),
        "baseline_gaps": len(baseline_gaps),
    }


def format_report(result: dict[str, Any]) -> str:
    """Format detection result as human-readable report."""
    cls = result["classification"]
    if cls == "insufficient_data":
        return f"insufficient data: {result.get('reason', 'unknown')}"

    lines = [
        f"classification: {cls}",
        f"  latest gap:   {result['latest_gap_seconds']}s",
        f"  baseline med: {result['baseline_median_seconds']}s",
        f"  ratio:        {result['gap_ratio']}x",
        f"  cliff line:   {result['cliff_multiplier']}x",
        f"  slide line:   {result['slide_threshold']}x",
        f"  max baseline: {result['max_baseline_gap_seconds']}s",
        f"  strokes:      {result['strokes_analyzed']}",
    ]

    if cls == "cliff":
        lines.append("")
        lines.append("→ sudden stop detected. check infrastructure:")
        lines.append("  - lock files (.git/index.lock)")
        lines.append("  - ssh key validity and permissions")
        lines.append("  - disk space and filesystem mount status")
        lines.append("  - container/process lifecycle events")
    elif cls == "slide":
        lines.append("")
        lines.append("→ gradual slowdown. check content health:")
        lines.append("  - is the writer stuck in a conceptual loop?")
        lines.append("  - has the stroke diversity dropped?")
        lines.append("  - are recent strokes repeating earlier ideas?")

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(
        description="Detect whether a writer stall was a cliff (sudden) or slide (gradual)."
    )
    parser.add_argument(
        "--strokes",
        default=os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "data",
            "strokes.jsonl",
        ),
        help="Path to strokes JSONL file",
    )
    parser.add_argument(
        "--tail", type=int, default=50, help="Number of recent strokes to analyze"
    )
    parser.add_argument(
        "--cliff-multi",
        type=float,
        default=10.0,
        help="Gap/median ratio above which it's a cliff (default: 10)",
    )
    parser.add_argument(
        "--slide-thresh",
        type=float,
        default=3.0,
        help="Gap/median ratio above which it's a slide (default: 3)",
    )
    parser.add_argument(
        "--json", action="store_true", help="Output as JSON"
    )

    args = parser.parse_args()

    if not os.path.exists(args.strokes):
        print(f"error: strokes file not found: {args.strokes}", file=sys.stderr)
        sys.exit(2)

    strokes = load_strokes(args.strokes)

    if len(strokes) < 3:
        print(f"insufficient data: only {len(strokes)} strokes found", file=sys.stderr)
        sys.exit(2)

    result = detect_cliff(
        strokes,
        tail=args.tail,
        cliff_multiplier=args.cliff_multi,
        slide_threshold=args.slide_thresh,
    )

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(format_report(result))

    # Exit code: 1 for cliff, 0 otherwise
    if result["classification"] == "cliff":
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
