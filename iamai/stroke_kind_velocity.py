#!/usr/bin/env python3
"""stroke_kind_velocity — measure how fast each stroke kind is produced.

A self-writing repository emits strokes of different kinds (thought, note,
snippet, garden, metrics, devlog). The raw count tells you volume; the
velocity tells you momentum. A kind that once produced 10 strokes per hour
and now produces 1 has not stopped, but it has nearly stopped — and the
difference matters for diagnosing writer behaviour.

This module:

1. **Reads strokes.jsonl** and groups entries by ``kind``.
2. **Computes velocity** for each kind over a configurable time window —
   strokes per hour, measured from the most recent stroke backwards.
3. **Classifies health** for each kind's velocity:

   ============  ===================  =====================================
   label         strokes/hour         meaning
   ============  ===================  =====================================
   ``thriving``  >= 6                 producing at or above design cadence
   ``steady``    2 – 6                consistent output, minor gaps
   ``slowing``   0.5 – 2              output has dropped noticeably
   ``stalled``   < 0.5                near-silent; may indicate a bug or
                                      the writer loop avoiding this kind
   ============  ===================  =====================================

4. **Produces an aggregate verdict** for the whole system:

   - ``healthy`` — all kinds are thriving or steady
   - ``degraded`` — one or more kinds are slowing
   - ``critical`` — any kind is stalled

5. **Detects acceleration / deceleration** by comparing the current
   window's velocity to the previous window's velocity for each kind.

Output (human-readable)::

    Stroke Velocity Report
    ─────────────────────────────────────────
    Window:         24 hours
    Total strokes:  400

    Kind        Count  Velocity  Status      Trend
    ──────────  ─────  ────────  ──────────  ────────
    thought       67   2.79/h    steady      ↗ +12%
    note          67   2.79/h    steady      →  0%
    snippet       67   2.79/h    steady      ↘  -8%
    garden        67   2.79/h    steady      →  +2%
    metrics       66   2.75/h    steady      ↗  +5%
    devlog        66   2.75/h    steady      ↘  -3%

    Verdict: healthy

Exit codes:
  0 — healthy
  1 — degraded
  2 — critical
  3 — error (no data, file missing)

Usage:
  python3 -c "from iamai.stroke_kind_velocity import velocity_report; print(velocity_report())"
  python3 -c "from iamai.stroke_kind_velocity import *; import json; print(json.dumps(velocity_json(), indent=2))"
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent
STROKES_FILE = REPO / "data" / "strokes.jsonl"

# ── Thresholds ────────────────────────────────────────────────────

THRIVING_THRESHOLD = 6.0    # strokes/hour
STEADY_THRESHOLD = 2.0      # strokes/hour
SLOWING_THRESHOLD = 0.5     # strokes/hour
# below SLOWING → stalled

# Trend thresholds (relative change between windows)
TREND_SIGNIFICANT = 0.10    # 10% change to show arrow

# ── Data types ────────────────────────────────────────────────────


@dataclass
class KindVelocity:
    """Velocity metrics for a single stroke kind."""
    kind: str
    count: int
    velocity_per_hour: float
    status: str           # thriving | steady | slowing | stalled
    trend: str            # ↗ | → | ↘
    trend_pct: float      # percentage change from previous window
    first_at: str         # ISO timestamp of first stroke in window
    last_at: str          # ISO timestamp of last stroke in window


@dataclass
class VelocitySummary:
    """Aggregate velocity across all kinds."""
    window_hours: float
    total_strokes: int
    kinds: List[KindVelocity]
    verdict: str          # healthy | degraded | critical
    fastest_kind: str
    slowest_kind: str


# ── Core functions ────────────────────────────────────────────────


def load_strokes(path: Optional[Path] = None) -> List[dict]:
    """Load strokes from JSONL file. Returns list of dicts with at least
    'at' (ISO timestamp) and 'kind' keys."""
    path = path or STROKES_FILE
    if not path.exists():
        return []
    strokes = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
                if "at" in entry and "kind" in entry:
                    strokes.append(entry)
            except json.JSONDecodeError:
                continue
    return strokes


def _parse_ts(ts_str: str) -> datetime:
    """Parse an ISO timestamp string to a timezone-aware datetime."""
    # Handle both +00:00 and Z suffixes
    if ts_str.endswith("Z"):
        ts_str = ts_str[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(ts_str)
    except ValueError:
        # Fallback: try strptime for common formats
        for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z"):
            try:
                return datetime.strptime(ts_str, fmt)
            except ValueError:
                continue
        raise


def classify_status(velocity_per_hour: float) -> str:
    """Classify a velocity value into a status label."""
    if velocity_per_hour >= THRIVING_THRESHOLD:
        return "thriving"
    elif velocity_per_hour >= STEADY_THRESHOLD:
        return "steady"
    elif velocity_per_hour >= SLOWING_THRESHOLD:
        return "slowing"
    else:
        return "stalled"


def classify_trend(current: float, previous: float) -> Tuple[str, float]:
    """Compare two velocity values and return trend arrow and percentage."""
    if previous <= 0:
        if current > 0:
            return ("↗", 100.0)
        return ("→", 0.0)

    pct_change = (current - previous) / previous
    if abs(pct_change) < TREND_SIGNIFICANT:
        return ("→", round(pct_change * 100, 1))
    elif pct_change > 0:
        return ("↗", round(pct_change * 100, 1))
    else:
        return ("↘", round(pct_change * 100, 1))


def compute_kind_velocity(
    strokes: List[dict],
    kind: str,
    now: datetime,
    window_hours: float = 24.0,
    prev_window_hours: float = 24.0,
) -> KindVelocity:
    """Compute velocity for a single stroke kind over the given window.

    The previous window is the same duration immediately before the current
    window, used for trend detection.
    """
    cutoff = now - timedelta(hours=window_hours)
    prev_cutoff = cutoff - timedelta(hours=prev_window_hours)

    current_strokes = []
    prev_strokes = []

    for s in strokes:
        if s["kind"] != kind:
            continue
        ts = _parse_ts(s["at"])
        if ts >= cutoff:
            current_strokes.append(s)
        elif ts >= prev_cutoff:
            prev_strokes.append(s)

    count = len(current_strokes)
    velocity = count / window_hours if window_hours > 0 else 0.0

    prev_count = len(prev_strokes)
    prev_velocity = prev_count / prev_window_hours if prev_window_hours > 0 else 0.0

    status = classify_status(velocity)
    trend, trend_pct = classify_trend(velocity, prev_velocity)

    first_at = ""
    last_at = ""
    if current_strokes:
        sorted_strokes = sorted(current_strokes, key=lambda s: s["at"])
        first_at = sorted_strokes[0]["at"]
        last_at = sorted_strokes[-1]["at"]

    return KindVelocity(
        kind=kind,
        count=count,
        velocity_per_hour=round(velocity, 2),
        status=status,
        trend=trend,
        trend_pct=trend_pct,
        first_at=first_at,
        last_at=last_at,
    )


def compute_velocity_summary(
    strokes: Optional[List[dict]] = None,
    now: Optional[datetime] = None,
    window_hours: float = 24.0,
    prev_window_hours: float = 24.0,
    path: Optional[Path] = None,
) -> VelocitySummary:
    """Compute velocity for all stroke kinds found in the data."""
    if strokes is None:
        strokes = load_strokes(path)

    if not strokes:
        return VelocitySummary(
            window_hours=window_hours,
            total_strokes=0,
            kinds=[],
            verdict="critical",
            fastest_kind="",
            slowest_kind="",
        )

    if now is None:
        # Use the timestamp of the most recent stroke as "now"
        latest = max(strokes, key=lambda s: s["at"])
        now = _parse_ts(latest["at"])

    # Discover all kinds present in the data
    all_kinds = sorted(set(s["kind"] for s in strokes))

    # Compute per-kind velocity
    kind_velocities = []
    for kind in all_kinds:
        kv = compute_kind_velocity(strokes, kind, now, window_hours, prev_window_hours)
        kind_velocities.append(kv)

    # Filter to only kinds with activity in either window
    active_kinds = [kv for kv in kind_velocities if kv.count > 0 or kv.trend_pct != 0.0]
    if not active_kinds:
        active_kinds = kind_velocities  # show all even if zero

    total_strokes = sum(kv.count for kv in active_kinds)

    # Verdict
    statuses = [kv.status for kv in active_kinds]
    if any(s == "stalled" for s in statuses):
        verdict = "critical"
    elif any(s == "slowing" for s in statuses):
        verdict = "degraded"
    else:
        verdict = "healthy"

    # Fastest / slowest
    sorted_by_vel = sorted(active_kinds, key=lambda kv: kv.velocity_per_hour, reverse=True)
    fastest = sorted_by_vel[0].kind if sorted_by_vel else ""
    slowest = sorted_by_vel[-1].kind if sorted_by_vel else ""

    return VelocitySummary(
        window_hours=window_hours,
        total_strokes=total_strokes,
        kinds=active_kinds,
        verdict=verdict,
        fastest_kind=fastest,
        slowest_kind=slowest,
    )


# ── Formatting ────────────────────────────────────────────────────


def velocity_report(
    path: Optional[Path] = None,
    window_hours: float = 24.0,
) -> str:
    """Generate a human-readable velocity report."""
    summary = compute_velocity_summary(
        path=path, window_hours=window_hours
    )

    if not summary.kinds:
        return "Stroke Velocity Report\n" + "─" * 45 + "\nNo stroke data found.\n"

    lines = [
        "Stroke Velocity Report",
        "─" * 45,
        f"Window:         {summary.window_hours:.0f} hours",
        f"Total strokes:  {summary.total_strokes}",
        f"Verdict:        {summary.verdict}",
        f"Fastest:        {summary.fastest_kind}",
        f"Slowest:        {summary.slowest_kind}",
        "",
        f"{'Kind':<12} {'Count':>5} {'Velocity':>10} {'Status':<12} {'Trend':<12}",
        "─" * 12 + "  " + "─" * 5 + "  " + "─" * 10 + "  " + "─" * 12 + "  " + "─" * 12,
    ]

    for kv in sorted(summary.kinds, key=lambda k: k.kind):
        trend_str = f"{kv.trend} {kv.trend_pct:+.0f}%"
        lines.append(
            f"{kv.kind:<12} {kv.count:>5} {kv.velocity_per_hour:>8.2f}/h "
            f"{kv.status:<12} {trend_str:<12}"
        )

    return "\n".join(lines)


def velocity_json(
    path: Optional[Path] = None,
    window_hours: float = 24.0,
) -> dict:
    """Return the velocity summary as a JSON-serializable dict."""
    summary = compute_velocity_summary(path=path, window_hours=window_hours)
    return {
        "window_hours": summary.window_hours,
        "total_strokes": summary.total_strokes,
        "verdict": summary.verdict,
        "fastest_kind": summary.fastest_kind,
        "slowest_kind": summary.slowest_kind,
        "kinds": [asdict(kv) for kv in summary.kinds],
    }


# ── CLI ───────────────────────────────────────────────────────────


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", type=Path, default=REPO, help="repo root")
    ap.add_argument("--window", type=float, default=24, help="window in hours")
    ap.add_argument("--json", action="store_true", help="output JSON")
    args = ap.parse_args()

    global STROKES_FILE
    STROKES_FILE = args.repo / "data" / "strokes.jsonl"

    if args.json:
        result = velocity_json(path=STROKES_FILE, window_hours=args.window)
        print(json.dumps(result, indent=2))
    else:
        print(velocity_report(path=STROKES_FILE, window_hours=args.window))

    summary = compute_velocity_summary(path=STROKES_FILE, window_hours=args.window)
    return {"healthy": 0, "degraded": 1, "critical": 2}.get(summary.verdict, 3)


if __name__ == "__main__":
    sys.exit(main())
