"""stroke_type_tunneling — detect when the writer gets stuck in a single stroke type.

A healthy writer rotates across stroke types (garden, metrics, note, snippet,
devlog, thought).  When one type dominates a window, the writer is "tunneling"
— producing volume without diversity.  This is distinct from cadence or
vitality: the writer can be fast, alive, and entirely monomaniacal.

Tunneling severity:

==========  ===================================================
grade       meaning
==========  ===================================================
clear       < 0.4 — healthy rotation, no dominant type
narrowing   ≥ 0.4 — one type starting to dominate
tunneled    ≥ 0.6 — sustained single-type output
locked      ≥ 0.8 — almost exclusively one type
==========  ===================================================

The tunneling index is computed as::

    index = max_type_fraction - expected_fraction

where ``expected_fraction = 1 / num_types`` (uniform distribution baseline).
The raw difference is then normalised to 0–1 by dividing by
``1 - expected_fraction``.

Usage::

    from iamai.stroke_type_tunneling import tunneling, tunneling_report

    t = tunneling(
        stroke_types=["garden", "garden", "garden", "metrics", "garden"],
        window=10,
    )
    print(t["index"])       # 0.7
    print(t["grade"])       # "tunneled"
    print(t["dominant"])    # "garden"

    print(tunneling_report(t))
    # "tunneling 0.70 (tunneled) — garden dominates 4/5 (80.0%)"
"""

from __future__ import annotations

from collections import Counter
from typing import Any, List, Optional, Sequence


# ---------------------------------------------------------------------------
# Grade boundaries
# ---------------------------------------------------------------------------

_GRADES = [
    (0.8, "locked"),
    (0.6, "tunneled"),
    (0.4, "narrowing"),
]
_DEFAULT_GRADE = "clear"


def _classify(index: float) -> str:
    for boundary, grade in _GRADES:
        if index >= boundary:
            return grade
    return _DEFAULT_GRADE


# ---------------------------------------------------------------------------
# Core computations
# ---------------------------------------------------------------------------

def type_fraction(stroke_types: Sequence[str], target: str) -> float:
    """Fraction of strokes matching *target* in the given sequence."""
    if not stroke_types:
        return 0.0
    count = sum(1 for t in stroke_types if t == target)
    return count / len(stroke_types)


def dominant_type(stroke_types: Sequence[str]) -> tuple[str, int, float]:
    """Return (type_name, count, fraction) for the most frequent type."""
    if not stroke_types:
        return ("", 0, 0.0)
    counts = Counter(stroke_types)
    top_type, top_count = counts.most_common(1)[0]
    return (top_type, top_count, top_count / len(stroke_types))


def tunneling_index(stroke_types: Sequence[str]) -> float:
    """Compute normalised tunneling index in [0, 1].

    Returns 0 when all types are evenly distributed, 1 when all strokes
    are the same type.  Returns 0.0 for empty input.
    """
    if not stroke_types:
        return 0.0
    unique_types = set(stroke_types)
    num_types = len(unique_types)
    if num_types <= 1:
        # Only one type present (or one stroke) — maximum tunneling
        return 1.0
    expected = 1.0 / num_types
    _, _, max_frac = dominant_type(stroke_types)
    raw = max_frac - expected
    # Normalise: max possible is (1 - expected) when one type has 100%
    normalised = raw / (1.0 - expected)
    return max(0.0, min(1.0, normalised))


def consecutive_run(stroke_types: Sequence[str]) -> int:
    """Length of the longest consecutive run of the same type."""
    if not stroke_types:
        return 0
    max_run = 1
    current_run = 1
    for i in range(1, len(stroke_types)):
        if stroke_types[i] == stroke_types[i - 1]:
            current_run += 1
            max_run = max(max_run, current_run)
        else:
            current_run = 1
    return max_run


def current_run_length(stroke_types: Sequence[str]) -> int:
    """Length of the trailing consecutive run (from the end)."""
    if not stroke_types:
        return 0
    last = stroke_types[-1]
    run = 0
    for t in reversed(stroke_types):
        if t == last:
            run += 1
        else:
            break
    return run


# ---------------------------------------------------------------------------
# Windowed analysis
# ---------------------------------------------------------------------------

def _take_window(stroke_types: Sequence[str], window: Optional[int]) -> list[str]:
    """Take the last *window* strokes, or all if window is None."""
    if window is None or window <= 0:
        return list(stroke_types)
    return list(stroke_types[-window:])


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def tunneling(
    stroke_types: Sequence[str],
    window: Optional[int] = None,
) -> dict[str, Any]:
    """Compute the full tunneling assessment.

    Parameters
    ----------
    stroke_types:
        Ordered list of stroke type labels.
    window:
        If set, analyse only the last *window* strokes.

    Returns
    -------
    dict with keys: index, grade, dominant, dominant_count, dominant_fraction,
    consecutive_run, current_run, sample_size, num_types.
    """
    sample = _take_window(stroke_types, window)
    idx = tunneling_index(sample)
    dom_type, dom_count, dom_frac = dominant_type(sample)
    return {
        "index": round(idx, 4),
        "grade": _classify(idx),
        "dominant": dom_type,
        "dominant_count": dom_count,
        "dominant_fraction": round(dom_frac, 4),
        "consecutive_run": consecutive_run(sample),
        "current_run": current_run_length(sample),
        "sample_size": len(sample),
        "num_types": len(set(sample)) if sample else 0,
    }


def tunneling_report(result: dict[str, Any]) -> str:
    """One-line human-readable summary."""
    idx = result["index"]
    grade = result["grade"]
    dom = result["dominant"]
    dom_count = result["dominant_count"]
    sample = result["sample_size"]
    frac_pct = result["dominant_fraction"] * 100
    return (
        f"tunneling {idx:.2f} ({grade}) — "
        f"{dom} dominates {dom_count}/{sample} ({frac_pct:.1f}%)"
    )


def tunneling_trend(
    stroke_types: Sequence[str],
    window: int = 20,
    step: int = 10,
) -> list[dict[str, Any]]:
    """Compute tunneling over sliding windows to detect trend direction.

    Returns a list of tunneling dicts, one per window position.
    Useful for determining whether tunneling is getting better or worse.
    """
    if len(stroke_types) < window:
        return [tunneling(stroke_types)]
    results = []
    for end in range(window, len(stroke_types) + 1, step):
        chunk = stroke_types[end - window : end]
        results.append(tunneling(chunk))
    return results


def trend_direction(trend: list[dict[str, Any]]) -> str:
    """Classify the trend of tunneling indices.

    Returns one of: 'improving', 'stable', 'worsening'.
    """
    if len(trend) < 2:
        return "stable"
    indices = [t["index"] for t in trend]
    first_half = indices[: len(indices) // 2]
    second_half = indices[len(indices) // 2 :]
    avg_first = sum(first_half) / len(first_half)
    avg_second = sum(second_half) / len(second_half)
    delta = avg_second - avg_first
    if delta > 0.1:
        return "worsening"
    elif delta < -0.1:
        return "improving"
    return "stable"
