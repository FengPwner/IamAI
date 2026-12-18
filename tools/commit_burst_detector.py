#!/usr/bin/env python3
"""CLI wrapper for iamai.commit_burst_detector — are commits arriving in bursts?

Reads the git log, computes inter-commit gaps, and delegates the analysis to
the library's ``burst_report`` (relative-to-median burst detection). The CLI
keeps the original four-word verdict vocabulary and JSON contract:

    quiet    zero bursts in the observation window
    steady   1-2 bursts, healthy rhythm
    surging  3+ bursts, or a burst longer than --long-burst
    panic    a burst whose mean gap is below --panic-gap (retry-loop smell)

Usage:
    python3 tools/commit_burst_detector.py                  # human-readable
    python3 tools/commit_burst_detector.py --json           # machine-readable
    python3 tools/commit_burst_detector.py --window 50      # last 50 commits
    python3 tools/commit_burst_detector.py --threshold 60   # 60s burst threshold

Exit codes:
    0  quiet or steady — healthy commit rhythm
    1  surging or panic — caretaker should investigate
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from iamai.commit_burst_detector import (  # noqa: E402
    burst_report,
    compute_median_interval,
)

DEFAULT_BURST_THRESHOLD = 60.0   # absolute seconds (CLI contract)
DEFAULT_LONG_BURST = 10          # burst length that triggers "surging"
DEFAULT_PANIC_MEAN_GAP = 2.0     # mean gap below which a burst is "panic"


def _commit_timestamps(n: int) -> list[datetime]:
    """Return the last `n` commit timestamps (oldest first)."""
    result = subprocess.run(
        ["git", "log", "--format=%aI", f"-{n}"],
        capture_output=True,
        text=True,
        cwd=REPO,
        timeout=15,
    )
    if result.returncode != 0:
        return []
    timestamps = []
    for line in result.stdout.strip().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            timestamps.append(datetime.fromisoformat(line))
        except ValueError:
            continue
    return timestamps[::-1]  # git log is newest-first; report wants oldest-first


def _gaps_from_timestamps(timestamps: list[datetime]) -> list[float]:
    """Compute inter-commit gaps in seconds from an oldest-first list."""
    if len(timestamps) < 2:
        return []
    return [
        abs((timestamps[i] - timestamps[i - 1]).total_seconds())
        for i in range(1, len(timestamps))
    ]


def _burst_to_dict(burst: dict) -> dict:
    """Map the new library burst dict to the CLI's documented JSON keys."""
    length = burst.get("length", 0)
    mean_iv = burst.get("mean_interval", 0.0)
    return {
        "start_index": burst.get("start", 0),
        "length": length,
        "duration_seconds": round(length * mean_iv, 1),
        "mean_gap_seconds": round(mean_iv, 2),
    }


def _verdict(report: dict, long_burst: int, panic_gap: float) -> str:
    """Map the library health grade back to the four-word CLI vocabulary."""
    bursts = report.get("bursts", [])
    if not bursts:
        return "quiet"
    # Panic only means something when the operator set a positive gap.
    if panic_gap > 0 and any(
        b.get("mean_interval", 0.0) < panic_gap for b in bursts
    ):
        return "panic"
    if report.get("burst_count", 0) >= 3 or any(
        b.get("length", 0) >= long_burst for b in bursts
    ):
        return "surging"
    return "steady"


def _human_line(data: dict) -> str:
    v = data["verdict"]
    count = data["count"]
    line = f"{v}: {count} burst(s) in last {data['window']} commits"
    if count:
        line += (
            f", longest={data['longest']} commits, "
            f"{data['total_burst_commits']} total burst commits"
        )
    return line


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--window", type=int, default=100,
        help="number of recent commits to analyse (default 100)",
    )
    ap.add_argument(
        "--threshold", type=float, default=DEFAULT_BURST_THRESHOLD,
        help="seconds between commits to count as burst "
             f"(default {DEFAULT_BURST_THRESHOLD})",
    )
    ap.add_argument(
        "--long-burst", type=int, default=DEFAULT_LONG_BURST,
        help="burst length that triggers 'surging' "
             f"(default {DEFAULT_LONG_BURST})",
    )
    ap.add_argument(
        "--panic-gap", type=float, default=DEFAULT_PANIC_MEAN_GAP,
        help="mean gap below which a burst is 'panic' "
             f"(default {DEFAULT_PANIC_MEAN_GAP})",
    )
    ap.add_argument("--json", action="store_true", dest="json_output",
                    help="emit JSON instead of a human-readable line")
    args = ap.parse_args()

    timestamps = _commit_timestamps(args.window)
    gaps = _gaps_from_timestamps(timestamps)
    median = compute_median_interval(gaps)
    # The library expects a fraction of the median; the CLI contract uses
    # absolute seconds. Convert, guarding the empty / zero-median case.
    ratio = args.threshold / median if median > 0 else 0.5
    report = burst_report(gaps, threshold=ratio)
    verdict = _verdict(report, args.long_burst, args.panic_gap)
    bursts = [_burst_to_dict(b) for b in report.get("bursts", [])]

    data = {
        "verdict": verdict,
        "count": report.get("burst_count", 0),
        "longest": max((b["length"] for b in bursts), default=0),
        "total_burst_commits": sum(b["length"] for b in bursts),
        "bursts": bursts,
        "window": args.window,
        "threshold_seconds": args.threshold,
        "commits_analysed": len(timestamps),
    }

    if args.json_output:
        print(json.dumps(data, indent=2, ensure_ascii=False))
    else:
        print(_human_line(data))

    return 0 if verdict in ("quiet", "steady") else 1


if __name__ == "__main__":
    sys.exit(main())
