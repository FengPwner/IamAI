#!/usr/bin/env python3
"""settling_period — how fast does a writer find its rhythm after restart.

After every restart there is a settling period: the gap between process
start and the moment consecutive stroke intervals stabilise.  A clean
restart settles in seconds; a degraded one takes minutes or never
finds cadence at all.

This tool measures that period from the stroke log (data/strokes.jsonl)
by looking at the first N strokes after a given timestamp and computing
when the rolling interval variance drops below a threshold.

Severity classes:
    FAST       < 30 seconds   — clean restart, immediate cadence
    NORMAL     30–120 seconds — typical warmup
    SLOW       2–5 minutes    — something delayed settling
    STRUGGLING > 5 minutes    — restart quality is poor
    UNSETTLED  never settles  — writer may be stuck or producing
                                irregular output

Usage:
    python3 tools/settling_period.py                          # latest restart
    python3 tools/settling_period.py --since "2026-12-19T09:01:00"
    python3 tools/settling_period.py --json                   # machine-readable
    python3 tools/settling_period.py --window 5               # rolling window size
    python3 tools/settling_period.py --threshold 10           # variance threshold (seconds²)

Exit codes:
    0  settled (FAST or NORMAL)
    1  slow or struggling
    2  unsettled or insufficient data
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from statistics import variance

REPO = Path(__file__).resolve().parent.parent
STROKES_FILE = REPO / "data" / "strokes.jsonl"

# Severity thresholds in seconds
FAST_MAX = 30
NORMAL_MAX = 120
SLOW_MAX = 300

DEFAULT_WINDOW = 5
DEFAULT_VARIANCE_THRESHOLD = 10.0  # seconds²


def _load_strokes(path: Path | None = None) -> list[dict]:
    """Load all strokes from the JSONL file."""
    p = path or STROKES_FILE
    if not p.exists():
        return []
    strokes = []
    with open(p) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                strokes.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return strokes


def _parse_ts(ts_str: str) -> datetime:
    """Parse an ISO timestamp, handling various formats."""
    for fmt in (
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%S",
    ):
        try:
            return datetime.strptime(ts_str, fmt)
        except ValueError:
            continue
    raise ValueError(f"cannot parse timestamp: {ts_str}")


def _strokes_after(strokes: list[dict], since: datetime) -> list[dict]:
    """Filter strokes to those at or after `since`."""
    result = []
    for s in strokes:
        try:
            ts = _parse_ts(s["at"])
            if ts >= since:
                result.append(s)
        except (KeyError, ValueError):
            continue
    return result


def compute_intervals(strokes: list[dict]) -> list[float]:
    """Compute seconds between consecutive strokes."""
    if len(strokes) < 2:
        return []
    intervals = []
    for i in range(1, len(strokes)):
        try:
            t0 = _parse_ts(strokes[i - 1]["at"])
            t1 = _parse_ts(strokes[i]["at"])
            delta = (t1 - t0).total_seconds()
            if delta >= 0:
                intervals.append(delta)
        except (KeyError, ValueError):
            continue
    return intervals


def find_settling_point(
    intervals: list[float],
    window: int = DEFAULT_WINDOW,
    threshold: float = DEFAULT_VARIANCE_THRESHOLD,
) -> int | None:
    """Return the index at which rolling variance first drops below threshold.

    The settling point is the *end* of the first window whose variance is
    below `threshold`.  Returns None if no such window exists.

    The index is 0-based relative to the intervals list and represents
    the number of intervals consumed before cadence stabilised.
    """
    if len(intervals) < window:
        return None

    for i in range(len(intervals) - window + 1):
        chunk = intervals[i : i + window]
        v = variance(chunk) if len(chunk) >= 2 else 0.0
        if v < threshold:
            return i + window  # number of intervals used to reach stability
    return None


def classify(seconds: float | None) -> str:
    """Map settling seconds to severity label."""
    if seconds is None:
        return "UNSETTLED"
    if seconds <= FAST_MAX:
        return "FAST"
    if seconds <= NORMAL_MAX:
        return "NORMAL"
    if seconds <= SLOW_MAX:
        return "SLOW"
    return "STRUGGLING"


def settling_seconds_from_intervals(intervals: list[float], settle_idx: int | None) -> float | None:
    """Convert interval-index settling point to wall-clock seconds."""
    if settle_idx is None:
        return None
    if settle_idx == 0:
        return 0.0
    return sum(intervals[:settle_idx])


def measure(
    since: datetime | None = None,
    strokes_path: Path | None = None,
    window: int = DEFAULT_WINDOW,
    threshold: float = DEFAULT_VARIANCE_THRESHOLD,
) -> dict:
    """Full measurement: load strokes, find settling point, classify.

    Returns a dict with keys:
        since, total_strokes, intervals_count, settling_index,
        settling_seconds, severity, median_interval, mean_interval
    """
    all_strokes = _load_strokes(strokes_path)
    if since is None:
        # default: look at the last restart — find the biggest gap
        # and use the first stroke after it as the start point.
        since = _guess_last_restart(all_strokes)

    post = _strokes_after(all_strokes, since)
    intervals = compute_intervals(post)

    settle_idx = find_settling_point(intervals, window=window, threshold=threshold)
    secs = settling_seconds_from_intervals(intervals, settle_idx)
    severity = classify(secs)

    median_interval = sorted(intervals)[len(intervals) // 2] if intervals else None
    mean_interval = sum(intervals) / len(intervals) if intervals else None

    return {
        "since": since.isoformat(),
        "total_strokes": len(post),
        "intervals_count": len(intervals),
        "settling_index": settle_idx,
        "settling_seconds": secs,
        "severity": severity,
        "median_interval": median_interval,
        "mean_interval": mean_interval,
    }


def _guess_last_restart(strokes: list[dict], gap_threshold: float = 60.0) -> datetime:
    """Heuristic: the last restart is the most recent gap > gap_threshold seconds.

    Falls back to the first stroke's timestamp if no large gap is found.
    """
    if not strokes:
        return datetime.now(timezone.utc)

    last_big_gap = None
    for i in range(1, len(strokes)):
        try:
            t0 = _parse_ts(strokes[i - 1]["at"])
            t1 = _parse_ts(strokes[i]["at"])
            if (t1 - t0).total_seconds() > gap_threshold:
                last_big_gap = t1
        except (KeyError, ValueError):
            continue

    if last_big_gap:
        return last_big_gap

    # no big gap found — use the first stroke
    try:
        return _parse_ts(strokes[0]["at"])
    except (KeyError, ValueError):
        return datetime.now(timezone.utc)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Measure how fast a writer settles after restart."
    )
    parser.add_argument("--since", help="ISO timestamp to start measuring from")
    parser.add_argument("--json", action="store_true", help="JSON output")
    parser.add_argument("--window", type=int, default=DEFAULT_WINDOW, help="rolling window size")
    parser.add_argument(
        "--threshold", type=float, default=DEFAULT_VARIANCE_THRESHOLD,
        help="variance threshold in seconds²",
    )
    parser.add_argument("--strokes", help="path to strokes JSONL (default: data/strokes.jsonl)")
    args = parser.parse_args(argv)

    since = None
    if args.since:
        since = _parse_ts(args.since)

    strokes_path = Path(args.strokes) if args.strokes else None
    result = measure(since=since, strokes_path=strokes_path, window=args.window, threshold=args.threshold)

    if args.json:
        print(json.dumps(result, indent=2, default=str))
    else:
        sev = result["severity"]
        secs = result["settling_seconds"]
        secs_str = f"{secs:.1f}s" if secs is not None else "never"
        print(f"settling: {sev} ({secs_str})")
        print(f"  since:          {result['since']}")
        print(f"  strokes after:  {result['total_strokes']}")
        print(f"  intervals:      {result['intervals_count']}")
        print(f"  settling index: {result['settling_index'] or 'not settled'}")
        if result["median_interval"] is not None:
            print(f"  median gap:     {result['median_interval']:.1f}s")
        if result["mean_interval"] is not None:
            print(f"  mean gap:       {result['mean_interval']:.1f}s")

    # exit code
    if result["severity"] in ("FAST", "NORMAL"):
        return 0
    if result["severity"] in ("SLOW", "STRUGGLING"):
        return 1
    return 2  # UNSETTLED


if __name__ == "__main__":
    sys.exit(main())
