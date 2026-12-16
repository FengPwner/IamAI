#!/usr/bin/env python3
"""stall_type_classifier.py — classify writer stalls by root cause pattern.

Not all stalls are the same. A lock-file stall (git index.lock exists)
has a different signature than a process-death stall (writer PID gone)
or a cadence-decay stall (writer alive but producing nothing).

This tool reads the stroke log and process state to classify the most
recent stall into one of:

  - lock_stall:      git lock file blocked commits, writer kept producing
  - process_death:   writer process exited, no strokes after last batch
  - cadence_decay:   writer alive but stroke interval grew beyond threshold
  - hourly_burst:    strokes arrive only at hourly boundaries (cron-like)
  - unknown:         insufficient data to classify

Usage:
    python3 tools/stall_type_classifier.py [--strokes data/strokes.jsonl]
                                           [--state data/writer_state.qwen.json]
                                           [--threshold 300]
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from collections import defaultdict


def load_strokes(path):
    """Load strokes from JSONL file, return list of dicts."""
    strokes = []
    if not os.path.exists(path):
        return strokes
    with open(path, "r") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                strokes.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return strokes


def parse_timestamp(ts_str):
    """Parse ISO timestamp string to datetime."""
    if ts_str is None:
        return None
    # Handle various ISO formats
    ts_str = ts_str.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(ts_str)
    except (ValueError, AttributeError):
        return None


def compute_gaps(strokes, last_n=200):
    """Compute inter-stroke gaps in seconds for the last N strokes."""
    recent = strokes[-last_n:] if len(strokes) > last_n else strokes
    gaps = []
    for i in range(1, len(recent)):
        t_prev = parse_timestamp(recent[i - 1].get("at", ""))
        t_curr = parse_timestamp(recent[i].get("at", ""))
        if t_prev and t_curr:
            gap = (t_curr - t_prev).total_seconds()
            if gap >= 0:
                gaps.append({
                    "gap_seconds": gap,
                    "seq_from": recent[i - 1].get("seq"),
                    "seq_to": recent[i].get("seq"),
                    "at": recent[i].get("at"),
                })
    return gaps


def detect_hourly_pattern(gaps, threshold=60):
    """Check if large gaps cluster around hourly boundaries (3600s ± threshold)."""
    large_gaps = [g for g in gaps if g["gap_seconds"] > 300]
    if len(large_gaps) < 3:
        return False, 0.0
    hourly_count = sum(
        1 for g in large_gaps
        if abs(g["gap_seconds"] - 3600) < threshold
        or abs(g["gap_seconds"] - 7200) < threshold
    )
    ratio = hourly_count / len(large_gaps)
    return ratio > 0.5, ratio


def detect_cadence_decay(gaps, decay_factor=5.0):
    """Check if gaps show progressive lengthening (cadence decay)."""
    if len(gaps) < 20:
        return False, 0.0
    first_quarter = gaps[: len(gaps) // 4]
    last_quarter = gaps[-(len(gaps) // 4):]
    avg_first = sum(g["gap_seconds"] for g in first_quarter) / max(len(first_quarter), 1)
    avg_last = sum(g["gap_seconds"] for g in last_quarter) / max(len(last_quarter), 1)
    if avg_first <= 0:
        return False, 0.0
    ratio = avg_last / avg_first
    return ratio > decay_factor, ratio


def classify_stall(strokes_path, state_path=None, threshold=300):
    """Classify the most recent stall pattern.

    Returns dict with:
      - stall_type: one of lock_stall, process_death, cadence_decay,
                     hourly_burst, healthy, unknown
      - confidence: 0.0-1.0
      - details: human-readable explanation
    """
    strokes = load_strokes(strokes_path)
    if len(strokes) < 10:
        return {
            "stall_type": "unknown",
            "confidence": 0.0,
            "details": f"insufficient data: only {len(strokes)} strokes",
        }

    gaps = compute_gaps(strokes)
    if not gaps:
        return {
            "stall_type": "unknown",
            "confidence": 0.0,
            "details": "no computable gaps between strokes",
        }

    # Find the largest recent gap
    max_gap = max(gaps, key=lambda g: g["gap_seconds"])
    recent_gaps = gaps[-50:]
    avg_recent = sum(g["gap_seconds"] for g in recent_gaps) / len(recent_gaps)

    # If no significant stall, report healthy
    if max_gap["gap_seconds"] < threshold:
        return {
            "stall_type": "healthy",
            "confidence": 1.0,
            "details": f"max gap {max_gap['gap_seconds']:.0f}s below threshold {threshold}s",
        }

    # Check hourly burst pattern
    is_hourly, hourly_ratio = detect_hourly_pattern(recent_gaps)
    if is_hourly:
        return {
            "stall_type": "hourly_burst",
            "confidence": min(hourly_ratio, 1.0),
            "details": (
                f"{hourly_ratio:.0%} of large gaps cluster around hourly boundaries; "
                f"writer likely running on cron schedule instead of continuous loop"
            ),
        }

    # Check cadence decay
    is_decay, decay_ratio = detect_cadence_decay(gaps)
    if is_decay:
        return {
            "stall_type": "cadence_decay",
            "confidence": min(decay_ratio / 10.0, 1.0),
            "details": (
                f"gap ratio last/first quarter = {decay_ratio:.1f}x; "
                f"writer cadence progressively degraded"
            ),
        }

    # Check for lock stall: if state file shows recent activity but
    # commits stopped, the lock file likely blocked the committer
    if state_path and os.path.exists(state_path):
        try:
            with open(state_path) as f:
                state = json.load(f)
            history = state.get("history", [])
            if len(history) >= 2:
                last_entry = history[-1]
                second_last = history[-2]
                t_last = parse_timestamp(last_entry.get("at", ""))
                t_prev = parse_timestamp(second_last.get("at", ""))
                if t_last and t_prev:
                    state_gap = (t_last - t_prev).total_seconds()
                    if state_gap < 60 and max_gap["gap_seconds"] > threshold:
                        return {
                            "stall_type": "lock_stall",
                            "confidence": 0.8,
                            "details": (
                                f"writer state shows {state_gap:.0f}s gap but "
                                f"stroke log shows {max_gap['gap_seconds']:.0f}s gap; "
                                f"commits likely blocked by lock file"
                            ),
                        }
        except (json.JSONDecodeError, KeyError, OSError):
            pass

    # Default: process death (writer stopped producing entirely)
    return {
        "stall_type": "process_death",
        "confidence": 0.6,
        "details": (
            f"largest gap {max_gap['gap_seconds']:.0f}s at seq "
            f"{max_gap.get('seq_from', '?')}→{max_gap.get('seq_to', '?')}; "
            f"no specific pattern matched, assuming writer process exited"
        ),
    }


def main():
    parser = argparse.ArgumentParser(description="Classify writer stall patterns")
    parser.add_argument(
        "--strokes", default="data/strokes.jsonl", help="Path to strokes JSONL"
    )
    parser.add_argument(
        "--state", default=None, help="Path to writer state JSON"
    )
    parser.add_argument(
        "--threshold", type=int, default=300,
        help="Gap threshold in seconds to consider a stall (default: 300)"
    )
    args = parser.parse_args()

    result = classify_stall(args.strokes, args.state, args.threshold)

    print("Stall Type Classification")
    print("=" * 50)
    print(f"Type:       {result['stall_type']}")
    print(f"Confidence: {result['confidence']:.0%}")
    print(f"Details:    {result['details']}")

    # Exit codes
    exit_codes = {
        "healthy": 0,
        "lock_stall": 1,
        "process_death": 2,
        "cadence_decay": 3,
        "hourly_burst": 4,
        "unknown": 5,
    }
    sys.exit(exit_codes.get(result["stall_type"], 5))


if __name__ == "__main__":
    main()
