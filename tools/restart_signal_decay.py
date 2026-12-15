#!/usr/bin/env python3
"""restart_signal_decay.py — score the information value of restart events.

Not all restarts are equally informative. A restart after 23 hours of
clean operation signals a genuine anomaly worth investigating. A restart
40 minutes after the previous one signals background noise — the system
is in a degraded steady state where restarts have become routine.

This tool analyzes restart events (commits matching recovery patterns)
and scores each one from 0.0 (noise) to 1.0 (high signal) on three axes:

1. **Temporal density** — How many restarts happened in the recent window?
   Sparse restarts = high signal. Clustered restarts = low signal.

2. **Recovery quality** — How long did the system run after each restart
   before failing again? Long clean runs = high signal. Rapid re-failure
   = low signal.

3. **Root cause diversity** — Are restarts caused by the same issue or
   different ones? Single cause = one unit of info. Multiple causes =
   system is fragile in several ways.

Output:
  Restart Signal Decay Report
  ───────────────────────────────────────
  Restart events analyzed:   8
  Window:                    48 hours
  Mean signal score:         0.42
  Signal trend:              declining

  Event  Time        Gap     Score   Interpretation
  ─────  ──────────  ──────  ──────  ──────────────────
  #1     12-14 22:10  2h40m   0.78   isolated anomaly
  #2     12-15 01:05  2h55m   0.65   follow-up, moderate
  #3     12-15 01:12    7m    0.12   noise (same cluster)
  ...

Exit codes:
  0 — mean signal >= 0.50 (restarts carry useful information)
  1 — mean signal < 0.50 (restarts have become noise)
  2 — declining trend (signal value eroding over time)
  3 — insufficient data (< 2 restart events)
  4 — error (git failure)

Usage:
  python3 tools/restart_signal_decay.py
  python3 tools/restart_signal_decay.py --json
  python3 tools/restart_signal_decay.py --window 72
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent

RECOVERY_RE = re.compile(
    r"(process restart|before process restart|post-restart|"
    r"recovery|commit pending changes before)",
    re.IGNORECASE,
)


@dataclass
class RestartEvent:
    sha: str
    timestamp: datetime
    message: str


@dataclass
class ScoredEvent:
    sha: str
    time_str: str
    gap_minutes: Optional[float]
    signal_score: float
    interpretation: str


@dataclass
class DecayReport:
    total_events: int
    window_hours: float
    mean_score: float
    trend: str
    events: List[ScoredEvent]


def read_restart_events(window_hours: float = 48) -> List[RestartEvent]:
    """Read recovery-classified commits from git log within the window."""
    since = (
        datetime.now(timezone.utc) - timedelta(hours=window_hours)
    ).strftime("%Y-%m-%dT%H:%M:%S")

    cmd = [
        "git", "log", "--all",
        f"--since={since}",
        "--format=%H|%aI|%s",
    ]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, cwd=str(REPO), timeout=30,
        )
        if result.returncode != 0:
            return []
    except Exception:
        return []

    events = []
    for line in result.stdout.strip().splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split("|", 2)
        if len(parts) != 3:
            continue
        sha, ts_str, msg = parts
        if not RECOVERY_RE.search(msg):
            continue
        try:
            ts = datetime.fromisoformat(ts_str)
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
        except (ValueError, TypeError):
            continue
        events.append(RestartEvent(sha=sha[:12], timestamp=ts, message=msg))

    events.sort(key=lambda e: e.timestamp)
    return events


def _temporal_density_score(
    gap_minutes: Optional[float],
    window_gaps: List[float],
) -> float:
    """Score based on how clustered this restart is with others.

    Long gap from previous restart → high score (isolated event).
    Short gap → low score (part of a cluster).
    """
    if gap_minutes is None:
        return 0.85  # first event in window: assume isolated

    if gap_minutes < 10:
        return 0.10
    elif gap_minutes < 30:
        return 0.25
    elif gap_minutes < 60:
        return 0.45
    elif gap_minutes < 180:
        return 0.65
    elif gap_minutes < 720:
        return 0.80
    else:
        return 0.95


def _recovery_quality_score(
    gap_minutes: Optional[float],
    next_gap_minutes: Optional[float],
) -> float:
    """Score based on how long the system ran after this restart.

    If the next restart came quickly, this restart didn't fix much.
    If the system ran for hours after, the restart was meaningful.
    """
    look_forward = next_gap_minutes
    if look_forward is None:
        return 0.60  # last event: unknown recovery quality, neutral

    if look_forward < 10:
        return 0.08
    elif look_forward < 30:
        return 0.20
    elif look_forward < 60:
        return 0.40
    elif look_forward < 180:
        return 0.60
    elif look_forward < 720:
        return 0.80
    else:
        return 0.92


def _root_cause_score(
    message: str, all_messages: List[str], self_index: int = -1,
) -> float:
    """Heuristic: if this restart's message is very similar to others,
    it's likely the same root cause → lower score.

    self_index: index of this message in all_messages, to skip self-comparison.
    When -1, compares against all non-identical strings.
    """
    stopwords = {"the", "a", "an", "of", "to", "in", "and", "for", "is",
                 "on", "at", "by", "it", "as", "be", "or", "from", "with",
                 "was", "are", "been", "has", "had", "not", "but", "this",
                 "that", "which", "when", "where", "how", "what", "who"}

    keywords = set(re.findall(r"\w+", message.lower())) - stopwords

    if not keywords or len(all_messages) < 2:
        return 0.50

    similarities = []
    for idx, other in enumerate(all_messages):
        if idx == self_index:
            continue
        other_kw = set(re.findall(r"\w+", other.lower())) - stopwords
        if not other_kw:
            continue
        jaccard = len(keywords & other_kw) / len(keywords | other_kw)
        similarities.append(jaccard)

    if not similarities:
        return 0.50

    avg_sim = sum(similarities) / len(similarities)
    # high similarity → likely same cause → lower score
    return round(max(0.05, 1.0 - avg_sim), 2)


def _interpret(score: float, gap_minutes: Optional[float]) -> str:
    """Human-readable interpretation of a scored event."""
    if score >= 0.75:
        return "isolated anomaly"
    elif score >= 0.55:
        return "moderate signal"
    elif score >= 0.35:
        if gap_minutes is not None and gap_minutes < 60:
            return "follow-up, moderate"
        return "declining signal"
    elif score >= 0.15:
        return "noise (clustered)"
    else:
        return "noise (same cluster)"


def score_events(events: List[RestartEvent]) -> DecayReport:
    """Score each restart event and produce a report."""
    if not events:
        return DecayReport(
            total_events=0, window_hours=0,
            mean_score=0.0, trend="unknown", events=[],
        )

    all_messages = [e.message for e in events]
    scored: List[ScoredEvent] = []

    for i, ev in enumerate(events):
        # gap from previous event
        prev_gap = None
        if i > 0:
            delta = ev.timestamp - events[i - 1].timestamp
            prev_gap = delta.total_seconds() / 60.0

        # gap to next event (recovery quality lookahead)
        next_gap = None
        if i < len(events) - 1:
            delta = events[i + 1].timestamp - ev.timestamp
            next_gap = delta.total_seconds() / 60.0

        # compute all gaps for context
        all_gaps = []
        for j in range(1, len(events)):
            g = (events[j].timestamp - events[j - 1].timestamp).total_seconds() / 60.0
            all_gaps.append(g)

        td = _temporal_density_score(prev_gap, all_gaps)
        rq = _recovery_quality_score(prev_gap, next_gap)
        rc = _root_cause_score(ev.message, all_messages, self_index=i)

        # weighted average: temporal density 40%, recovery quality 35%, root cause 25%
        score = round(td * 0.40 + rq * 0.35 + rc * 0.25, 2)

        time_str = ev.timestamp.strftime("%m-%d %H:%M")
        gap_str = prev_gap
        interp = _interpret(score, prev_gap)

        scored.append(ScoredEvent(
            sha=ev.sha,
            time_str=time_str,
            gap_minutes=gap_str,
            signal_score=score,
            interpretation=interp,
        ))

    scores = [s.signal_score for s in scored]
    mean_score = round(sum(scores) / len(scores), 2) if scores else 0.0
    trend = _compute_trend(scores)

    if events:
        span = (events[-1].timestamp - events[0].timestamp).total_seconds() / 3600.0
    else:
        span = 0.0

    return DecayReport(
        total_events=len(events),
        window_hours=round(span, 1),
        mean_score=mean_score,
        trend=trend,
        events=scored,
    )


def _compute_trend(scores: List[float]) -> str:
    """Determine if signal value is increasing, stable, or declining."""
    if len(scores) < 3:
        return "insufficient data"

    mid = len(scores) // 2
    first_half = scores[:mid]
    second_half = scores[mid:]

    avg_first = sum(first_half) / len(first_half)
    avg_second = sum(second_half) / len(second_half)

    delta = avg_second - avg_first
    if delta > 0.10:
        return "increasing"
    elif delta < -0.10:
        return "declining"
    else:
        return "stable"


def format_report(report: DecayReport) -> str:
    """Format for human-readable output."""
    lines = [
        "Restart Signal Decay Report",
        "───────────────────────────────────────",
        f"  Restart events analyzed:   {report.total_events}",
        f"  Window:                    {report.window_hours:.0f} hours",
        f"  Mean signal score:         {report.mean_score:.2f}",
        f"  Signal trend:              {report.trend}",
        "",
        "  Event  Time        Gap     Score   Interpretation",
        "  ─────  ──────────  ──────  ──────  ──────────────────",
    ]

    for i, ev in enumerate(report.events):
        if ev.gap_minutes is not None:
            if ev.gap_minutes < 60:
                gap_str = f"{ev.gap_minutes:.0f}m"
            else:
                gap_str = f"{ev.gap_minutes / 60:.1f}h"
        else:
            gap_str = "—"

        lines.append(
            f"  #{i+1:<4d} {ev.time_str:<11s} {gap_str:>7s}  "
            f"{ev.signal_score:.2f}   {ev.interpretation}"
        )

    lines.append("")
    if report.mean_score >= 0.50:
        lines.append("  Verdict: restarts carry useful information")
    else:
        lines.append("  Verdict: restarts have become background noise")

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Score information value of restart events."
    )
    parser.add_argument(
        "--window", "-w", type=float, default=48,
        help="lookback window in hours (default: 48)",
    )
    parser.add_argument(
        "--json", dest="json_output", action="store_true",
        help="output as JSON",
    )
    args = parser.parse_args()

    events = read_restart_events(args.window)
    if len(events) < 2:
        print("error: fewer than 2 restart events found", file=sys.stderr)
        return 3

    report = score_events(events)

    if args.json_output:
        print(json.dumps(asdict(report), indent=2, default=str))
    else:
        print(format_report(report))

    if report.trend == "declining":
        return 2
    if report.mean_score < 0.50:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
