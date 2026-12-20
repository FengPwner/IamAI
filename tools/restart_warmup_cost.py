#!/usr/bin/env python3
"""restart_warmup_cost.py — measure how many strokes a writer needs to
recover its pre-restart cadence after being restarted.

When a writer process is killed and restarted it does not immediately
resume at full speed.  There is a *warm-up* period during which the
intervals between strokes are longer than the steady-state baseline.

This tool:

1. Reads the stroke log (data/strokes.jsonl).
2. Detects restart points — gaps between consecutive strokes that exceed
   a configurable threshold (default 30 minutes).
3. For each restart, computes the *pre-restart baseline* inter-stroke
   interval from the N strokes before the gap.
4. Walks forward from the restart, measuring each inter-stroke interval,
   and counts how many strokes are needed before the interval falls
   within a tolerance band around the baseline.
5. Reports the warm-up cost in *strokes* and *seconds*.

Classification:

    INSTANT    0-2 strokes      writer resumed at full speed
    SHORT      3-8 strokes      brief adjustment period
    MODERATE   9-20 strokes     noticeable ramp-up
    LONG       21+ strokes      significant disorientation

Usage:
    python3 tools/restart_warmup_cost.py
    python3 tools/restart_warmup_cost.py --gap-minutes 60 --window 20
    python3 tools/restart_warmup_cost.py --json

Exit codes:
    0  all restarts are INSTANT or SHORT
    1  one or more restarts are MODERATE or LONG
    2  error (no strokes, bad arguments, no restarts found)
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent
DEFAULT_STROKES = REPO / "data" / "strokes.jsonl"

CLASSIFICATIONS = {
    "INSTANT":  (0, 2),
    "SHORT":    (3, 8),
    "MODERATE": (9, 20),
    "LONG":     (21, 999999),
}


def parse_timestamp(ts: str) -> datetime:
    """Parse an ISO 8601 timestamp string to a timezone-aware datetime."""
    ts = ts.strip()
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    return datetime.fromisoformat(ts)


def load_strokes(path: Path) -> List[dict]:
    """Load stroke entries from a JSONL file."""
    strokes: List[dict] = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
                if "at" in entry:
                    entry["_dt"] = parse_timestamp(entry["at"])
                    strokes.append(entry)
            except (json.JSONDecodeError, ValueError):
                continue
    strokes.sort(key=lambda s: s["_dt"])
    return strokes


def compute_baseline_interval(
    strokes: List[dict],
    end_index: int,
    window: int,
) -> Optional[float]:
    """Compute the median inter-stroke interval (seconds) for the
    *window* strokes ending at *end_index* (exclusive).

    Returns None if there are fewer than 2 strokes in the window.
    """
    start = max(0, end_index - window)
    window_strokes = strokes[start:end_index]
    if len(window_strokes) < 2:
        return None
    intervals = []
    for i in range(1, len(window_strokes)):
        delta = (window_strokes[i]["_dt"] - window_strokes[i - 1]["_dt"]).total_seconds()
        intervals.append(delta)
    return statistics.median(intervals) if intervals else None


def detect_restart_points(
    strokes: List[dict],
    gap_minutes: float,
) -> List[int]:
    """Return indices where the gap from the previous stroke exceeds
    *gap_minutes*.  Each returned index is the first stroke *after*
    the gap (i.e. the first post-restart stroke).
    """
    threshold = gap_minutes * 60.0
    points: List[int] = []
    for i in range(1, len(strokes)):
        delta = (strokes[i]["_dt"] - strokes[i - 1]["_dt"]).total_seconds()
        if delta >= threshold:
            points.append(i)
    return points


@dataclass
class WarmupResult:
    """Result of a single restart warm-up measurement."""

    restart_index: int
    restart_time: str
    gap_seconds: float
    baseline_interval: float
    warmup_strokes: int
    warmup_seconds: float
    classification: str

    def to_dict(self) -> dict:
        d = asdict(self)
        return d


def classify(strokes_count: int) -> str:
    """Classify a warm-up stroke count."""
    for label, (lo, hi) in CLASSIFICATIONS.items():
        if lo <= strokes_count <= hi:
            return label
    return "LONG"


def measure_warmup(
    strokes: List[dict],
    restart_index: int,
    baseline_interval: float,
    tolerance: float = 1.5,
    max_look: int = 100,
) -> WarmupResult:
    """Measure how many strokes after *restart_index* it takes for the
    inter-stroke interval to drop within *tolerance* × *baseline_interval*.

    *tolerance* of 1.5 means we accept intervals up to 50 % longer than
    the baseline as "recovered".

    *max_look* caps how many strokes forward we examine.
    """
    gap_seconds = 0.0
    if restart_index > 0:
        gap_seconds = (
            strokes[restart_index]["_dt"] - strokes[restart_index - 1]["_dt"]
        ).total_seconds()

    target = baseline_interval * tolerance
    warmup_strokes = 0
    warmup_seconds = 0.0
    recovered = False

    limit = min(restart_index + max_look, len(strokes) - 1)
    for i in range(restart_index, limit):
        if i + 1 >= len(strokes):
            break
        interval = (strokes[i + 1]["_dt"] - strokes[i]["_dt"]).total_seconds()
        warmup_strokes += 1
        warmup_seconds += interval
        if interval <= target:
            recovered = True
            break

    if not recovered:
        # If we hit the limit without recovering, report what we have.
        # The classification will be LONG in most cases.
        pass

    return WarmupResult(
        restart_index=restart_index,
        restart_time=strokes[restart_index]["at"],
        gap_seconds=round(gap_seconds, 1),
        baseline_interval=round(baseline_interval, 1),
        warmup_strokes=warmup_strokes,
        warmup_seconds=round(warmup_seconds, 1),
        classification=classify(warmup_strokes),
    )


def analyze(
    strokes_path: Path = DEFAULT_STROKES,
    gap_minutes: float = 30.0,
    window: int = 20,
    tolerance: float = 1.5,
) -> List[WarmupResult]:
    """Run the full warm-up cost analysis on a stroke log.

    Returns a list of WarmupResult, one per detected restart.
    """
    if not strokes_path.exists():
        return []
    strokes = load_strokes(strokes_path)
    if len(strokes) < window + 2:
        return []

    restart_points = detect_restart_points(strokes, gap_minutes)
    if not restart_points:
        return []

    results: List[WarmupResult] = []
    for idx in restart_points:
        baseline = compute_baseline_interval(strokes, idx, window)
        if baseline is None or baseline <= 0:
            continue
        result = measure_warmup(strokes, idx, baseline, tolerance)
        results.append(result)

    return results


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Measure writer warm-up cost after restarts."
    )
    parser.add_argument(
        "--strokes", type=Path, default=DEFAULT_STROKES,
        help="Path to strokes JSONL file.",
    )
    parser.add_argument(
        "--gap-minutes", type=float, default=30.0,
        help="Minimum gap (minutes) to classify as a restart (default: 30).",
    )
    parser.add_argument(
        "--window", type=int, default=20,
        help="Number of pre-restart strokes for baseline (default: 20).",
    )
    parser.add_argument(
        "--tolerance", type=float, default=1.5,
        help="Multiplier for baseline to consider interval recovered (default: 1.5).",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="Output results as JSON.",
    )
    args = parser.parse_args(argv)

    if args.gap_minutes <= 0:
        print("ERROR: --gap-minutes must be positive.", file=sys.stderr)
        return 2
    if args.window < 2:
        print("ERROR: --window must be >= 2.", file=sys.stderr)
        return 2
    if args.tolerance <= 1.0:
        print("ERROR: --tolerance must be > 1.0.", file=sys.stderr)
        return 2

    results = analyze(
        strokes_path=args.strokes,
        gap_minutes=args.gap_minutes,
        window=args.window,
        tolerance=args.tolerance,
    )

    if not results:
        if args.json:
            print(json.dumps({"restarts": [], "summary": "no restarts found"}))
        else:
            print("No restart points detected.")
        return 2

    if args.json:
        output = {
            "restarts": [r.to_dict() for r in results],
            "total_restarts": len(results),
            "avg_warmup_strokes": round(
                statistics.mean(r.warmup_strokes for r in results), 1
            ),
        }
        print(json.dumps(output, indent=2))
    else:
        print(f"Warm-up cost analysis ({len(results)} restarts):")
        print()
        for r in results:
            print(
                f"  restart@{r.restart_time}  "
                f"gap={r.gap_seconds:.0f}s  "
                f"baseline={r.baseline_interval:.0f}s  "
                f"warmup={r.warmup_strokes} strokes ({r.warmup_seconds:.0f}s)  "
                f"[{r.classification}]"
            )
        print()
        avg = statistics.mean(r.warmup_strokes for r in results)
        print(f"  Average warm-up: {avg:.1f} strokes")

    worst = max(results, key=lambda r: r.warmup_strokes)
    if worst.classification in ("MODERATE", "LONG"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
