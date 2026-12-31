#!/usr/bin/env python3
"""stroke_recovery_gap.py — find and classify silent gaps in the stroke log.

When the writer stops producing strokes (process crash, OOM, container
reclaim, or pause gate), the gap between the last stroke before silence
and the first stroke after recovery tells a story.  This tool extracts
every gap above a configurable threshold, classifies each one, and
reports the cumulative time lost to stalls.

Gap classification:
  blip        < 60 s      — normal cadence jitter, ignore
  short       1–10 min    — brief pause, likely scheduling delay
  medium      10–60 min   — writer was down, caretaker restarted it
  long        1–6 hours   — extended outage, possibly overnight or OOM
  extended    > 6 hours   — major incident or container reclamation

Usage:
    python3 tools/stroke_recovery_gap.py
    python3 tools/stroke_recovery_gap.py --min-gap 300   # 5 min threshold
    python3 tools/stroke_recovery_gap.py --tail 2000
    python3 tools/stroke_recovery_gap.py --json

Exit codes:
    0  all gaps within normal range
    1  at least one medium gap found
    2  at least one long or extended gap found
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_STROKES = REPO / "data" / "strokes.jsonl"

# Thresholds (seconds)
BLIP_CEILING = 60
SHORT_CEILING = 600
MEDIUM_CEILING = 3600
LONG_CEILING = 21600  # 6 hours


def classify(seconds: float) -> str:
    """Return a human label for a gap duration."""
    if seconds < BLIP_CEILING:
        return "blip"
    if seconds < SHORT_CEILING:
        return "short"
    if seconds < MEDIUM_CEILING:
        return "medium"
    if seconds < LONG_CEILING:
        return "long"
    return "extended"


def fmt_duration(seconds: float) -> str:
    """Format seconds into a human-readable duration string."""
    if seconds < 60:
        return f"{seconds:.0f}s"
    if seconds < 3600:
        m, s = divmod(int(seconds), 60)
        return f"{m}m{s:02d}s"
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    return f"{h}h{m:02d}m"


def parse_ts(ts: str) -> datetime:
    """Parse an ISO 8601 timestamp to a timezone-aware datetime."""
    # Python 3.10 doesn't handle the Z suffix; replace it.
    ts = ts.replace("Z", "+00:00")
    return datetime.fromisoformat(ts)


def load_strokes(path: Path, tail: int | None = None) -> list[dict]:
    """Load strokes from the JSONL file, optionally only the last N."""
    if not path.exists():
        return []
    lines = path.read_text().strip().splitlines()
    if tail is not None:
        lines = lines[-tail:]
    result = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            result.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return result


def find_gaps(
    strokes: list[dict], min_gap: float = BLIP_CEILING
) -> list[dict]:
    """Find all gaps >= min_gap between consecutive strokes.

    Returns a list of dicts with keys:
        before_seq, after_seq, before_at, after_at, seconds, label
    """
    gaps = []
    for i in range(1, len(strokes)):
        prev = strokes[i - 1]
        curr = strokes[i]
        try:
            t_prev = parse_ts(prev["at"])
            t_curr = parse_ts(curr["at"])
        except (KeyError, ValueError):
            continue
        delta = (t_curr - t_prev).total_seconds()
        if delta < 0:
            # Clock jump or out-of-order strokes — record absolute value
            delta = abs(delta)
        if delta >= min_gap:
            gaps.append(
                {
                    "before_seq": prev.get("seq"),
                    "after_seq": curr.get("seq"),
                    "before_at": prev["at"],
                    "after_at": curr["at"],
                    "seconds": delta,
                    "label": classify(delta),
                }
            )
    return gaps


def summarize(gaps: list[dict]) -> dict:
    """Produce a summary dict from a list of gaps."""
    by_label: dict[str, int] = {}
    total_lost = 0.0
    worst = 0.0
    for g in gaps:
        lbl = g["label"]
        by_label[lbl] = by_label.get(lbl, 0) + 1
        total_lost += g["seconds"]
        worst = max(worst, g["seconds"])
    return {
        "count": len(gaps),
        "total_lost_seconds": round(total_lost, 1),
        "total_lost_human": fmt_duration(total_lost),
        "worst_gap_seconds": round(worst, 1),
        "worst_gap_human": fmt_duration(worst) if worst else "none",
        "by_label": by_label,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--strokes",
        default=str(DEFAULT_STROKES),
        help="path to strokes.jsonl",
    )
    ap.add_argument(
        "--min-gap",
        type=float,
        default=BLIP_CEILING,
        help="minimum gap in seconds to report (default 60)",
    )
    ap.add_argument(
        "--tail",
        type=int,
        default=None,
        help="only examine the last N strokes",
    )
    ap.add_argument("--json", action="store_true", help="output as JSON")
    args = ap.parse_args()

    strokes = load_strokes(Path(args.strokes), tail=args.tail)
    if not strokes:
        print("no strokes found")
        return 0

    gaps = find_gaps(strokes, min_gap=args.min_gap)
    summary = summarize(gaps)

    if args.json:
        json.dump(
            {"gaps": gaps, "summary": summary},
            sys.stdout,
            indent=2,
        )
        print()
    else:
        print(
            f"stroke_recovery_gap: {summary['count']} gap(s) "
            f">= {args.min_gap:.0f}s  "
            f"total lost: {summary['total_lost_human']}  "
            f"worst: {summary['worst_gap_human']}"
        )
        if gaps:
            print()
            print(f"  {'label':<10} {'duration':>10}  {'from':>8} → {'to':>8}  timestamps")
            print(f"  {'-'*10} {'-'*10}  {'-'*8}   {'-'*8}  {'-'*40}")
            for g in gaps:
                print(
                    f"  {g['label']:<10} "
                    f"{fmt_duration(g['seconds']):>10}  "
                    f"{g['before_seq'] or '?':>8} → "
                    f"{g['after_seq'] or '?':>8}  "
                    f"{g['before_at']}  →  {g['after_at']}"
                )
            print()
            print("distribution:")
            for lbl in ("blip", "short", "medium", "long", "extended"):
                n = summary["by_label"].get(lbl, 0)
                if n:
                    print(f"  {lbl:<10} {n}")

    # Exit code reflects severity
    if summary["by_label"].get("extended") or summary["by_label"].get("long"):
        return 2
    if summary["by_label"].get("medium"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
