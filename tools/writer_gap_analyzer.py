#!/usr/bin/env python3
"""writer_gap_analyzer.py — classify gaps between writer strokes.

The writer produces strokes at a fixed cadence (default 15s). Gaps between
strokes reveal system health:

    healthy  — gap within 2× expected cadence
    stretch  — gap 2-10× cadence (brief pause, e.g. GC or I/O wait)
    stall    — gap 10-100× cadence (process issue, container pressure)
    outage   — gap >100× cadence (process dead or container recycled)

The analyzer loads stroke timestamps from data/strokes.jsonl, computes
gaps, classifies each, and reports:
    - distribution across categories
    - longest gap and when it occurred
    - time-of-day correlation (which hours see more stalls)
    - recovery count (stalls that self-healed within one interval)
    - predicted next-gap risk based on recent trend

Usage:
    python3 tools/writer_gap_analyzer.py
    python3 tools/writer_gap_analyzer.py --tail 200
    python3 tools/writer_gap_analyzer.py --cadence 15 --json
    python3 tools/writer_gap_analyzer.py --strokes-file data/strokes.jsonl

Exit codes:
    0 — analysis complete
    2 — insufficient data (< 2 strokes)

Written by QwenGo during caretaker visit 881, 2026-12-18.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from typing import Any


# ── data loading ────────────────────────────────────────────────────────────

def load_stroke_timestamps(path: str = "data/strokes.jsonl",
                           tail: int = 500) -> list[float]:
    """Load the last `tail` stroke timestamps from strokes.jsonl.

    Returns timestamps as epoch seconds, oldest first (chronological order).
    """
    if not os.path.isfile(path):
        return []
    timestamps: list[float] = []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    at = obj.get("at", "")
                    if not at:
                        continue
                    # Parse ISO 8601 timestamp
                    dt = datetime.fromisoformat(at)
                    timestamps.append(dt.timestamp())
                except (json.JSONDecodeError, ValueError, KeyError):
                    continue
    except OSError:
        return []
    # Keep only the most recent `tail` entries
    if tail and len(timestamps) > tail:
        timestamps = timestamps[-tail:]
    return timestamps


# ── gap computation ─────────────────────────────────────────────────────────

def compute_gaps(timestamps: list[float]) -> list[dict[str, Any]]:
    """Compute gaps between consecutive timestamps.

    Returns list of dicts: {index, start, end, gap_seconds}.
    """
    gaps = []
    for i in range(1, len(timestamps)):
        gap = timestamps[i] - timestamps[i - 1]
        gaps.append({
            "index": i,
            "start": timestamps[i - 1],
            "end": timestamps[i],
            "gap_seconds": gap,
        })
    return gaps


# ── classification ──────────────────────────────────────────────────────────

def classify_gap(gap_seconds: float, cadence: float = 15.0) -> str:
    """Classify a single gap relative to expected cadence.

    Categories:
        healthy  — gap <= 2× cadence
        stretch  — gap 2-10× cadence
        stall    — gap 10-100× cadence
        outage   — gap > 100× cadence
    """
    if cadence <= 0:
        return "unknown"
    ratio = gap_seconds / cadence
    if ratio <= 2:
        return "healthy"
    elif ratio <= 10:
        return "stretch"
    elif ratio <= 100:
        return "stall"
    else:
        return "outage"


def classify_gaps(gaps: list[dict[str, Any]],
                  cadence: float = 15.0) -> list[dict[str, Any]]:
    """Add 'category' field to each gap dict."""
    for g in gaps:
        g["category"] = classify_gap(g["gap_seconds"], cadence)
    return gaps


# ── analysis ────────────────────────────────────────────────────────────────

def gap_distribution(gaps: list[dict[str, Any]]) -> dict[str, int]:
    """Count gaps per category."""
    counter = Counter(g["category"] for g in gaps)
    return {
        "healthy": counter.get("healthy", 0),
        "stretch": counter.get("stretch", 0),
        "stall": counter.get("stall", 0),
        "outage": counter.get("outage", 0),
    }


def longest_gap(gaps: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Find the single longest gap."""
    if not gaps:
        return None
    return max(gaps, key=lambda g: g["gap_seconds"])


def hourly_stall_rate(gaps: list[dict[str, Any]]) -> dict[int, dict[str, int]]:
    """Compute stall+outage counts per hour-of-day (UTC).

    Returns {hour: {total: N, stalled: M}}.
    """
    hourly: dict[int, dict[str, int]] = {}
    for g in gaps:
        hour = datetime.fromtimestamp(g["end"], tz=timezone.utc).hour
        if hour not in hourly:
            hourly[hour] = {"total": 0, "stalled": 0}
        hourly[hour]["total"] += 1
        if g["category"] in ("stall", "outage"):
            hourly[hour]["stalled"] += 1
    return hourly


def recovery_count(gaps: list[dict[str, Any]],
                   cadence: float = 15.0) -> int:
    """Count stalls that self-healed (next gap returned to healthy)."""
    recoveries = 0
    for i in range(len(gaps) - 1):
        if gaps[i]["category"] in ("stall", "outage"):
            if gaps[i + 1]["category"] == "healthy":
                recoveries += 1
    return recoveries


