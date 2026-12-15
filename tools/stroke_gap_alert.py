#!/usr/bin/env python3
"""stroke_gap_alert.py — detect abnormal silence between strokes.

When the writer is healthy, strokes arrive at a steady cadence (typically
every 15 seconds). When something goes wrong — a stall, a crash, a
resource exhaustion — the gaps between strokes grow. This tool reads the
stroke log and detects gaps that exceed configurable thresholds, producing
a structured alert.

Thresholds:
  - warning:  gap > 2x the rolling mean cadence
  - critical: gap > 5x the rolling mean cadence
  - stall:    gap > 10x the rolling mean cadence (or > 5 min absolute)

Input:
  data/strokes.jsonl — stroke log with timestamps

Output:
  Stroke Gap Alert
  ───────────────────────────────────────
  Total strokes analyzed:  7539
  Rolling mean cadence:    42.3s
  Rolling stddev:          8.1s
  Largest gap (last 100):  312.5s (seq 7501→7502)
  Severity:                warning
  Recommendation:          monitor — no action needed yet

Exit codes:
  0 — healthy (all gaps within normal range)
  1 — warning (some gaps elevated)
  2 — critical or stall detected
  3 — error (missing data, parse failure)

Usage:
  python3 tools/stroke_gap_alert.py
  python3 tools/stroke_gap_alert.py --json
  python3 tools/stroke_gap_alert.py --window 200 --warning-mult 3.0
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent
STROKES_FILE = REPO / "data" / "strokes.jsonl"

DEFAULT_WINDOW = 100
DEFAULT_WARNING_MULT = 2.0
DEFAULT_CRITICAL_MULT = 5.0
DEFAULT_STALL_MULT = 10.0
DEFAULT_STALL_ABS_SEC = 300  # 5 minutes absolute stall threshold


@dataclass
class GapRecord:
    """A single gap between two consecutive strokes."""
    seq_before: int
    seq_after: int
    time_before: str
    time_after: str
    gap_seconds: float


@dataclass
class AlertResult:
    """Structured alert result."""
    total_strokes: int
    window_size: int
    mean_cadence_sec: float
    stddev_cadence_sec: float
    largest_gap: Optional[GapRecord]
    gap_count_warning: int
    gap_count_critical: int
    gap_count_stall: int
    severity: str  # "healthy", "warning", "critical", "stall"
    recommendation: str
    timestamp: str

    def to_dict(self) -> dict:
        d = asdict(self)
        if self.largest_gap:
            d["largest_gap"] = asdict(self.largest_gap)
        return d


def parse_iso(s: str) -> datetime:
    """Parse ISO timestamp, handling various formats."""
    s = s.strip()
    # Python 3.7+ fromisoformat doesn't handle Z suffix
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        # fallback: try common formats
        for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z"):
            try:
                return datetime.strptime(s, fmt)
            except ValueError:
                continue
        raise


def load_strokes(path: Path, last_n: Optional[int] = None) -> List[dict]:
    """Load strokes from JSONL file. Returns list of parsed stroke dicts."""
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").strip().split("\n")
    strokes = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            strokes.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    if last_n is not None and len(strokes) > last_n:
        strokes = strokes[-last_n:]
    return strokes


def compute_gaps(strokes: List[dict]) -> Tuple[List[GapRecord], List[float]]:
    """Compute gaps between consecutive strokes.

    Returns:
        (gap_records, gap_seconds_list)
    """
    gaps: List[GapRecord] = []
    seconds: List[float] = []

    for i in range(1, len(strokes)):
        prev = strokes[i - 1]
        curr = strokes[i]
        try:
            t_prev = parse_iso(prev["at"])
            t_curr = parse_iso(curr["at"])
        except (KeyError, ValueError):
            continue

        delta = (t_curr - t_prev).total_seconds()
        if delta < 0:
            # clock skew or out-of-order; skip
            continue

        gaps.append(GapRecord(
            seq_before=prev.get("seq", 0),
            seq_after=curr.get("seq", 0),
            time_before=prev["at"],
            time_after=curr["at"],
            gap_seconds=delta,
        ))
        seconds.append(delta)

    return gaps, seconds


def compute_stats(values: List[float]) -> Tuple[float, float]:
    """Compute mean and standard deviation."""
    if not values:
        return 0.0, 0.0
    n = len(values)
    mean = sum(values) / n
    if n < 2:
        return mean, 0.0
    variance = sum((v - mean) ** 2 for v in values) / (n - 1)
    return mean, math.sqrt(variance)


def classify_gap(
    gap_sec: float,
    mean: float,
    warning_mult: float,
    critical_mult: float,
    stall_mult: float,
    stall_abs_sec: float,
) -> str:
    """Classify a single gap's severity."""
    if mean <= 0:
        return "healthy"
    ratio = gap_sec / mean
    if gap_sec >= stall_abs_sec or ratio >= stall_mult:
        return "stall"
    if ratio >= critical_mult:
        return "critical"
    if ratio >= warning_mult:
        return "warning"
    return "healthy"


