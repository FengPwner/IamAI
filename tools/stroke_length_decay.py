#!/usr/bin/env python3
"""stroke_length_decay.py — measure whether stroke text shrinks over time.

A writer that produces progressively shorter strokes within a single
session is exhibiting *length decay*. This can signal:
  - context window pressure (older tokens displaced, less material to riff on)
  - API temperature/drift artifacts
  - model fatigue in long-running generations

This tool computes:
  - mean_len_early: average char length of the first third of strokes
  - mean_len_late:  average char length of the last third of strokes
  - decay_ratio:    mean_len_late / mean_len_early  (1.0 = stable, <1 = decay)
  - decay_class:    "growing" (>1.1), "stable" (0.9–1.1), "decaying" (<0.9),
                    "collapsing" (<0.5)

Why this matters alongside cadence_drift:
  cadence_drift detects when strokes slow down.
  stroke_length_decay detects when strokes *shrink*.
  A writer can maintain perfect 15s cadence while each stroke gets shorter
  and shorter until it's emitting three-word fragments. That looks healthy
  to the cadence monitor but is qualitatively degrading.

Usage:
    python3 tools/stroke_length_decay.py [--writer qwen] [--window 200]
    python3 tools/stroke_length_decay.py --json
"""

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def load_strokes(state_path: Path) -> list[dict]:
    """Load stroke history from writer state file."""
    if not state_path.exists():
        return []
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    return data.get("strokes", [])


def compute_lengths(strokes: list[dict]) -> list[int]:
    """Extract text lengths from stroke entries."""
    lengths = []
    for s in strokes:
        text = s.get("text", "")
        if text:
            lengths.append(len(text))
    return lengths


def analyze_decay(lengths: list[int]) -> dict:
    """Compute decay metrics from a list of stroke text lengths.

    Returns a dict with:
      - mean_len_early, mean_len_mid, mean_len_late
      - decay_ratio (late / early)
      - decay_class
      - sample_size
    """
    n = len(lengths)
    if n < 6:
        return {
            "mean_len_early": None,
            "mean_len_mid": None,
            "mean_len_late": None,
            "decay_ratio": None,
            "decay_class": "insufficient_data",
            "sample_size": n,
        }

    third = n // 3
    early = lengths[:third]
    mid = lengths[third : 2 * third]
    late = lengths[2 * third :]

    mean_early = sum(early) / len(early) if early else 1
    mean_mid = sum(mid) / len(mid) if mid else 1
    mean_late = sum(late) / len(late) if late else 1

    ratio = mean_late / mean_early if mean_early > 0 else None

    if ratio is None:
        klass = "unknown"
    elif ratio > 1.1:
        klass = "growing"
    elif ratio >= 0.9:
        klass = "stable"
    elif ratio >= 0.5:
        klass = "decaying"
    else:
        klass = "collapsing"

    return {
        "mean_len_early": round(mean_early, 1),
        "mean_len_mid": round(mean_mid, 1),
        "mean_len_late": round(mean_late, 1),
        "decay_ratio": round(ratio, 3) if ratio is not None else None,
        "decay_class": klass,
        "sample_size": n,
    }


def main():
    parser = argparse.ArgumentParser(description="Measure stroke length decay")
    parser.add_argument("--writer", default="qwen", help="Writer name")
    parser.add_argument("--window", type=int, default=200, help="Number of recent strokes")
    parser.add_argument("--json", action="store_true", help="Output as JSON")
    args = parser.parse_args()

    state_path = REPO / "data" / f"writer_state.{args.writer}.json"
    strokes = load_strokes(state_path)
    recent = strokes[-args.window:] if len(strokes) > args.window else strokes
    lengths = compute_lengths(recent)
    result = analyze_decay(lengths)
    result["writer"] = args.writer
    result["window"] = args.window

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"Stroke Length Decay — writer={args.writer} window={args.window}")
        print(f"  samples:  {result['sample_size']}")
        if result["decay_class"] == "insufficient_data":
            print("  status:   insufficient data (< 6 strokes)")
        else:
            print(f"  early:    {result['mean_len_early']} chars avg")
            print(f"  mid:      {result['mean_len_mid']} chars avg")
            print(f"  late:     {result['mean_len_late']} chars avg")
            print(f"  ratio:    {result['decay_ratio']}")
            print(f"  class:    {result['decay_class']}")


if __name__ == "__main__":
    main()
