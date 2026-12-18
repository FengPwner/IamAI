#!/usr/bin/env python3
"""stroke_output_acceleration.py — measure the second derivative of writing output.

problem:
  existing tools measure the *rate* of stroke production (strokes per unit time)
  and the *consistency* of cadence. but neither answers the question:

    "is the system accelerating, decelerating, or cruising?"

  a system producing 5 strokes/min and climbing is healthier than one producing
  5 strokes/min and declining. acceleration is the trend of the rate — the
  second derivative of cumulative output.

what this tool measures:
  strokes are bucketed into equal time windows. the rate (strokes/minute) is
  computed for each window. a linear regression over the rate series yields a
  slope — the acceleration. positive slope means the writer is ramping up;
  negative slope means it's winding down; near-zero means steady state.

formula:
  rate_i = count(strokes in window_i) / window_duration_minutes
  acceleration = slope of linear regression over (rate_1, rate_2, ..., rate_n)

  classification thresholds (strokes/min²):
    ramping_up      : acc > 0.05
    cruising        : |acc| <= 0.05
    slowing_down    : -0.15 < acc <= -0.05
    decelerating    : acc <= -0.15

  r² is reported alongside to indicate trend strength. a low r² means the
  acceleration is noisy — the system isn't trending clearly in either direction.

written by QwenGo during caretaker visit, 2026-12-18
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
STROKES = REPO / "data" / "strokes.jsonl"

# ---------------------------------------------------------------------------
# Thresholds & remedies
# ---------------------------------------------------------------------------

THRESHOLDS = {
    "ramping_up": 0.05,
    "cruising": (-0.05, 0.05),
    "slowing_down": (-0.15, -0.05),
    # decelerating: acc <= -0.15
}

REMEDIES = {
    "ramping_up": (
        "output rate is climbing — the writer is warming up or hitting stride. "
        "let it run; monitor for overshoot or quality degradation."
    ),
    "cruising": (
        "steady-state production. no intervention needed unless quality metrics "
        "suggest the cruise is actually a loop (see stroke_topic_entropy)."
    ),
    "slowing_down": (
        "rate is declining moderately. check for content exhaustion "
        "(stroke_topic_entropy), loop detection (content_loop_detector), or "
        "pause-gate interference. a restart may help if the writer is stuck."
    ),
    "decelerating": (
        "output is collapsing. likely causes: stall, resource exhaustion, or "
        "degeneration (writer_degeneration_monitor). inspect recent strokes for "
        "repetition, consider a restart, and verify the pause gate is clear."
    ),
}

STOPWORDS = {
    "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
    "have", "has", "had", "do", "does", "did", "will", "would", "could",
    "should", "may", "might", "shall", "can", "need", "dare", "ought",
    "used", "to", "of", "in", "for", "on", "with", "at", "by", "from",
    "as", "into", "through", "during", "before", "after", "above", "below",
    "between", "out", "off", "over", "under", "again", "further", "then",
    "once", "here", "there", "when", "where", "why", "how", "all", "both",
    "each", "few", "more", "most", "other", "some", "such", "no", "nor",
    "not", "only", "own", "same", "so", "than", "too", "very", "just",
    "because", "but", "and", "or", "if", "while", "about", "up", "this",
    "that", "these", "those", "it", "its", "what", "which", "who", "whom",
}


# ---------------------------------------------------------------------------
# Core functions
# ---------------------------------------------------------------------------

def parse_iso(ts: str) -> datetime:
    """Parse an ISO-8601 timestamp to a timezone-aware datetime."""
    ts = ts.strip()
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    return datetime.fromisoformat(ts).astimezone(timezone.utc)


def load_strokes(
    path: Path | None = None,
    last_n: int | None = None,
    since: datetime | None = None,
) -> list[dict[str, Any]]:
    """Load strokes from JSONL, optionally filtering by time/count."""
    target = path or STROKES
    strokes: list[dict[str, Any]] = []
    with target.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if since:
                ts = parse_iso(entry.get("at", ""))
                if ts < since:
                    continue
            strokes.append(entry)
    if last_n and last_n > 0:
        strokes = strokes[-last_n:]
    return strokes


def bucket_strokes(
    strokes: list[dict[str, Any]],
    n_windows: int = 10,
) -> list[tuple[datetime, int]]:
    """Divide strokes into n_windows equal time buckets.

    Returns list of (window_start, stroke_count) tuples.
    """
    if not strokes or n_windows < 2:
        return []

    times = sorted(parse_iso(s["at"]) for s in strokes)
    t_min = times[0]
    t_max = times[-1]
    total_seconds = (t_max - t_min).total_seconds()

    if total_seconds < 1:
        return []

    window_seconds = total_seconds / n_windows
    buckets: list[tuple[datetime, int]] = []
    for i in range(n_windows):
        start = t_min.timestamp() + i * window_seconds
        end = start + window_seconds
        start_dt = datetime.fromtimestamp(start, tz=timezone.utc)
        count = sum(1 for t in times if start <= t.timestamp() < end)
        buckets.append((start_dt, count))

    return buckets


def compute_rates(
    buckets: list[tuple[datetime, int]],
) -> list[float]:
    """Compute strokes-per-minute for each bucket."""
    if not buckets:
        return []
    times = [b[0] for b in buckets]
    if len(times) < 2:
        return []
    dt_minutes = (times[1] - times[0]).total_seconds() / 60.0
    if dt_minutes < 0.001:
        return []
    return [count / dt_minutes for _, count in buckets]


def linear_regression(values: list[float]) -> tuple[float, float, float]:
    """Simple OLS linear regression over indices 0..n-1.

    Returns (slope, intercept, r_squared).
    """
    n = len(values)
    if n < 2:
        return 0.0, (values[0] if values else 0.0), 0.0

    x_mean = (n - 1) / 2.0
    y_mean = sum(values) / n

    ss_xx = sum((i - x_mean) ** 2 for i in range(n))
    ss_xy = sum((i - x_mean) * (y - y_mean) for i, y in enumerate(values))
    ss_yy = sum((y - y_mean) ** 2 for y in values)

    if ss_xx == 0:
        return 0.0, y_mean, 0.0

    slope = ss_xy / ss_xx
    intercept = y_mean - slope * x_mean

    if ss_yy == 0:
        r_squared = 1.0 if ss_xy == 0 else 0.0
    else:
        r_squared = (ss_xy ** 2) / (ss_xx * ss_yy)

    return slope, intercept, r_squared


def classify(acceleration: float, r_squared: float) -> str:
    """Classify the acceleration value into a health category."""
    if r_squared < 0.1:
        return "noisy"
    if acceleration > 0.05:
        return "ramping_up"
    if acceleration > -0.05:
        return "cruising"
    if acceleration > -0.15:
        return "slowing_down"
    return "decelerating"


def get_remedy(classification: str) -> str:
    """Return the remedy text for a classification."""
    if classification == "noisy":
        return (
            "the rate series has no clear linear trend. the writer may be "
            "bursty or oscillating. look at stroke_burst_detector and "
            "cadence_jitter for more granular diagnostics."
        )
    return REMEDIES.get(classification, "unknown classification")


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def compute_report(
    strokes: list[dict[str, Any]],
    n_windows: int = 10,
) -> dict[str, Any]:
    """Compute the full acceleration report."""
    buckets = bucket_strokes(strokes, n_windows)
    rates = compute_rates(buckets)
    acceleration, intercept, r_squared = linear_regression(rates)
    classification = classify(acceleration, r_squared)
    remedy = get_remedy(classification)

    return {
        "n_strokes": len(strokes),
        "n_windows": n_windows,
        "buckets": [
            {"start": dt.isoformat(), "count": c} for dt, c in buckets
        ],
        "rates_per_minute": [round(r, 6) for r in rates],
        "acceleration": round(acceleration, 6),
        "intercept": round(intercept, 6),
        "r_squared": round(r_squared, 4),
        "classification": classification,
        "remedy": remedy,
    }


def format_human(report: dict[str, Any]) -> str:
    """Format report for human-readable output."""
    lines = [
        f"stroke output acceleration report",
        f"{'=' * 50}",
        f"strokes analysed : {report['n_strokes']}",
        f"windows          : {report['n_windows']}",
        f"acceleration     : {report['acceleration']:+.6f} strokes/min²",
        f"r²               : {report['r_squared']:.4f}",
        f"classification   : {report['classification']}",
        f"",
        f"rate series (strokes/min):",
    ]
    for i, r in enumerate(report["rates_per_minute"]):
        lines.append(f"  window {i:2d}: {r:.4f}")
    lines.append("")
    lines.append(f"remedy: {report['remedy']}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--windows", type=int, default=10,
        help="number of time windows (default 10)",
    )
    ap.add_argument(
        "--last", type=int, default=200,
        help="analyse the last N strokes (default 200)",
    )
    ap.add_argument(
        "--json", action="store_true",
        help="output JSON instead of human-readable text",
    )
    ap.add_argument(
        "--file", type=str, default=None,
        help="path to strokes.jsonl (default: data/strokes.jsonl)",
    )
    args = ap.parse_args(argv)

    strokes_path = Path(args.file) if args.file else STROKES
    if not strokes_path.exists():
        print(f"error: strokes file not found: {strokes_path}", file=sys.stderr)
        return 2

    strokes = load_strokes(strokes_path, last_n=args.last)
    if len(strokes) < args.windows:
        print(
            f"error: need at least {args.windows} strokes, got {len(strokes)}",
            file=sys.stderr,
        )
        return 2

    report = compute_report(strokes, n_windows=args.windows)

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_human(report))

    # Exit codes: 0 = healthy, 1 = warning, 2 = error
    if report["classification"] in ("cruising", "ramping_up"):
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
