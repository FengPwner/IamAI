"""ghost_stroke_detector — detect strokes logged but never written to disk.

A healthy writer produces strokes *and* commits them.  When a stroke
appears in the log but no corresponding file change exists on disk,
it is a **ghost stroke** — phantom work that looks productive but
never persisted.

Causes include:

- Writer process killed mid-write (stroke logged before ``fsync``).
- Batch committer skipped files that matched a stale glob.
- Disk full, permission error, or silent ``write()`` failure.
- Writer bug: logged intent without performing the action.

The core question: **is the writer doing work, or just *saying* it
did work?**

Severity grades:

==========  ===================================================
grade       meaning
==========  ===================================================
clean       ghost ratio < 0.02 — near-perfect accounting
drift       ≥ 0.02 — occasional phantom strokes
phantom     ≥ 0.10 — systematic loss, committer may be broken
severe      ≥ 0.20 — more than one in five strokes is a ghost
==========  ===================================================

The ghost ratio is computed as::

    ghost_ratio = ghost_count / total_strokes

where ``ghost_count`` is the number of logged strokes with no
corresponding file change within the detection window.

Usage::

    from iamai.ghost_stroke_detector import detect, ghost_report

    result = detect(
        logged_strokes=100,
        committed_strokes=87,
        window=60,
    )
    print(result["ghost_ratio"])    # 0.13
    print(result["grade"])          # "phantom"
    print(result["ghost_count"])    # 13

    print(ghost_report(result))
    # "ghost 0.13 (phantom) — 13/100 strokes never reached disk"
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence


# ---------------------------------------------------------------------------
# Grade boundaries
# ---------------------------------------------------------------------------

_GRADES = [
    (0.20, "severe"),
    (0.10, "phantom"),
    (0.02, "drift"),
]
_DEFAULT_GRADE = "clean"


def ghost_grade(ratio: float) -> str:
    """Classify a ghost ratio into a severity grade.

    >>> ghost_grade(0.0)
    'clean'
    >>> ghost_grade(0.01)
    'clean'
    >>> ghost_grade(0.02)
    'drift'
    >>> ghost_grade(0.10)
    'phantom'
    >>> ghost_grade(0.25)
    'severe'
    >>> ghost_grade(1.0)
    'severe'
    """
    for threshold, grade in _GRADES:
        if ratio >= threshold:
            return grade
    return _DEFAULT_GRADE


# ---------------------------------------------------------------------------
# Core detection
# ---------------------------------------------------------------------------

def ghost_count(logged: int, committed: int) -> int:
    """Return the number of ghost strokes (logged minus committed).

    >>> ghost_count(100, 87)
    13
    >>> ghost_count(50, 50)
    0
    >>> ghost_count(0, 0)
    0
    >>> ghost_count(10, 12)  # over-committed (replay) — clamp to 0
    0
    """
    return max(0, logged - committed)


def ghost_ratio(logged: int, committed: int) -> float:
    """Compute the ghost ratio, clamped to [0, 1].

    >>> ghost_ratio(100, 87)
    0.13
    >>> ghost_ratio(50, 50)
    0.0
    >>> ghost_ratio(0, 0)
    0.0
    >>> ghost_ratio(10, 12)
    0.0
    """
    if logged <= 0:
        return 0.0
    return round(max(0, logged - committed) / logged, 4)


def detect(
    logged_strokes: int,
    committed_strokes: int,
    window: int = 60,
) -> Dict[str, Any]:
    """Run ghost stroke detection on a single window.

    Parameters
    ----------
    logged_strokes : int
        Number of strokes the writer logged in the window.
    committed_strokes : int
        Number of strokes that actually appeared in git commits.
    window : int
        Window size in minutes (for reporting only).

    Returns
    -------
    dict with keys: ghost_count, ghost_ratio, grade, logged, committed, window

    >>> r = detect(100, 87, window=30)
    >>> r["ghost_count"]
    13
    >>> r["grade"]
    'phantom'
    >>> r["window"]
    30
    """
    gc = ghost_count(logged_strokes, committed_strokes)
    gr = ghost_ratio(logged_strokes, committed_strokes)
    return {
        "ghost_count": gc,
        "ghost_ratio": gr,
        "grade": ghost_grade(gr),
        "logged": logged_strokes,
        "committed": committed_strokes,
        "window": window,
    }


# ---------------------------------------------------------------------------
# Trend analysis across multiple windows
# ---------------------------------------------------------------------------

def ghost_trend(ratios: Sequence[float]) -> str:
    """Classify the trend of ghost ratios over time.

    Returns one of: "improving", "stable", "worsening".

    >>> ghost_trend([0.15, 0.10, 0.05, 0.02])
    'improving'
    >>> ghost_trend([0.05, 0.05, 0.05])
    'stable'
    >>> ghost_trend([0.01, 0.05, 0.12, 0.20])
    'worsening'
    >>> ghost_trend([])
    'stable'
    >>> ghost_trend([0.10])
    'stable'
    """
    if len(ratios) < 2:
        return "stable"

    first_half = ratios[: len(ratios) // 2]
    second_half = ratios[len(ratios) // 2 :]

    avg_first = sum(first_half) / len(first_half)
    avg_second = sum(second_half) / len(second_half)

    delta = avg_second - avg_first

    if delta < -0.02:
        return "improving"
    elif delta > 0.02:
        return "worsening"
    return "stable"


def sliding_window_ratios(
    logged_series: Sequence[int],
    committed_series: Sequence[int],
    window_size: int = 3,
) -> List[float]:
    """Compute ghost ratios over a sliding window of consecutive periods.

    >>> sliding_window_ratios([10, 10, 10, 10], [9, 8, 10, 7], 2)
    [0.15, 0.1, 0.15]
    >>> sliding_window_ratios([10], [10], 2)
    []
    >>> sliding_window_ratios([], [], 2)
    []
    """
    if len(logged_series) < window_size or len(committed_series) < window_size:
        return []

    ratios = []
    for i in range(len(logged_series) - window_size + 1):
        w_logged = sum(logged_series[i : i + window_size])
        w_committed = sum(committed_series[i : i + window_size])
        ratios.append(ghost_ratio(w_logged, w_committed))
    return ratios


# ---------------------------------------------------------------------------
# Per-type ghost detection
# ---------------------------------------------------------------------------

def per_type_ghost(
    logged_by_type: Dict[str, int],
    committed_by_type: Dict[str, int],
) -> Dict[str, Dict[str, Any]]:
    """Detect ghosts broken down by stroke type.

    >>> result = per_type_ghost(
    ...     {"garden": 20, "note": 15, "metrics": 10},
    ...     {"garden": 18, "note": 15, "metrics": 5},
    ... )
    >>> result["garden"]["ghost_count"]
    2
    >>> result["metrics"]["grade"]
    'severe'
    >>> result["note"]["ghost_count"]
    0
    """
    all_types = set(logged_by_type.keys()) | set(committed_by_type.keys())
    result = {}
    for stype in sorted(all_types):
        logged = logged_by_type.get(stype, 0)
        committed = committed_by_type.get(stype, 0)
        gc = ghost_count(logged, committed)
        gr = ghost_ratio(logged, committed)
        result[stype] = {
            "ghost_count": gc,
            "ghost_ratio": gr,
            "grade": ghost_grade(gr),
            "logged": logged,
            "committed": committed,
        }
    return result


def worst_type(
    logged_by_type: Dict[str, int],
    committed_by_type: Dict[str, int],
) -> tuple:
    """Return the stroke type with the highest ghost ratio.

    >>> worst_type(
    ...     {"garden": 20, "note": 15, "metrics": 10},
    ...     {"garden": 18, "note": 15, "metrics": 5},
    ... )
    ('metrics', 0.5, 'severe')
    >>> worst_type({}, {})
    ('', 0.0, 'clean')
    """
    breakdown = per_type_ghost(logged_by_type, committed_by_type)
    if not breakdown:
        return ("", 0.0, "clean")

    worst = max(breakdown.items(), key=lambda x: x[1]["ghost_ratio"])
    return (worst[0], worst[1]["ghost_ratio"], worst[1]["grade"])


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def ghost_report(result: Dict[str, Any]) -> str:
    """Format a detection result as a human-readable string.

    >>> ghost_report(detect(100, 87, window=30))
    'ghost 0.13 (phantom) — 13/100 strokes never reached disk [30min window]'
    >>> ghost_report(detect(50, 50))
    'ghost 0.0 (clean) — all 50/50 strokes accounted for [60min window]'
    >>> ghost_report(detect(0, 0))
    'ghost 0.0 (clean) — no strokes logged [60min window]'
    """
    gc = result["ghost_count"]
    gr = result["ghost_ratio"]
    grade = result["grade"]
    logged = result["logged"]
    committed = result["committed"]
    window = result.get("window", 60)

    if logged == 0:
        return f"ghost {gr} ({grade}) — no strokes logged [{window}min window]"

    if gc == 0:
        return (
            f"ghost {gr} ({grade}) — all {committed}/{logged} "
            f"strokes accounted for [{window}min window]"
        )

    return (
        f"ghost {gr} ({grade}) — {gc}/{logged} "
        f"strokes never reached disk [{window}min window]"
    )


# ---------------------------------------------------------------------------
# Aggregate health summary
# ---------------------------------------------------------------------------

def ghost_health(
    logged_series: Sequence[int],
    committed_series: Sequence[int],
    window_size: int = 3,
) -> Dict[str, Any]:
    """Produce an aggregate health summary across multiple periods.

    >>> h = ghost_health([10, 10, 10, 10], [9, 8, 10, 7])
    >>> h["total_ghosts"]
    6
    >>> h["overall_grade"]
    'phantom'
    >>> h["trend"]
    'worsening'

    >>> ghost_health([], [])["overall_grade"]
    'clean'
    """
    total_logged = sum(logged_series)
    total_committed = sum(committed_series)
    total_ghosts = ghost_count(total_logged, total_committed)
    overall_ratio = ghost_ratio(total_logged, total_committed)

    sw_ratios = sliding_window_ratios(
        logged_series, committed_series, window_size
    )
    trend = ghost_trend(sw_ratios) if sw_ratios else ghost_trend(
        [ghost_ratio(l, c) for l, c in zip(logged_series, committed_series)]
    )

    return {
        "total_logged": total_logged,
        "total_committed": total_committed,
        "total_ghosts": total_ghosts,
        "overall_ratio": overall_ratio,
        "overall_grade": ghost_grade(overall_ratio),
        "trend": trend,
        "periods": len(logged_series),
    }
