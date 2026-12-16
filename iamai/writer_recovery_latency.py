"""writer_recovery_latency — measure how quickly the writer resumes after a stall.

When the writer process dies or is recycled, the gap between the last
stroke before the outage and the first stroke after restart is the
**recovery latency**.  A low value means the caretaker (or auto-restart)
caught the stall fast; a high value means strokes piled up in the void.

This module:

1. Scans ``data/strokes.jsonl`` for inter-stroke gaps that exceed a
   configurable *stall threshold* (default: 10× cadence).
2. Classifies each gap as either:

   - **fast recovery**  — gap < 2× threshold
   - **slow recovery**  — gap ∈ [2×, 5×) threshold
   - **missed recovery** — gap ≥ 5× threshold (caretaker likely absent)

3. Returns summary statistics: count, mean, median, worst-case, and
   a *recovery health score* (0–100) where 100 means every stall was
   caught quickly.

Usage::

    from iamai.writer_recovery_latency import analyse_gaps, recovery_report

    result = analyse_gaps(strokes_path="data/strokes.jsonl")
    print(recovery_report(result))
    # "recovery: 4 stalls detected, mean 42s, worst 312s, health 78/100"

The health score penalises slow and missed recoveries proportionally:

    health = 100 × (fast_count / total_stalls)
           +  50 × (slow_count / total_stalls)
           +   0 × (missed_count / total_stalls)

A single missed recovery drags the score down hard, which is the
desired signal: one uncaught stall is a real problem.
"""

from __future__ import annotations

import json
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------

DEFAULT_CADENCE = 15          # seconds between strokes (qwen writer)
STALL_MULTIPLIER = 10         # gap > 10× cadence → stall event
DEFAULT_STALL_THRESHOLD = DEFAULT_CADENCE * STALL_MULTIPLIER  # 150s

# Recovery classification boundaries (multiples of stall threshold)
FAST_CEILING = 2              # gap < 2× threshold → fast
SLOW_CEILING = 5              # gap < 5× threshold → slow; else missed


# ---------------------------------------------------------------------------
# Gap classification
# ---------------------------------------------------------------------------

def classify_gap(
    gap_seconds: float,
    threshold: float = DEFAULT_STALL_THRESHOLD,
) -> str:
    """Classify a single inter-stroke gap.

    Returns one of: "fast", "slow", "missed".
    Non-stall gaps (below threshold) return "normal".
    """
    if gap_seconds < threshold:
        return "normal"
    ratio = gap_seconds / threshold
    if ratio < FAST_CEILING:
        return "fast"
    if ratio < SLOW_CEILING:
        return "slow"
    return "missed"


# ---------------------------------------------------------------------------
# Stroke file parsing
# ---------------------------------------------------------------------------

def _extract_timestamps(strokes_path: Path, tail: int = 2000) -> list[float]:
    """Read last ``tail`` stroke timestamps from a JSONL file.

    Each line must have one of: ``at_ts`` (epoch float), ``ts`` (epoch),
    or ``at`` (ISO-8601 string).
    """
    if not strokes_path.exists():
        return []

    lines = strokes_path.read_text(encoding="utf-8").strip().splitlines()
    timestamps: list[float] = []

    for line in lines[-tail:]:
        try:
            rec = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue

        ts = rec.get("at_ts") or rec.get("ts")
        if ts is None and "at" in rec:
            try:
                dt = datetime.fromisoformat(rec["at"])
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                ts = dt.timestamp()
            except (ValueError, TypeError):
                continue

        if ts is not None:
            timestamps.append(float(ts))

    return sorted(timestamps)


def _compute_gaps(timestamps: list[float]) -> list[dict[str, Any]]:
    """Compute inter-stroke gaps with metadata."""
    gaps: list[dict[str, Any]] = []
    for i in range(1, len(timestamps)):
        gap = timestamps[i] - timestamps[i - 1]
        gaps.append({
            "index": i,
            "gap_seconds": round(gap, 2),
            "before_ts": timestamps[i - 1],
            "after_ts": timestamps[i],
        })
    return gaps


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------

