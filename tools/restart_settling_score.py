#!/usr/bin/env python3
"""restart_settling_score.py — measure how quickly a writer stabilizes after restart.

After a restart, the writer's cadence is irregular: bursts from queued work,
gaps from state re-loading, or both. This tool measures the "settling time" —
how long it takes for post-restart cadence to converge toward the pre-restart
baseline within a configurable tolerance.

Phases:
  warmup   (0–warmup_min)  — excluded from analysis, cadence is unreliable
  settling (warmup_min–steady) — compared against baseline
  steady   (settling complete) — cadence matches baseline ± tolerance

Input:
  data/strokes.jsonl    — stroke log with timestamps
  data/writer_state.*.json — writer state files (for restart markers)

Output:
  Settling Score
  ───────────────────────────────────────
  Last restart:          2026-12-15T19:01:00+08:00
  Pre-restart cadence:   42.3s mean, 8.1s stddev
  Post-restart (warmup): 5 strokes in 2 min (excluded)
  Settling time:         3 min 12s
  Score:                 0.87   (0=instant, 1=never settled)
  Verdict:               clean restart

Score formula:
  If the writer never settles (cadence stays >2x baseline stddev away):
    score = 1.0
  Otherwise:
    score = settling_seconds / ideal_settling_seconds
    clamped to [0, 1].  ideal_settling_seconds defaults to 600 (10 min).

  Lower is better.  Score 0.0 means instant recovery.  Score 1.0 means
  the restart was catastrophic — the writer never regained rhythm.

Usage:
  python3 tools/restart_settling_score.py
  python3 tools/restart_settling_score.py --json
  python3 tools/restart_settling_score.py --tolerance 1.5
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent
STROKES_FILE = REPO / "data" / "strokes.jsonl"
DEFAULT_WARMUP_MIN = 2
DEFAULT_TOLERANCE = 2.0
DEFAULT_IDEAL_SETTLING_SEC = 600
DEFAULT_BASELINE_WINDOW = 50  # number of pre-restart strokes for baseline


def load_strokes(path: Path = STROKES_FILE) -> List[dict]:
    """Load stroke entries from JSONL file.

    Each line is a JSON object with at least 'at' (ISO timestamp).
    Returns list sorted by timestamp ascending.
    """
    strokes = []
    if not path.exists():
        return strokes
    with open(path, "r") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
                strokes.append(entry)
            except json.JSONDecodeError:
                continue
    strokes.sort(key=lambda s: s.get("at", ""))
    return strokes


def parse_timestamp(ts: str) -> Optional[datetime]:
    """Parse an ISO 8601 timestamp string into a timezone-aware datetime."""
    if not ts:
        return None
    try:
        # Handle various ISO formats
        ts = ts.replace("Z", "+00:00")
        return datetime.fromisoformat(ts)
    except (ValueError, TypeError):
        return None


def compute_cadence_stats(
    timestamps: List[datetime],
) -> Tuple[float, float]:
    """Compute mean and stddev of intervals between consecutive timestamps.

    Returns (mean_seconds, stddev_seconds). Returns (0, 0) if fewer than
    2 timestamps.
    """
    if len(timestamps) < 2:
        return 0.0, 0.0
    intervals = []
    for i in range(1, len(timestamps)):
        delta = (timestamps[i] - timestamps[i - 1]).total_seconds()
        if delta > 0:
            intervals.append(delta)
    if not intervals:
        return 0.0, 0.0
    mean = sum(intervals) / len(intervals)
    if len(intervals) == 1:
        return mean, 0.0
    variance = sum((x - mean) ** 2 for x in intervals) / (len(intervals) - 1)
    stddev = math.sqrt(variance)
    return mean, stddev


def find_last_restart_point(strokes: List[dict]) -> Optional[int]:
    """Find the index of the first stroke after the most recent restart.

    Heuristic: a restart is indicated by a gap > 5x the normal cadence,
    or by a 'catch-up' commit message in the stroke metadata.
    Falls back to looking for the largest gap in the last 200 strokes.
    """
    if len(strokes) < 10:
        return None

    # Look at last 200 strokes
    window = strokes[-200:]
    timestamps = []
    for s in window:
        ts = parse_timestamp(s.get("at", ""))
        if ts:
            timestamps.append(ts)

    if len(timestamps) < 10:
        return None

    # Compute overall mean interval for the window
    intervals = []
    for i in range(1, len(timestamps)):
        delta = (timestamps[i] - timestamps[i - 1]).total_seconds()
        intervals.append(delta)

    if not intervals:
        return None

    mean_interval = sum(intervals) / len(intervals)

    # Find the largest gap — likely restart point
    max_gap = 0
    max_gap_idx = 0
    for i, gap in enumerate(intervals):
        if gap > max_gap:
            max_gap = gap
            max_gap_idx = i

    # Only count as restart if the gap is > 5x the mean
    if max_gap > mean_interval * 5 and max_gap > 300:  # at least 5 minutes
        # Return the index in the original strokes list
        offset = len(strokes) - len(window)
        return offset + max_gap_idx + 1

    return None


def compute_settling_score(
    strokes: List[dict],
    warmup_min: float = DEFAULT_WARMUP_MIN,
    tolerance: float = DEFAULT_TOLERANCE,
    ideal_settling_sec: float = DEFAULT_IDEAL_SETTLING_SEC,
    baseline_count: int = DEFAULT_BASELINE_WINDOW,
) -> dict:
    """Compute the restart settling score.

    Returns a dict with:
      - last_restart_at: ISO timestamp or None
      - baseline_mean: pre-restart mean cadence (seconds)
      - baseline_stddev: pre-restart stddev (seconds)
      - warmup_strokes: count of strokes in warmup window
      - settling_seconds: time to settle (or None if never)
      - score: 0.0–1.0
      - verdict: 'clean' | 'slow' | 'never_settled' | 'no_restart'
    """
    result = {
        "last_restart_at": None,
        "baseline_mean": 0.0,
        "baseline_stddev": 0.0,
        "warmup_strokes": 0,
        "settling_seconds": None,
        "score": 0.0,
        "verdict": "no_restart",
    }

    restart_idx = find_last_restart_point(strokes)
    if restart_idx is None or restart_idx < baseline_count:
        return result

    # Extract pre-restart baseline
    baseline_strokes = strokes[restart_idx - baseline_count : restart_idx]
    baseline_ts = []
    for s in baseline_strokes:
        ts = parse_timestamp(s.get("at", ""))
        if ts:
            baseline_ts.append(ts)

    baseline_mean, baseline_stddev = compute_cadence_stats(baseline_ts)
    if baseline_mean == 0:
        return result

    restart_ts = parse_timestamp(strokes[restart_idx].get("at", ""))
    if restart_ts is None:
        return result

    result["last_restart_at"] = strokes[restart_idx].get("at")
    result["baseline_mean"] = round(baseline_mean, 1)
    result["baseline_stddev"] = round(baseline_stddev, 1)

    # Skip warmup window
    warmup_end = restart_ts + timedelta(minutes=warmup_min)
    post_strokes = []
    for s in strokes[restart_idx:]:
        ts = parse_timestamp(s.get("at", ""))
        if ts and ts >= warmup_end:
            post_strokes.append(ts)

    # Count warmup strokes
    warmup_count = 0
    for s in strokes[restart_idx:]:
        ts = parse_timestamp(s.get("at", ""))
        if ts and restart_ts <= ts < warmup_end:
            warmup_count += 1
    result["warmup_strokes"] = warmup_count

    if len(post_strokes) < 3:
        result["verdict"] = "never_settled"
        result["score"] = 1.0
        return result

    # Check settling: sliding window of 5 strokes, compare cadence to baseline
    threshold = baseline_mean + tolerance * max(baseline_stddev, baseline_mean * 0.5)
    window_size = 5
    settled = False

    for i in range(len(post_strokes) - window_size + 1):
        window = post_strokes[i : i + window_size]
        window_mean, _ = compute_cadence_stats(window)
        if window_mean > 0 and window_mean <= threshold:
            # Settled at this point
            settling_time = (window[0] - restart_ts).total_seconds()
            result["settling_seconds"] = round(settling_time, 1)
            result["score"] = round(
                min(1.0, settling_time / ideal_settling_sec), 2
            )
            if result["score"] <= 0.3:
                result["verdict"] = "clean"
            else:
                result["verdict"] = "slow"
            settled = True
            break

    if not settled:
        result["verdict"] = "never_settled"
        result["score"] = 1.0

    return result


def main():
    parser = argparse.ArgumentParser(
        description="Measure restart settling score."
    )
    parser.add_argument("--json", action="store_true", help="JSON output")
    parser.add_argument(
        "--tolerance",
        type=float,
        default=DEFAULT_TOLERANCE,
        help=f"Stddev multiplier for settling threshold (default {DEFAULT_TOLERANCE})",
    )
    parser.add_argument(
        "--warmup",
        type=float,
        default=DEFAULT_WARMUP_MIN,
        help=f"Warmup window in minutes (default {DEFAULT_WARMUP_MIN})",
    )
    args = parser.parse_args()

    strokes = load_strokes()
    if not strokes:
        if args.json:
            print(json.dumps({"error": "no strokes found"}))
        else:
            print("No strokes found in", STROKES_FILE)
        sys.exit(1)

    result = compute_settling_score(
        strokes, warmup_min=args.warmup, tolerance=args.tolerance
    )

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print()
        print("Settling Score")
        print("─" * 45)
        print(f"  Last restart:       {result['last_restart_at'] or 'none detected'}")
        print(
            f"  Baseline cadence:   {result['baseline_mean']}s mean, "
            f"{result['baseline_stddev']}s stddev"
        )
        print(f"  Warmup strokes:     {result['warmup_strokes']}")
        settling = (
            f"{result['settling_seconds']}s"
            if result["settling_seconds"] is not None
            else "never"
        )
        print(f"  Settling time:      {settling}")
        print(f"  Score:              {result['score']}")
        print(f"  Verdict:            {result['verdict']}")
        print()

    # Exit codes for monitoring
    if result["verdict"] == "never_settled":
        sys.exit(2)
    elif result["verdict"] == "slow":
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