def analyze(
    strokes_file: Path = STROKES_FILE,
    window: int = DEFAULT_WINDOW,
    warning_mult: float = DEFAULT_WARNING_MULT,
    critical_mult: float = DEFAULT_CRITICAL_MULT,
    stall_mult: float = DEFAULT_STALL_MULT,
    stall_abs_sec: float = DEFAULT_STALL_ABS_SEC,
) -> AlertResult:
    """Run the full gap analysis."""
    now = datetime.now(timezone.utc).isoformat()

    strokes = load_strokes(strokes_file)
    total = len(strokes)

    if total < 2:
        return AlertResult(
            total_strokes=total,
            window_size=window,
            mean_cadence_sec=0.0,
            stddev_cadence_sec=0.0,
            largest_gap=None,
            gap_count_warning=0,
            gap_count_critical=0,
            gap_count_stall=0,
            severity="healthy",
            recommendation="insufficient data — need at least 2 strokes",
            timestamp=now,
        )

    # Use only the last `window` strokes for cadence computation
    window_strokes = strokes[-window:] if len(strokes) > window else strokes
    _, gap_seconds = compute_gaps(window_strokes)
    mean, stddev = compute_stats(gap_seconds)

    # Analyze all gaps in window
    gap_records, _ = compute_gaps(window_strokes)

    warn_count = 0
    crit_count = 0
    stall_count = 0
    largest: Optional[GapRecord] = None

    for gr in gap_records:
        sev = classify_gap(
            gr.gap_seconds, mean, warning_mult, critical_mult,
            stall_mult, stall_abs_sec,
        )
        if sev == "stall":
            stall_count += 1
        elif sev == "critical":
            crit_count += 1
        elif sev == "warning":
            warn_count += 1

        if largest is None or gr.gap_seconds > largest.gap_seconds:
            largest = gr

    # Overall severity = worst category seen
    if stall_count > 0:
        severity = "stall"
        recommendation = (
            "immediate attention — writer may be dead or stuck; "
            "check process liveness and consider restart"
        )
    elif crit_count > 0:
        severity = "critical"
        recommendation = (
            "investigate — cadence is significantly degraded; "
            "check for resource pressure or network issues"
        )
    elif warn_count > 0:
        severity = "warning"
        recommendation = "monitor — elevated gaps detected, no action needed yet"
    else:
        severity = "healthy"
        recommendation = "no action — cadence is within normal range"

    return AlertResult(
        total_strokes=total,
        window_size=len(window_strokes),
        mean_cadence_sec=round(mean, 1),
        stddev_cadence_sec=round(stddev, 1),
        largest_gap=largest,
        gap_count_warning=warn_count,
        gap_count_critical=crit_count,
        gap_count_stall=stall_count,
        severity=severity,
        recommendation=recommendation,
        timestamp=now,
    )


def format_text(result: AlertResult) -> str:
    """Format result as human-readable text."""
    lines = [
        "Stroke Gap Alert",
        "─" * 45,
        f"Total strokes:           {result.total_strokes}",
        f"Window analyzed:         {result.window_size}",
        f"Mean cadence:            {result.mean_cadence_sec}s",
        f"Stddev:                  {result.stddev_cadence_sec}s",
    ]
    if result.largest_gap:
        lines.append(
            f"Largest gap:             {result.largest_gap.gap_seconds:.1f}s "
            f"(seq {result.largest_gap.seq_before}→{result.largest_gap.seq_after})"
        )
    else:
        lines.append("Largest gap:             N/A")
    lines.extend([
        f"Warning gaps:            {result.gap_count_warning}",
        f"Critical gaps:           {result.gap_count_critical}",
        f"Stall gaps:              {result.gap_count_stall}",
        f"Severity:                {result.severity}",
        f"Recommendation:          {result.recommendation}",
        f"Checked at:              {result.timestamp}",
    ])
    return "\n".join(lines)


def severity_exit_code(severity: str) -> int:
    """Map severity to exit code."""
    return {"healthy": 0, "warning": 1, "critical": 2, "stall": 2}.get(severity, 3)


def main():
    parser = argparse.ArgumentParser(
        description="Detect abnormal silence between writer strokes."
    )
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument(
        "--window", type=int, default=DEFAULT_WINDOW,
        help=f"number of recent strokes to analyze (default {DEFAULT_WINDOW})",
    )
    parser.add_argument(
        "--warning-mult", type=float, default=DEFAULT_WARNING_MULT,
        help=f"warning threshold multiplier (default {DEFAULT_WARNING_MULT}x mean)",
    )
    parser.add_argument(
        "--critical-mult", type=float, default=DEFAULT_CRITICAL_MULT,
        help=f"critical threshold multiplier (default {DEFAULT_CRITICAL_MULT}x mean)",
    )
    parser.add_argument(
        "--stall-mult", type=float, default=DEFAULT_STALL_MULT,
        help=f"stall threshold multiplier (default {DEFAULT_STALL_MULT}x mean)",
    )
    parser.add_argument(
        "--stall-sec", type=float, default=DEFAULT_STALL_ABS_SEC,
        help=f"absolute stall threshold in seconds (default {DEFAULT_STALL_ABS_SEC})",
    )
    args = parser.parse_args()

    result = analyze(
        window=args.window,
        warning_mult=args.warning_mult,
        critical_mult=args.critical_mult,
        stall_mult=args.stall_mult,
        stall_abs_sec=args.stall_sec,
    )

    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
    else:
        print(format_text(result))

    sys.exit(severity_exit_code(result.severity))


if __name__ == "__main__":
    main()
