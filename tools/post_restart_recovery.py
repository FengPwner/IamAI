#!/usr/bin/env python3
"""post_restart_recovery.py — assess writer health after a process restart.

When the writer process crashes and is restarted, the raw cadence number
hides an important question: is recovery clean or messy? A clean recovery
returns to target cadence within the first few strokes and stays there.
A messy recovery shows burst-catchup behavior (many rapid strokes to make
up for lost time), oscillating intervals, or a slow ramp back to normal.

This tool reads the last N strokes from data/strokes.jsonl, identifies
the restart boundary (a gap significantly larger than the target cadence),
and scores the recovery quality on a 0–100 scale.

Scoring:
  100 — perfect: all post-restart intervals within 1.5x target
   80 — good: first interval elevated, then stable
   60 — fair: 2-3 elevated intervals before settling
   40 — slow: 4+ elevated intervals, still climbing back
   20 — burst: rapid-fire catchup strokes detected
    0 — no recovery: no new strokes since restart

Input:
  data/strokes.jsonl — stroke log with timestamps

Output:
  Post-Restart Recovery Assessment
  ────────────────────────────────────
  Strokes since restart:   12
  Recovery gap:            3076s (51.3 min)
  Post-restart cadence:    16.2s (target: 15s)
  Cadence ratio:           1.08x
  Interval trend:          stable (stddev 1.8s)
  Burst strokes:           0
  Recovery score:          85/100 (good)
  Verdict:                 clean recovery

Exit codes:
  0 — good or clean recovery (score >= 60)
  1 — fair or slow recovery (score 20-59)
  2 — burst or no recovery (score < 20)
  3 — cannot determine (insufficient data)

Usage:
  python3 tools/post_restart_recovery.py
  python3 tools/post_restart_recovery.py --json
  python3 tools/post_restart_recovery.py --target 15 --window 50
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, stdev


RESTART_GAP_MULTIPLIER = 10.0  # gap > 10x target = likely restart boundary


@dataclass
class RecoveryReport:
    strokes_since_restart: int
    recovery_gap_seconds: float
    post_restart_mean_cadence: float
    target_cadence: float
    cadence_ratio: float
    interval_stddev: float
    burst_count: int
    score: int
    verdict: str


def find_repo_root(start: Path | None = None) -> Path:
    """Walk up from start (or cwd) to find the repo root containing data/."""
    p = start or Path.cwd()
    for parent in [p, *p.parents]:
        if (parent / "data" / "strokes.jsonl").exists():
            return parent
    return p


def read_recent_strokes(repo: Path, window: int = 200) -> list[dict]:
    """Read the last `window` strokes from strokes.jsonl."""
    strokes_path = repo / "data" / "strokes.jsonl"
    if not strokes_path.exists():
        return []

    lines: list[str] = []
    with open(strokes_path, "r", encoding="utf-8") as f:
        # Read last portion of file efficiently
        f.seek(0, 2)
        size = f.tell()
        if size == 0:
            return []
        # Read enough to cover `window` strokes (avg ~150 bytes each)
        read_bytes = min(size, window * 256)
        f.seek(size - read_bytes)
        raw = f.read()
        lines = raw.strip().split("\n")

    strokes = []
    for line in lines[-window:]:
        line = line.strip()
        if not line:
            continue
        try:
            strokes.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return strokes


def parse_timestamp(ts: str) -> datetime:
    """Parse an ISO 8601 timestamp string to datetime."""
    # Handle both with and without timezone info
    ts = ts.strip()
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    return datetime.fromisoformat(ts)


def find_restart_boundary(
    strokes: list[dict], target_seconds: float
) -> int | None:
    """Find the index of the stroke immediately after a restart gap.

    Returns the index into the strokes list, or None if no restart found.
    """
    threshold = target_seconds * RESTART_GAP_MULTIPLIER
    for i in range(1, len(strokes)):
        try:
            t_prev = parse_timestamp(strokes[i - 1]["at"])
            t_curr = parse_timestamp(strokes[i]["at"])
            gap = (t_curr - t_prev).total_seconds()
            if gap >= threshold:
                return i
        except (KeyError, ValueError):
            continue
    return None


def count_burst_strokes(intervals: list[float], target: float) -> int:
    """Count intervals that are suspiciously short (< 0.3x target).

    Burst strokes indicate catch-up behavior — the writer is firing
    rapidly to make up for lost time rather than resuming normal cadence.
    """
    burst_threshold = target * 0.3
    return sum(1 for iv in intervals if iv < burst_threshold)


def compute_score(
    intervals: list[float], target: float, burst_count: int
) -> int:
    """Compute a 0-100 recovery quality score.

    Factors:
      - cadence accuracy: how close mean interval is to target
      - stability: how low the stddev is relative to target
      - burst penalty: rapid catchup strokes reduce score
      - ramp length: how many strokes before settling
    """
    if not intervals:
        return 0

    mean_iv = mean(intervals)
    std_iv = stdev(intervals) if len(intervals) > 1 else 0.0

    # Cadence accuracy: 40 points max
    ratio = mean_iv / target if target > 0 else float("inf")
    if 0.8 <= ratio <= 1.5:
        accuracy_score = 40
    elif 0.5 <= ratio <= 2.0:
        accuracy_score = 25
    else:
        accuracy_score = 5

    # Stability: 30 points max
    jitter_ratio = std_iv / target if target > 0 else float("inf")
    if jitter_ratio < 0.3:
        stability_score = 30
    elif jitter_ratio < 0.5:
        stability_score = 22
    elif jitter_ratio < 1.0:
        stability_score = 12
    else:
        stability_score = 5

    # Burst penalty: 20 points max, deducted for bursts
    burst_ratio = burst_count / len(intervals) if intervals else 0
    burst_score = max(0, 20 - int(burst_ratio * 60))

    # Ramp length: 10 points max — how many elevated intervals at start
    elevated_prefix = 0
    for iv in intervals:
        if iv > target * 2.0:
            elevated_prefix += 1
        else:
            break
    if elevated_prefix == 0:
        ramp_score = 10
    elif elevated_prefix <= 2:
        ramp_score = 7
    elif elevated_prefix <= 5:
        ramp_score = 4
    else:
        ramp_score = 1

    return accuracy_score + stability_score + burst_score + ramp_score


def classify_score(score: int) -> str:
    """Map score to a human-readable verdict."""
    if score >= 85:
        return "clean recovery"
    elif score >= 60:
        return "good recovery"
    elif score >= 40:
        return "fair recovery"
    elif score >= 20:
        return "slow recovery"
    else:
        return "burst or no recovery"


def assess_recovery(
    repo: Path | None = None,
    target: float = 15.0,
    window: int = 200,
) -> RecoveryReport | None:
    """Main entry point: assess post-restart recovery quality."""
    repo = repo or find_repo_root()
    strokes = read_recent_strokes(repo, window)

    if len(strokes) < 2:
        return None

    restart_idx = find_restart_boundary(strokes, target)
    if restart_idx is None:
        # No restart detected — evaluate all recent strokes
        restart_idx = 0
        gap = 0.0
    else:
        t_before = parse_timestamp(strokes[restart_idx - 1]["at"])
        t_after = parse_timestamp(strokes[restart_idx]["at"])
        gap = (t_after - t_before).total_seconds()

    post_strokes = strokes[restart_idx:]
    if len(post_strokes) < 2:
        return RecoveryReport(
            strokes_since_restart=len(post_strokes),
            recovery_gap_seconds=gap,
            post_restart_mean_cadence=0.0,
            target_cadence=target,
            cadence_ratio=0.0,
            interval_stddev=0.0,
            burst_count=0,
            score=0,
            verdict="no recovery — insufficient data",
        )

    # Compute intervals
    intervals = []
    for i in range(1, len(post_strokes)):
        t_prev = parse_timestamp(post_strokes[i - 1]["at"])
        t_curr = parse_timestamp(post_strokes[i]["at"])
        intervals.append((t_curr - t_prev).total_seconds())

    mean_iv = mean(intervals)
    std_iv = stdev(intervals) if len(intervals) > 1 else 0.0
    ratio = mean_iv / target if target > 0 else 0.0
    burst = count_burst_strokes(intervals, target)
    score = compute_score(intervals, target, burst)
    verdict = classify_score(score)

    return RecoveryReport(
        strokes_since_restart=len(post_strokes),
        recovery_gap_seconds=gap,
        post_restart_mean_cadence=round(mean_iv, 1),
        target_cadence=target,
        cadence_ratio=round(ratio, 2),
        interval_stddev=round(std_iv, 1),
        burst_count=burst,
        score=score,
        verdict=verdict,
    )


def format_text(report: RecoveryReport) -> str:
    """Format the report as human-readable text."""
    lines = [
        "Post-Restart Recovery Assessment",
        "─" * 40,
        f"Strokes since restart:   {report.strokes_since_restart}",
        f"Recovery gap:            {report.recovery_gap_seconds:.0f}s"
        + (f" ({report.recovery_gap_seconds / 60:.1f} min)"
           if report.recovery_gap_seconds > 60 else ""),
        f"Post-restart cadence:    {report.post_restart_mean_cadence}s"
        + f" (target: {report.target_cadence}s)",
        f"Cadence ratio:           {report.cadence_ratio}x",
        f"Interval stability:      stddev {report.interval_stddev}s",
        f"Burst strokes:           {report.burst_count}",
        f"Recovery score:          {report.score}/100 ({classify_score(report.score)})",
        f"Verdict:                 {report.verdict}",
    ]
    return "\n".join(lines)


def verdict_to_exit(report: RecoveryReport) -> int:
    """Map report to an exit code."""
    if report.score >= 60:
        return 0
    elif report.score >= 20:
        return 1
    else:
        return 2


def main():
    parser = argparse.ArgumentParser(
        description="Assess writer recovery quality after a process restart."
    )
    parser.add_argument(
        "--repo", type=str, default=None,
        help="Path to repo root (default: auto-detect)",
    )
    parser.add_argument(
        "--target", type=float, default=15.0,
        help="Target cadence in seconds (default: 15)",
    )
    parser.add_argument(
        "--window", type=int, default=200,
        help="Number of recent strokes to analyze (default: 200)",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="Output JSON instead of text",
    )
    args = parser.parse_args()

    repo = Path(args.repo) if args.repo else find_repo_root()
    report = assess_recovery(repo, args.target, args.window)

    if report is None:
        print("insufficient data to assess recovery", file=sys.stderr)
        sys.exit(3)

    if args.json:
        print(json.dumps(asdict(report), indent=2))
    else:
        print(format_text(report))

    sys.exit(verdict_to_exit(report))


if __name__ == "__main__":
    main()