def gap_trend(gaps: list[dict[str, Any]], window: int = 10) -> str:
    """Assess whether recent gaps are growing, shrinking, or stable.

    Compares average of last `window` gaps to overall median.
    """
    if not gaps:
        return "unknown"
    all_vals = sorted(g["gap_seconds"] for g in gaps)
    median = all_vals[len(all_vals) // 2]
    recent = gaps[-window:] if len(gaps) >= window else gaps
    recent_avg = sum(g["gap_seconds"] for g in recent) / len(recent)
    if median <= 0:
        return "unknown"
    ratio = recent_avg / median
    if ratio < 0.8:
        return "shrinking"
    elif ratio > 1.5:
        return "growing"
    else:
        return "stable"


def next_gap_risk(gaps: list[dict[str, Any]],
                  cadence: float = 15.0,
                  window: int = 5) -> dict[str, Any]:
    """Estimate risk of the next gap being a stall or worse.

    Based on recent gap trend and historical stall rate.
    """
    if not gaps:
        return {"risk": "unknown", "reason": "no data"}
    dist = gap_distribution(gaps)
    total = sum(dist.values())
    if total == 0:
        return {"risk": "unknown", "reason": "no gaps"}
    stall_rate = (dist["stall"] + dist["outage"]) / total
    trend = gap_trend(gaps, window)
    # Recent gaps
    recent = gaps[-window:] if len(gaps) >= window else gaps
    recent_categories = [g["category"] for g in recent]
    recent_stalls = recent_categories.count("stall") + recent_categories.count("outage")

    if recent_stalls >= 3:
        risk = "high"
        reason = f"{recent_stalls} stalls in last {len(recent)} gaps"
    elif trend == "growing" and stall_rate > 0.05:
        risk = "elevated"
        reason = f"growing trend with {stall_rate:.1%} historical stall rate"
    elif trend == "growing":
        risk = "moderate"
        reason = "gaps growing but stall rate low"
    elif stall_rate > 0.1:
        risk = "moderate"
        reason = f"high historical stall rate ({stall_rate:.1%})"
    else:
        risk = "low"
        reason = f"stable trend, {stall_rate:.1%} stall rate"

    return {
        "risk": risk,
        "reason": reason,
        "stall_rate": round(stall_rate, 4),
        "trend": trend,
        "recent_stalls": recent_stalls,
    }


# ── reporting ───────────────────────────────────────────────────────────────

def analyze(strokes_file: str = "data/strokes.jsonl",
            tail: int = 500,
            cadence: float = 15.0) -> dict[str, Any]:
    """Run full analysis and return results dict."""
    timestamps = load_stroke_timestamps(strokes_file, tail)
    if len(timestamps) < 2:
        return {"error": "insufficient data", "stroke_count": len(timestamps)}

    gaps = compute_gaps(timestamps)
    gaps = classify_gaps(gaps, cadence)
    dist = gap_distribution(gaps)
    lg = longest_gap(gaps)
    hourly = hourly_stall_rate(gaps)
    recoveries = recovery_count(gaps, cadence)
    trend = gap_trend(gaps)
    risk = next_gap_risk(gaps, cadence)

    result = {
        "stroke_count": len(timestamps),
        "gap_count": len(gaps),
        "cadence": cadence,
        "distribution": dist,
        "longest_gap": {
            "seconds": lg["gap_seconds"],
            "category": lg["category"],
            "at": datetime.fromtimestamp(lg["end"], tz=timezone.utc).isoformat(),
        } if lg else None,
        "recovery_count": recoveries,
        "trend": trend,
        "next_gap_risk": risk,
        "hourly_stall_rate": {
            str(h): v for h, v in sorted(hourly.items())
        },
    }
    return result


def format_text(report: dict[str, Any]) -> str:
    """Format analysis report as human-readable text."""
    if "error" in report:
        return f"⚠ {report['error']} ({report.get('stroke_count', 0)} strokes)"

    lines = [
        f"Writer Gap Analysis — {report['stroke_count']} strokes, "
        f"{report['gap_count']} gaps, cadence {report['cadence']}s",
        "",
        "Distribution:",
    ]
    dist = report["distribution"]
    total = sum(dist.values()) or 1
    for cat in ("healthy", "stretch", "stall", "outage"):
        n = dist.get(cat, 0)
        pct = n / total * 100
        bar = "█" * int(pct / 2) + "░" * (50 - int(pct / 2))
        lines.append(f"  {cat:>8}  {n:>5}  ({pct:5.1f}%)  {bar}")

    lg = report.get("longest_gap")
    if lg:
        lines.append(f"")
        lines.append(f"Longest gap: {lg['seconds']:.0f}s ({lg['category']}) at {lg['at']}")

    lines.append(f"Recoveries: {report['recovery_count']}")
    lines.append(f"Trend: {report['trend']}")

    risk = report.get("next_gap_risk", {})
    lines.append(f"Next-gap risk: {risk.get('risk', '?')} — {risk.get('reason', '?')}")

    return "\n".join(lines)


# ── main ────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Classify gaps between writer strokes"
    )
    parser.add_argument("--strokes-file", default="data/strokes.jsonl",
                        help="path to strokes JSONL file")
    parser.add_argument("--tail", type=int, default=500,
                        help="number of recent strokes to analyze")
    parser.add_argument("--cadence", type=float, default=15.0,
                        help="expected stroke interval in seconds")
    parser.add_argument("--json", action="store_true",
                        help="output as JSON instead of text")
    args = parser.parse_args()

    report = analyze(
        strokes_file=args.strokes_file,
        tail=args.tail,
        cadence=args.cadence,
    )

    if "error" in report:
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            print(format_text(report))
        sys.exit(2)

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_text(report))
    sys.exit(0)


if __name__ == "__main__":
    main()
