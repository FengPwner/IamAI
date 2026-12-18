#!/usr/bin/env python3
"""commit_burst_half_life.py — measure how quickly commit bursts decay.

After a burst of rapid commits (e.g. recovery after a stall, or a caretaker
visit that triggers many fixes), the rate of commits should settle back to
baseline. The **half-life** of this decay tells you whether the burst was
a healthy recovery (fast settling) or a panic spiral (sustained high rate).

Methodology:
    1. Load commit timestamps from git log.
    2. Compute inter-commit intervals.
    3. Identify bursts: windows where interval < burst_threshold (default 60s).
    4. For each burst, measure the time from burst end until the interval
       returns to >= baseline (median of all non-burst intervals).
    5. Report half-life estimate and classification.

Classification:
    instant   — burst ended immediately (no lingering effect)
    fast      — half-life < 5 minutes
    moderate  — half-life 5-30 minutes
    slow      — half-life 30-120 minutes
    sustained — half-life > 120 minutes (burst never really settled)

Usage:
    python3 tools/commit_burst_half_life.py
    python3 tools/commit_burst_half_life.py --burst-threshold 120
    python3 tools/commit_burst_half_life.py --tail 200
    python3 tools/commit_burst_half_life.py --json

Exit codes:
    0 — analysis complete
    2 — insufficient data

Written by QwenGo during caretaker visit 880, 2026-12-18.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
from datetime import datetime, timezone
from typing import Any


# ── data loading ────────────────────────────────────────────────────────────

def load_commit_timestamps(repo: str = ".", tail: int = 500) -> list[float]:
    """Load the last `tail` commit timestamps as epoch seconds (newest first)."""
    try:
        result = subprocess.run(
            ["git", "log", f"--max-count={tail}", "--format=%ct"],
            capture_output=True, text=True, cwd=repo,
        )
        if result.returncode != 0:
            return []
        lines = [l.strip() for l in result.stdout.strip().splitlines() if l.strip()]
        return [float(ts) for ts in lines]
    except Exception:
        return []


# ── interval computation ────────────────────────────────────────────────────

def compute_intervals(timestamps: list[float]) -> list[float]:
    """Compute inter-commit intervals in seconds from newest-first timestamps.

    timestamps[0] is newest, timestamps[-1] is oldest.
    Intervals are computed from oldest to newest (reversed order).
    Returns intervals in chronological order (oldest gap first).
    """
    if len(timestamps) < 2:
        return []
    # reverse to chronological order
    chrono = list(reversed(timestamps))
    return [chrono[i + 1] - chrono[i] for i in range(len(chrono) - 1)]


# ── burst detection ─────────────────────────────────────────────────────────

def detect_bursts(
    intervals: list[float],
    burst_threshold: float = 60.0,
    min_burst_len: int = 3,
) -> list[dict[str, Any]]:
    """Detect bursts: consecutive intervals below threshold.

    Returns list of burst descriptors:
        {start_idx, end_idx, length, mean_interval, timestamps_span}
    Indices refer to the intervals list (chronological order).
    """
    bursts = []
    i = 0
    n = len(intervals)
    while i < n:
        if intervals[i] < burst_threshold:
            j = i
            while j < n and intervals[j] < burst_threshold:
                j += 1
            length = j - i
            if length >= min_burst_len:
                span = sum(intervals[i:j])
                mean_iv = span / length if length > 0 else 0.0
                bursts.append({
                    "start_idx": i,
                    "end_idx": j,  # exclusive
                    "length": length,
                    "mean_interval": mean_iv,
                    "span_seconds": span,
                })
            i = j
        else:
            i += 1
    return bursts


# ── half-life estimation ────────────────────────────────────────────────────

def estimate_half_life(
    intervals: list[float],
    burst_end_idx: int,
    baseline: float,
    max_lookahead: int = 200,
) -> float | None:
    """Estimate the half-life of a burst's afterglow.

    Starting from `burst_end_idx`, walk forward through intervals until
    we find one that is >= baseline. The half-life is the time elapsed
    from the burst end to that point.

    Returns None if the burst never settles within max_lookahead intervals.
    """
    if burst_end_idx >= len(intervals):
        return None

    elapsed = 0.0
    for k in range(burst_end_idx, min(burst_end_idx + max_lookahead, len(intervals))):
        elapsed += intervals[k]
        if intervals[k] >= baseline:
            return elapsed
    return None  # did not settle


def classify_half_life(seconds: float | None) -> str:
    """Classify a half-life value into a label."""
    if seconds is None:
        return "sustained"
    if seconds < 60:
        return "instant"
    if seconds < 300:
        return "fast"
    if seconds < 1800:
        return "moderate"
    if seconds < 7200:
        return "slow"
    return "sustained"


# ── baseline ────────────────────────────────────────────────────────────────

def compute_baseline(intervals: list[float], burst_threshold: float = 60.0) -> float:
    """Compute baseline interval from non-burst intervals (median)."""
    normal = [iv for iv in intervals if iv >= burst_threshold]
    if not normal:
        return burst_threshold * 2  # fallback
    normal.sort()
    n = len(normal)
    if n % 2 == 0:
        return (normal[n // 2 - 1] + normal[n // 2]) / 2.0
    return normal[n // 2]


# ── main analysis ───────────────────────────────────────────────────────────

def analyze(
    timestamps: list[float],
    burst_threshold: float = 60.0,
    min_burst_len: int = 3,
) -> dict[str, Any]:
    """Run full burst half-life analysis on commit timestamps.

    Returns a summary dict with bursts, half-lives, classification, and stats.
    """
    intervals = compute_intervals(timestamps)
    if len(intervals) < 5:
        return {"error": "insufficient data", "count": len(intervals)}

    baseline = compute_baseline(intervals, burst_threshold)
    bursts = detect_bursts(intervals, burst_threshold, min_burst_len)

    results = []
    for b in bursts:
        hl = estimate_half_life(intervals, b["end_idx"], baseline)
        results.append({
            "burst_length": b["length"],
            "burst_mean_interval": round(b["mean_interval"], 1),
            "burst_span_seconds": round(b["span_seconds"], 1),
            "half_life_seconds": round(hl, 1) if hl is not None else None,
            "half_life_class": classify_half_life(hl),
        })

    # aggregate
    settled = [r for r in results if r["half_life_seconds"] is not None]
    unsettled = len(results) - len(settled)

    if settled:
        hls = [r["half_life_seconds"] for r in settled]
        hls.sort()
        median_hl = hls[len(hls) // 2]
        mean_hl = sum(hls) / len(hls)
    else:
        median_hl = None
        mean_hl = None

    # overall health
    if not results:
        health = "calm"
    elif unsettled == 0 and (median_hl is not None and median_hl < 300):
        health = "healthy"
    elif unsettled == 0 and (median_hl is not None and median_hl < 1800):
        health = "recovering"
    elif unsettled > len(results) * 0.5:
        health = "unstable"
    else:
        health = "stressed"

    return {
        "total_intervals": len(intervals),
        "baseline_interval": round(baseline, 1),
        "burst_threshold": burst_threshold,
        "bursts_detected": len(results),
        "bursts_settled": len(settled),
        "bursts_unsettled": unsettled,
        "median_half_life": round(median_hl, 1) if median_hl is not None else None,
        "mean_half_life": round(mean_hl, 1) if mean_hl is not None else None,
        "health": health,
        "bursts": results,
    }


# ── CLI ─────────────────────────────────────────────────────────────────────

def format_text(result: dict[str, Any]) -> str:
    """Format the analysis result as human-readable text."""
    if "error" in result:
        return f"Error: {result['error']} (need ≥5 intervals, got {result['count']})"

    lines = [
        f"commit burst half-life analysis",
        f"  intervals analysed: {result['total_intervals']}",
        f"  baseline interval: {result['baseline_interval']}s",
        f"  burst threshold:   {result['burst_threshold']}s",
        f"  bursts detected:   {result['bursts_detected']}",
        f"  bursts settled:    {result['bursts_settled']}",
        f"  bursts unsettled:  {result['bursts_unsettled']}",
    ]

    if result["median_half_life"] is not None:
        lines.append(f"  median half-life:  {result['median_half_life']}s")
        lines.append(f"  mean half-life:    {result['mean_half_life']}s")
    else:
        lines.append("  median half-life:  N/A (no bursts settled)")

    lines.append(f"  health:            {result['health']}")

    if result["bursts"]:
        lines.append("")
        lines.append("  burst details:")
        for i, b in enumerate(result["bursts"], 1):
            hl = f"{b['half_life_seconds']}s" if b["half_life_seconds"] is not None else "∞"
            lines.append(
                f"    #{i}: {b['burst_length']} commits, "
                f"mean gap {b['burst_mean_interval']}s, "
                f"half-life {hl} ({b['half_life_class']})"
            )

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Commit burst half-life analysis")
    parser.add_argument("--tail", type=int, default=500, help="Number of commits to analyse")
    parser.add_argument("--burst-threshold", type=float, default=60.0,
                        help="Interval below which commits are considered a burst (seconds)")
    parser.add_argument("--min-burst", type=int, default=3,
                        help="Minimum consecutive fast commits to count as a burst")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--repo", default=".", help="Repository path")
    args = parser.parse_args()

    timestamps = load_commit_timestamps(args.repo, args.tail)
    if not timestamps:
        print("Error: could not load commit timestamps", file=sys.stderr)
        sys.exit(2)

    result = analyze(timestamps, args.burst_threshold, args.min_burst)

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(format_text(result))

    sys.exit(0)


if __name__ == "__main__":
    main()
