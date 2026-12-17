#!/usr/bin/env python3
"""stroke_session_rhythm — detect writing sessions and classify their rhythm.

The IamAI writer emits one stroke roughly every 15 seconds, but the
process gets recycled, the sandbox sleeps, or the batch committer
pauses for maintenance.  These interruptions create natural *sessions*
in the stroke log — clusters of strokes separated by gaps that are
significantly longer than the design cadence.

This module:

1. **Segments** the stroke log into sessions using an adaptive gap
   threshold (``session_gap_s``, default 120 s = 8× the 15 s cadence).
2. **Profiles** each session: stroke count, duration, kinds represented,
   mean intra-session gap, and productivity (strokes per minute).
3. **Classifies** the overall writing rhythm into one of four styles:

   ============  =========================================================
   verdict       pattern
   ============  =========================================================
   ``metronome`` regular sessions with similar length and spacing
   ``sprint``    short, frequent bursts separated by brief pauses
   ``marathon``  long sessions with infrequent but extended breaks
   ``erratic``   no consistent pattern — highly variable sessions
   ============  =========================================================

4. **Detects trends**: is the writer settling into longer sessions
   (*deepening*), fragmenting into shorter ones (*fragmenting*), or
   holding steady (*stable*)?

Public API::

    from iamai.stroke_session_rhythm import (
        segment_sessions,
        session_profile,
        rhythm_summary,
        classify_rhythm,
        rhythm_trend,
        session_stats,
    )

    sessions = segment_sessions(strokes)
    profiles = [session_profile(s) for s in sessions]
    summary  = rhythm_summary(strokes)
    verdict  = classify_rhythm(strokes)
    trend    = rhythm_trend(strokes)
    stats    = session_stats(strokes)

Strokes are dicts with at least:

- ``at`` (str): ISO-8601 timestamp
- ``kind`` (str): stroke category

Strokes missing ``at`` are silently skipped.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

_DEFAULT_SESSION_GAP = 120  # seconds — 8× the 15 s design cadence
_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "strokes.jsonl"


def _parse_ts(raw: str) -> datetime | None:
    """Parse an ISO-8601 timestamp, returning None on failure."""
    try:
        return datetime.fromisoformat(raw)
    except (ValueError, TypeError):
        return None


def _load_strokes(path: str | Path | None = None) -> list[dict[str, Any]]:
    """Load strokes from the JSONL file (default: repo data/strokes.jsonl)."""
    p = Path(path) if path else _DATA_PATH
    if not p.exists():
        return []
    strokes: list[dict[str, Any]] = []
    with open(p, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                strokes.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return strokes


def _timestamped(strokes: list[dict]) -> list[tuple[datetime, dict]]:
    """Filter strokes to those with valid timestamps, sorted by time."""
    pairs = []
    for s in strokes:
        ts = _parse_ts(s.get("at", ""))
        if ts is not None:
            pairs.append((ts, s))
    pairs.sort(key=lambda p: p[0])
    return pairs


# ---------------------------------------------------------------------------
# segmentation
# ---------------------------------------------------------------------------


def segment_sessions(
    strokes: list[dict],
    session_gap_s: float = _DEFAULT_SESSION_GAP,
) -> list[list[dict]]:
    """Split *strokes* into sessions separated by gaps ≥ *session_gap_s*.

    Returns a list of sessions, each session being a list of stroke dicts.
    Strokes without a valid ``at`` field are silently skipped.
    """
    pairs = _timestamped(strokes)
    if not pairs:
        return []

    sessions: list[list[dict]] = []
    current: list[dict] = [pairs[0][1]]
    prev_ts = pairs[0][0]

    for ts, stroke in pairs[1:]:
        gap = (ts - prev_ts).total_seconds()
        if gap >= session_gap_s:
            sessions.append(current)
            current = [stroke]
        else:
            current.append(stroke)
        prev_ts = ts

    sessions.append(current)
    return sessions


# ---------------------------------------------------------------------------
# per-session profile
# ---------------------------------------------------------------------------


def session_profile(session: list[dict]) -> dict[str, Any]:
    """Compute a profile dict for a single session (list of strokes).

    Returns
    -------
    dict with keys:
        ``stroke_count``  — number of strokes in the session
        ``kinds``         — set of kind values present
        ``kind_counts``   — dict mapping kind → count
        ``duration_s``    — seconds from first to last stroke (0 if one stroke)
        ``mean_gap_s``    — mean inter-stroke gap (0 if ≤1 stroke)
        ``strokes_per_min`` — productivity rate (0 if duration < 1 s)
    """
    if not session:
        return {
            "stroke_count": 0,
            "kinds": set(),
            "kind_counts": {},
            "duration_s": 0.0,
            "mean_gap_s": 0.0,
            "strokes_per_min": 0.0,
        }

    pairs = _timestamped(session)
    kinds: set[str] = set()
    kind_counts: dict[str, int] = {}
    for _, s in pairs:
        k = s.get("kind", "unknown")
        kinds.add(k)
        kind_counts[k] = kind_counts.get(k, 0) + 1

    duration_s = 0.0
    mean_gap_s = 0.0
    strokes_per_min = 0.0

    if len(pairs) >= 2:
        duration_s = (pairs[-1][0] - pairs[0][0]).total_seconds()
        gaps = [
            (pairs[i][0] - pairs[i - 1][0]).total_seconds()
            for i in range(1, len(pairs))
        ]
        mean_gap_s = sum(gaps) / len(gaps)

    if duration_s > 0:
        strokes_per_min = len(pairs) / (duration_s / 60.0)

    return {
        "stroke_count": len(pairs),
        "kinds": kinds,
        "kind_counts": kind_counts,
        "duration_s": duration_s,
        "mean_gap_s": mean_gap_s,
        "strokes_per_min": strokes_per_min,
    }


# ---------------------------------------------------------------------------
# aggregate stats
# ---------------------------------------------------------------------------


def session_stats(
    strokes: list[dict],
    session_gap_s: float = _DEFAULT_SESSION_GAP,
) -> dict[str, Any]:
    """Compute aggregate session statistics.

    Returns
    -------
    dict with keys:
        ``session_count``    — total number of sessions
        ``stroke_count``     — total strokes across all sessions
        ``mean_strokes``     — mean strokes per session
        ``median_strokes``   — median strokes per session
        ``mean_duration_s``  — mean session duration
        ``mean_gap_between_s`` — mean gap between consecutive sessions
        ``longest_session``  — max stroke count in a single session
        ``shortest_session`` — min stroke count in a single session
        ``std_strokes``      — std deviation of per-session stroke counts
    """
    sessions = segment_sessions(strokes, session_gap_s)
    if not sessions:
        return {
            "session_count": 0,
            "stroke_count": 0,
            "mean_strokes": 0.0,
            "median_strokes": 0.0,
            "mean_duration_s": 0.0,
            "mean_gap_between_s": 0.0,
            "longest_session": 0,
            "shortest_session": 0,
            "std_strokes": 0.0,
        }

    profiles = [session_profile(s) for s in sessions]
    counts = [p["stroke_count"] for p in profiles]
    durations = [p["duration_s"] for p in profiles]

    mean_strokes = sum(counts) / len(counts)
    sorted_counts = sorted(counts)
    n = len(sorted_counts)
    if n % 2 == 0:
        median_strokes = (sorted_counts[n // 2 - 1] + sorted_counts[n // 2]) / 2.0
    else:
        median_strokes = float(sorted_counts[n // 2])

    # inter-session gaps
    inter_gaps: list[float] = []
    timed = _timestamped(strokes)
    if len(sessions) >= 2:
        # find the last timestamp of each session and the first of the next
        session_bounds: list[tuple[datetime, datetime]] = []
        for sess in sessions:
            pairs = _timestamped(sess)
            if pairs:
                session_bounds.append((pairs[0][0], pairs[-1][0]))
        for i in range(1, len(session_bounds)):
            gap = (session_bounds[i][0] - session_bounds[i - 1][1]).total_seconds()
            inter_gaps.append(gap)

    mean_gap = sum(inter_gaps) / len(inter_gaps) if inter_gaps else 0.0

    # std deviation
    if len(counts) >= 2:
        variance = sum((c - mean_strokes) ** 2 for c in counts) / (len(counts) - 1)
        std = variance ** 0.5
    else:
        std = 0.0

    return {
        "session_count": len(sessions),
        "stroke_count": sum(counts),
        "mean_strokes": mean_strokes,
        "median_strokes": median_strokes,
        "mean_duration_s": sum(durations) / len(durations),
        "mean_gap_between_s": mean_gap,
        "longest_session": max(counts),
        "shortest_session": min(counts),
        "std_strokes": std,
    }


# ---------------------------------------------------------------------------
# classification
# ---------------------------------------------------------------------------


def classify_rhythm(
    strokes: list[dict],
    session_gap_s: float = _DEFAULT_SESSION_GAP,
) -> str:
    """Classify the writing rhythm as metronome / sprint / marathon / erratic.

    Heuristic:
    - Compute CV (coefficient of variation) of per-session stroke counts.
    - Compute mean session duration and mean inter-session gap.

    Rules:
    - If < 3 sessions → ``"erratic"`` (not enough data for a pattern).
    - CV ≤ 0.4 → ``"metronome"`` (consistent session sizes).
    - CV > 1.2 → ``"erratic"``.
    - Mean duration < 300 s (5 min) → ``"sprint"``.
    - Mean duration ≥ 300 s → ``"marathon"``.
    """
    stats = session_stats(strokes, session_gap_s)
    if stats["session_count"] < 3:
        return "erratic"

    mean = stats["mean_strokes"]
    std = stats["std_strokes"]
    if mean <= 0:
        return "erratic"
    cv = std / mean

    if cv <= 0.4:
        return "metronome"
    if cv > 1.2:
        return "erratic"

    if stats["mean_duration_s"] < 300:
        return "sprint"
    return "marathon"


def rhythm_summary(
    strokes: list[dict],
    session_gap_s: float = _DEFAULT_SESSION_GAP,
) -> dict[str, Any]:
    """Produce a full rhythm summary: stats + classification."""
    stats = session_stats(strokes, session_gap_s)
    stats["rhythm_class"] = classify_rhythm(strokes, session_gap_s)
    stats["trend"] = rhythm_trend(strokes, session_gap_s)
    return stats


# ---------------------------------------------------------------------------
# trend
# ---------------------------------------------------------------------------


def rhythm_trend(
    strokes: list[dict],
    session_gap_s: float = _DEFAULT_SESSION_GAP,
) -> str:
    """Detect whether sessions are getting longer, shorter, or stable.

    Splits the sessions in half and compares mean stroke count.

    Returns: ``"deepening"``, ``"fragmenting"``, or ``"stable"``.

    - If the later half has ≥ 1.5× the mean strokes of the earlier half →
      ``"deepening"``.
    - If the later half has ≤ 0.67× the mean strokes of the earlier half →
      ``"fragmenting"``.
    - Otherwise → ``"stable"``.
    """
    sessions = segment_sessions(strokes, session_gap_s)
    if len(sessions) < 4:
        return "stable"

    profiles = [session_profile(s) for s in sessions]
    counts = [p["stroke_count"] for p in profiles]

    mid = len(counts) // 2
    first_half = counts[:mid]
    second_half = counts[mid:]

    mean_first = sum(first_half) / len(first_half) if first_half else 1
    mean_second = sum(second_half) / len(second_half) if second_half else 1

    if mean_first <= 0:
        return "stable"

    ratio = mean_second / mean_first
    if ratio >= 1.5:
        return "deepening"
    if ratio <= 0.67:
        return "fragmenting"
    return "stable"