def analyse_gaps(
    strokes_path: str | Path = "data/strokes.jsonl",
    threshold: float = DEFAULT_STALL_THRESHOLD,
    tail: int = 2000,
) -> dict[str, Any]:
    """Scan stroke history and classify recovery events.

    Parameters
    ----------
    strokes_path : path to strokes.jsonl
    threshold : seconds; gaps above this are stall events
    tail : how many recent strokes to examine

    Returns
    -------
    dict with keys:
        total_strokes (int)
        total_gaps (int)
        stall_count (int)
        fast_count, slow_count, missed_count (int)
        stall_gaps (list[float]) — raw gap values for stall events
        mean_stall (float) — mean stall gap in seconds
        median_stall (float)
        worst_stall (float) — largest gap
        health_score (float) — 0–100
    """
    strokes_path = Path(strokes_path)
    timestamps = _extract_timestamps(strokes_path, tail=tail)
    all_gaps = _compute_gaps(timestamps)

    stall_gaps: list[float] = []
    fast = slow = missed = 0

    for g in all_gaps:
        cls = classify_gap(g["gap_seconds"], threshold)
        if cls == "normal":
            continue
        stall_gaps.append(g["gap_seconds"])
        if cls == "fast":
            fast += 1
        elif cls == "slow":
            slow += 1
        else:
            missed += 1

    total_stalls = fast + slow + missed

    if total_stalls == 0:
        return {
            "total_strokes": len(timestamps),
            "total_gaps": len(all_gaps),
            "stall_count": 0,
            "fast_count": 0,
            "slow_count": 0,
            "missed_count": 0,
            "stall_gaps": [],
            "mean_stall": 0.0,
            "median_stall": 0.0,
            "worst_stall": 0.0,
            "health_score": 100.0,
        }

    mean_s = statistics.mean(stall_gaps)
    median_s = statistics.median(stall_gaps)
    worst_s = max(stall_gaps)

    # Health: weighted by recovery quality
    health = (
        100.0 * (fast / total_stalls)
        + 50.0 * (slow / total_stalls)
        + 0.0 * (missed / total_stalls)
    )

    return {
        "total_strokes": len(timestamps),
        "total_gaps": len(all_gaps),
        "stall_count": total_stalls,
        "fast_count": fast,
        "slow_count": slow,
        "missed_count": missed,
        "stall_gaps": stall_gaps,
        "mean_stall": round(mean_s, 2),
        "median_stall": round(median_s, 2),
        "worst_stall": round(worst_s, 2),
        "health_score": round(health, 2),
    }


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def recovery_report(result: dict[str, Any]) -> str:
    """One-line human-readable recovery summary."""
    if result["stall_count"] == 0:
        return (
            f"recovery: no stalls in {result['total_strokes']} strokes "
            f"— health 100/100"
        )
    return (
        f"recovery: {result['stall_count']} stalls detected "
        f"(fast {result['fast_count']}, slow {result['slow_count']}, "
        f"missed {result['missed_count']}), "
        f"mean {result['mean_stall']:.0f}s, "
        f"worst {result['worst_stall']:.0f}s, "
        f"health {result['health_score']:.0f}/100"
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    import argparse

    ap = argparse.ArgumentParser(description="Writer recovery latency analyser")
    ap.add_argument(
        "--strokes", default="data/strokes.jsonl",
        help="Path to strokes.jsonl (default: data/strokes.jsonl)",
    )
    ap.add_argument(
        "--threshold", type=float, default=DEFAULT_STALL_THRESHOLD,
        help=f"Stall threshold in seconds (default: {DEFAULT_STALL_THRESHOLD})",
    )
    ap.add_argument(
        "--tail", type=int, default=2000,
        help="How many recent strokes to scan (default: 2000)",
    )
    ap.add_argument("--json", action="store_true", help="JSON output")
    args = ap.parse_args()

    result = analyse_gaps(
        strokes_path=args.strokes,
        threshold=args.threshold,
        tail=args.tail,
    )

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(recovery_report(result))


if __name__ == "__main__":
    main()
