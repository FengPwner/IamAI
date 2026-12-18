#!/usr/bin/env python3
"""stall_forecaster.py — predict writer stall risk from multiple leading signals.

Combines cadence jitter, gap trends, silence ratio, and throughput decay
into a single composite risk score (0–100). Fills the gap between
"cadence_jitter says it's getting rough" and "heartbeat says it stopped"
by quantifying *how close* the writer is to a full stall.

Usage:
    python3 tools/stall_forecaster.py                  # default: last 200 strokes
    python3 tools/stall_forecaster.py --tail 100       # last 100 strokes
    python3 tools/stall_forecaster.py --cadence 15     # expected 15s between strokes
    python3 tools/stall_forecaster.py --json           # machine-readable output
    python3 tools/stall_forecaster.py --strokes path   # custom strokes file

Exit codes:
    0 — risk is green or yellow
    1 — risk is orange or red (imminent or active stall)
    2 — insufficient data (< 5 strokes)

Risk levels:
    green   (0–30)   — writer is healthy, cadence is stable
    yellow  (31–60)  — early warning, monitor closely
    orange  (61–80)  — stall likely within minutes, prepare restart
    red     (81–100) — writer is stalled or about to stall right now

Signal weights (sum to 1.0):
    jitter_signal    0.30 — interval variance (from cadence_jitter)
    gap_trend_signal 0.25 — are recent gaps growing?
    silence_signal   0.25 — longest gap vs expected cadence
    throughput_signal 0.20 — recent stroke rate vs historical rate
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# ── defaults ────────────────────────────────────────────────────────────────

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STROKES = REPO_ROOT / "data" / "strokes.jsonl"
DEFAULT_TAIL = 200
DEFAULT_CADENCE = 15  # seconds between strokes
MIN_STROKES = 5

WEIGHT_JITTER = 0.30
WEIGHT_GAP_TREND = 0.25
WEIGHT_SILENCE = 0.25
WEIGHT_THROUGHPUT = 0.20

RISK_LEVELS = [
    (30, "green", "writer is healthy, cadence is stable"),
    (60, "yellow", "early warning, monitor closely"),
    (80, "orange", "stall likely within minutes, prepare restart"),
    (100, "red", "writer is stalled or about to stall right now"),
]


# ── core functions ──────────────────────────────────────────────────────────


def parse_iso(ts: str) -> datetime:
    """Parse an ISO-8601 timestamp string to a timezone-aware datetime."""
    ts = ts.strip()
    # handle Z suffix
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    # Python 3.6 compat: fromisoformat doesn't handle timezone offsets
    # with colon before 3.11 in all cases; use a fallback
    try:
        return datetime.fromisoformat(ts)
    except (ValueError, AttributeError):
        # manual parse for formats like "2026-12-18T03:15:47+00:00"
        for fmt in (
            "%Y-%m-%dT%H:%M:%S%z",
            "%Y-%m-%dT%H:%M:%S.%f%z",
            "%Y-%m-%dT%H:%M:%S",
        ):
            try:
                dt = datetime.strptime(ts, fmt)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt
            except ValueError:
                continue
        raise ValueError(f"Cannot parse timestamp: {ts!r}")


def load_strokes(path: str | Path, tail: int = DEFAULT_TAIL) -> list[dict]:
    """Load the last `tail` strokes from a JSONL file."""
    path = Path(path)
    if not path.exists():
        return []
    strokes = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    strokes.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return strokes[-tail:] if len(strokes) > tail else strokes


def extract_intervals(strokes: list[dict]) -> list[float]:
    """Compute intervals (seconds) between consecutive strokes."""
    if len(strokes) < 2:
        return []
    intervals = []
    for i in range(1, len(strokes)):
        t_prev = parse_iso(strokes[i - 1]["at"])
        t_curr = parse_iso(strokes[i]["at"])
        delta = (t_curr - t_prev).total_seconds()
        if delta >= 0:
            intervals.append(delta)
    return intervals


def compute_jitter_signal(intervals: list[float], cadence: float) -> float:
    """Jitter signal: normalized stddev of intervals.

    Returns 0.0 (perfect) to 1.0 (extremely erratic).
    jitter_ratio = stddev / mean, then clipped to [0, 1].
    """
    if len(intervals) < 3:
        return 0.0
    mean = sum(intervals) / len(intervals)
    if mean <= 0:
        return 1.0
    variance = sum((x - mean) ** 2 for x in intervals) / len(intervals)
    stddev = math.sqrt(variance)
    jitter_ratio = stddev / mean
    # normalize: ratio of 1.0+ maps to 1.0
    return min(jitter_ratio, 1.0)


def compute_gap_trend_signal(intervals: list[float], cadence: float) -> float:
    """Gap trend: are recent intervals growing compared to earlier ones?

    Splits intervals into two halves and compares their means.
    Returns 0.0 (stable or shrinking) to 1.0 (rapidly growing).
    """
    if len(intervals) < 4:
        return 0.0
    mid = len(intervals) // 2
    early = intervals[:mid]
    recent = intervals[mid:]
    early_mean = sum(early) / len(early)
    recent_mean = sum(recent) / len(recent)
    if early_mean <= 0:
        return 1.0 if recent_mean > cadence else 0.0
    growth = (recent_mean - early_mean) / early_mean
    # normalize: 0% growth → 0.0, 100%+ growth → 1.0
    return max(0.0, min(growth, 1.0))


def compute_silence_signal(intervals: list[float], cadence: float) -> float:
    """Silence signal: how extreme is the longest gap?

    max_gap / cadence, clipped to [1, 10], then normalized to [0, 1].
    A max_gap equal to cadence → 0.0; max_gap ≥ 10× cadence → 1.0.
    """
    if not intervals:
        return 0.0
    max_gap = max(intervals)
    if cadence <= 0:
        return 1.0
    ratio = max_gap / cadence
    # normalize: ratio 1 → 0, ratio 10+ → 1.0
    normalized = (min(ratio, 10.0) - 1.0) / 9.0
    return max(0.0, normalized)


def compute_throughput_signal(
    intervals: list[float], cadence: float
) -> float:
    """Throughput decay: recent stroke rate vs expected rate.

    Compares the rate of the last quarter of intervals to the expected
    rate (1/cadence). Returns 0.0 (at or above expected) to 1.0 (silent).
    """
    if len(intervals) < 4:
        return 0.0
    quarter = max(1, len(intervals) // 4)
    recent = intervals[-quarter:]
    recent_mean = sum(recent) / len(recent)
    if cadence <= 0:
        return 1.0
    # slowdown factor: 1.0 = on time, 2.0 = twice as slow, etc.
    slowdown = recent_mean / cadence
    # normalize: slowdown 1 → 0, slowdown 5+ → 1.0
    normalized = (min(slowdown, 5.0) - 1.0) / 4.0
    return max(0.0, normalized)


def forecast(
    strokes: list[dict], cadence: float = DEFAULT_CADENCE
) -> dict[str, Any]:
    """Run the full stall forecast and return structured results."""
    n = len(strokes)
    if n < MIN_STROKES:
        return {
            "error": "insufficient_data",
            "stroke_count": n,
            "min_required": MIN_STROKES,
        }

    intervals = extract_intervals(strokes)
    if not intervals:
        return {
            "error": "no_intervals",
            "stroke_count": n,
        }

    # compute individual signals
    jitter = compute_jitter_signal(intervals, cadence)
    gap_trend = compute_gap_trend_signal(intervals, cadence)
    silence = compute_silence_signal(intervals, cadence)
    throughput = compute_throughput_signal(intervals, cadence)

    # weighted composite
    risk = (
        WEIGHT_JITTER * jitter
        + WEIGHT_GAP_TREND * gap_trend
        + WEIGHT_SILENCE * silence
        + WEIGHT_THROUGHPUT * throughput
    )
    # scale to 0–100
    risk_score = round(risk * 100, 1)

    # classify
    level = "green"
    description = ""
    for threshold, name, desc in RISK_LEVELS:
        if risk_score <= threshold:
            level = name
            description = desc
            break

    # summary stats
    mean_interval = sum(intervals) / len(intervals)
    max_gap = max(intervals)
    min_gap = min(intervals)
    last_stroke_at = strokes[-1].get("at", "unknown")

    return {
        "stroke_count": n,
        "interval_count": len(intervals),
        "risk_score": risk_score,
        "risk_level": level,
        "risk_description": description,
        "signals": {
            "jitter": round(jitter, 4),
            "gap_trend": round(gap_trend, 4),
            "silence": round(silence, 4),
            "throughput": round(throughput, 4),
        },
        "weights": {
            "jitter": WEIGHT_JITTER,
            "gap_trend": WEIGHT_GAP_TREND,
            "silence": WEIGHT_SILENCE,
            "throughput": WEIGHT_THROUGHPUT,
        },
        "stats": {
            "mean_interval_s": round(mean_interval, 2),
            "max_gap_s": round(max_gap, 2),
            "min_gap_s": round(min_gap, 2),
            "expected_cadence_s": cadence,
            "last_stroke_at": last_stroke_at,
        },
    }


def format_report(result: dict) -> str:
    """Format forecast result as a human-readable report."""
    if "error" in result:
        return f"⚠ {result['error']}: got {result.get('stroke_count', 0)} strokes, need {result.get('min_required', '?')}"

    lines = [
        f"═══ Stall Forecast ═══",
        f"",
        f"  Risk: {result['risk_score']}/100 ({result['risk_level'].upper()})",
        f"  {result['risk_description']}",
        f"",
        f"  Signals:",
        f"    jitter      {result['signals']['jitter']:.4f}  (weight {result['weights']['jitter']:.0%})",
        f"    gap_trend   {result['signals']['gap_trend']:.4f}  (weight {result['weights']['gap_trend']:.0%})",
        f"    silence     {result['signals']['silence']:.4f}  (weight {result['weights']['silence']:.0%})",
        f"    throughput  {result['signals']['throughput']:.4f}  (weight {result['weights']['throughput']:.0%})",
        f"",
        f"  Stats:",
        f"    strokes analyzed: {result['stroke_count']}",
        f"    mean interval:    {result['stats']['mean_interval_s']}s",
        f"    max gap:          {result['stats']['max_gap_s']}s",
        f"    min gap:          {result['stats']['min_gap_s']}s",
        f"    expected cadence: {result['stats']['expected_cadence_s']}s",
        f"    last stroke:      {result['stats']['last_stroke_at']}",
    ]
    return "\n".join(lines)


# ── CLI ─────────────────────────────────────────────────────────────────────


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Predict writer stall risk from multiple leading signals."
    )
    parser.add_argument(
        "--strokes",
        default=str(DEFAULT_STROKES),
        help=f"Path to strokes JSONL (default: {DEFAULT_STROKES})",
    )
    parser.add_argument(
        "--tail", type=int, default=DEFAULT_TAIL, help="Number of recent strokes to analyze"
    )
    parser.add_argument(
        "--cadence", type=float, default=DEFAULT_CADENCE, help="Expected seconds between strokes"
    )
    parser.add_argument("--json", action="store_true", help="Output as JSON")
    args = parser.parse_args()

    strokes = load_strokes(args.strokes, args.tail)
    result = forecast(strokes, args.cadence)

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(format_report(result))

    if "error" in result:
        return 2
    if result["risk_level"] in ("orange", "red"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
