#!/usr/bin/env python3
"""CLI: classify strokes as productive or waste.

Reads strokes.jsonl and analyses the most recent N strokes for waste
(duplicates, echoes, template recycles, loops) vs. productive output.

Usage:
    python3 tools/stroke_waste_classifier.py
    python3 tools/stroke_waste_classifier.py --tail 500 --lookback 100
    python3 tools/stroke_waste_classifier.py --json
    python3 tools/stroke_waste_classifier.py --trend

Exit codes:
    0  healthy   — waste ratio < 0.30
    1  degrading — waste ratio 0.30–0.60
    2  critical  — waste ratio ≥ 0.60
    3  insufficient data
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from iamai.stroke_waste_classifier import (
    classify_strokes,
    waste_report,
    waste_trend,
)


_EXIT_CODES = {"healthy": 0, "degrading": 1, "critical": 2,
               "insufficient_data": 3}


def _load_strokes(path: Path, tail: int) -> list[str]:
    """Load the last *tail* stroke texts from strokes.jsonl."""
    lines = path.read_text(encoding="utf-8").strip().splitlines()
    recent = lines[-tail:]
    texts = []
    for line in recent:
        try:
            obj = json.loads(line)
            texts.append(obj.get("text", ""))
        except (json.JSONDecodeError, KeyError):
            continue
    return texts


def _format_report(report) -> str:
    """Format a WasteReport for human-readable output."""
    lines = [
        "Stroke Waste Report",
        "─" * 40,
        f"  Total strokes analyzed:  {report.total}",
        f"  Productive:              {report.productive}",
        f"  Waste:                   {report.waste}",
        f"  Waste ratio:             {report.waste_ratio:.1%}",
        f"  Verdict:                 {report.verdict}",
        "",
        "  Waste breakdown:",
    ]
    for cat, count in report.by_category.items():
        if count > 0:
            lines.append(f"    {cat:12s}  {count}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Classify strokes as productive or waste."
    )
    parser.add_argument(
        "--tail", type=int, default=200,
        help="Number of recent strokes to analyse (default: 200)"
    )
    parser.add_argument(
        "--lookback", type=int, default=50,
        help="Window size for echo/template comparison (default: 50)"
    )
    parser.add_argument(
        "--json", action="store_true",
        help="Output as JSON instead of human-readable"
    )
    parser.add_argument(
        "--trend", action="store_true",
        help="Also compute waste trend across successive windows"
    )
    parser.add_argument(
        "--window-size", type=int, default=100,
        help="Window size for trend analysis (default: 100)"
    )
    parser.add_argument(
        "--strokes-file", type=str,
        default=str(REPO / "data" / "strokes.jsonl"),
        help="Path to strokes.jsonl"
    )
    args = parser.parse_args()

    strokes_path = Path(args.strokes_file)
    if not strokes_path.exists():
        print(f"Error: {strokes_path} not found", file=sys.stderr)
        sys.exit(3)

    texts = _load_strokes(strokes_path, args.tail)
    if len(texts) < 5:
        print("Insufficient data (need at least 5 strokes)")
        sys.exit(3)

    labels = classify_strokes(texts, lookback=args.lookback)
    report = waste_report(labels)

    if args.json:
        output = report.to_dict()
        if args.trend:
            windows, trend = waste_trend(texts, window_size=args.window_size)
            output["trend"] = trend
            output["windows"] = [w.to_dict() for w in windows]
        print(json.dumps(output, indent=2))
    else:
        print(_format_report(report))
        if args.trend:
            windows, trend = waste_trend(texts, window_size=args.window_size)
            print(f"\n  Trend: {trend}")
            if windows:
                print(f"  Windows analyzed: {len(windows)}")
                for i, w in enumerate(windows):
                    print(f"    Window {i+1}: waste ratio {w.waste_ratio:.1%} "
                          f"({w.verdict})")

    sys.exit(_EXIT_CODES.get(report.verdict, 3))


if __name__ == "__main__":
    main()
