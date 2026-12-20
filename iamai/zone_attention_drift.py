#!/usr/bin/env python3
"""zone_attention_drift — track how the repo's attention shifts across areas.

An automated writing system that runs for long periods can develop
unhealthy attention patterns: *tunnel vision* (obsessively modifying
one directory while ignoring everything else), *thrashing* (bouncing
chaotically between areas every commit), or *balanced rotation*
(healthy distribution across multiple zones over time).

This module quantifies **zone attention** — the distribution of file
changes across top-level directories in a sequence of commits — and
detects attention drift patterns by comparing consecutive windows.

Design
------

1. **Zone extraction** — Each file path is mapped to its top-level
   directory (its "zone").  Files at the repository root (no ``/``
   in the path) are grouped under a special zone label ``"."``.

2. **Attention vector** — For a window of commits, the attention
   vector records the fraction of all changed files that fall in
   each zone.  This is a probability distribution that sums to 1.

3. **Drift measurement** — Consecutive attention vectors are compared
   using total variation distance (half the L1 norm of the
   difference).  Values range from 0.0 (identical distributions)
   to 1.0 (completely disjoint distributions).

4. **Drift classification** —

   ============  ====================================================
   label          meaning
   ============  ====================================================
   stable         drift < 0.15 — same areas, possible stagnation
   rotating       drift 0.15–0.45 — healthy zone cycling
   oscillating    drift > 0.45 — chaotic bouncing between areas
   ============  ====================================================

5. **Tunnel vision detection** — If the top zone in a window holds
   more than 70 % of all file changes, that window is flagged as
   tunnel-visioned on that zone.

6. **Full report** — Combines window-by-window attention vectors,
   pairwise drift values, drift pattern classification, tunnel
   vision episodes, and summary statistics.

Public API
----------

- ``zone_from_path(path)`` — extract zone label from a file path
- ``attention_vector(commit_files, zones)`` — build attention distribution
- ``classify_attention(vec)`` — label attention concentration
- ``attention_drift(vec_a, vec_b)`` — total variation distance
- ``classify_drift(distance)`` — label a drift value
- ``drift_pattern(distances)`` — classify overall drift behaviour
- ``attention_report(commit_sequence, window_size)`` — full report dict
"""

from __future__ import annotations

import statistics
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Zone extraction
# ---------------------------------------------------------------------------

def zone_from_path(path: str) -> str:
    """Return the zone (top-level directory) of *path*.

    Files at the repository root (no ``/`` separator) return ``"."``.

    Examples
    --------
    >>> zone_from_path("src/main.py")
    'src'
    >>> zone_from_path("README.md")
    '.'
    >>> zone_from_path("tests/unit/test_foo.py")
    'tests'
    """
    parts = path.replace("\\", "/").split("/")
    if len(parts) == 1:
        return "."
    return parts[0]


# ---------------------------------------------------------------------------
# Attention vector
# ---------------------------------------------------------------------------

def attention_vector(
    commit_files: Sequence[str],
    zones: Optional[Sequence[str]] = None,
) -> Dict[str, float]:
    """Compute the zone attention distribution for *commit_files*.

    Parameters
    ----------
    commit_files:
        Flat sequence of file paths from one or more commits.
    zones:
        Explicit zone list.  If *None*, zones are derived from
        the paths themselves.

    Returns
    -------
    dict
        ``{zone: fraction}`` summing to 1.0.  Returns ``{}`` when
        *commit_files* is empty.

    Examples
    --------
    >>> attention_vector(["src/a.py", "src/b.py", "tests/t.py"])
    {'src': 0.6667, 'tests': 0.3333}
    """
    if not commit_files:
        return {}

    zone_counts: Counter = Counter()
    for f in commit_files:
        zone_counts[zone_from_path(f)] += 1

    if zones is not None:
        for z in zones:
            zone_counts.setdefault(z, 0)

    total = sum(zone_counts.values())
    if total == 0:
        return {}

    return {z: round(c / total, 4) for z, c in sorted(zone_counts.items())}


# ---------------------------------------------------------------------------
# Attention classification
# ---------------------------------------------------------------------------

def classify_attention(vec: Dict[str, float]) -> str:
    """Classify the concentration of an attention vector.

    Labels
    ------
    tunnel_vision : max share > 0.70
    focused       : max share 0.50–0.70
    balanced      : max share 0.30–0.50
    dispersed     : max share < 0.30

    Returns ``"empty"`` for empty vectors.
    """
    if not vec:
        return "empty"
    max_share = max(vec.values())
    if max_share > 0.70:
        return "tunnel_vision"
    if max_share >= 0.50:
        return "focused"
    if max_share >= 0.30:
        return "balanced"
    return "dispersed"


# ---------------------------------------------------------------------------
# Drift measurement
# ---------------------------------------------------------------------------

def attention_drift(
    vec_a: Dict[str, float],
    vec_b: Dict[str, float],
) -> float:
    """Total variation distance between two attention vectors.

    Returns a value in ``[0.0, 1.0]``.  Returns 0.0 when both
    vectors are empty.

    Examples
    --------
    >>> attention_drift({"src": 1.0}, {"tests": 1.0})
    1.0
    >>> attention_drift({"src": 0.5, "tests": 0.5}, {"src": 0.5, "tests": 0.5})
    0.0
    """
    all_zones = set(vec_a.keys()) | set(vec_b.keys())
    if not all_zones:
        return 0.0
    diff = sum(abs(vec_a.get(z, 0.0) - vec_b.get(z, 0.0)) for z in all_zones)
    return round(diff / 2.0, 4)


def classify_drift(distance: float) -> str:
    """Classify a single drift distance value.

    ============  ====================================
    label          range
    ============  ====================================
    stable         distance < 0.15
    rotating       0.15 <= distance <= 0.45
    oscillating    distance > 0.45
    ============  ====================================
    """
    if distance < 0.15:
        return "stable"
    if distance <= 0.45:
        return "rotating"
    return "oscillating"


# ---------------------------------------------------------------------------
# Drift pattern (sequence-level)
# ---------------------------------------------------------------------------

def drift_pattern(distances: Sequence[float]) -> Dict[str, Any]:
    """Classify the overall drift behaviour from a distance sequence.

    Returns a dict with:
    - ``label`` — dominant behaviour (stable / rotating / oscillating)
    - ``counts`` — ``{stable: n, rotating: n, oscillating: n}``
    - ``dominant_ratio`` — fraction of the dominant class
    - ``mean`` / ``median`` / ``stdev`` — summary statistics
    """
    if not distances:
        return {"label": "no_data", "counts": {}, "dominant_ratio": 0.0}

    labels = [classify_drift(d) for d in distances]
    counts = Counter(labels)
    dominant_label = counts.most_common(1)[0][0]
    dominant_ratio = round(counts[dominant_label] / len(labels), 4)

    result: Dict[str, Any] = {
        "label": dominant_label,
        "counts": dict(counts),
        "dominant_ratio": dominant_ratio,
    }

    result["mean"] = round(statistics.mean(distances), 4)
    result["median"] = round(statistics.median(distances), 4)
    if len(distances) >= 2:
        result["stdev"] = round(statistics.stdev(distances), 4)
    else:
        result["stdev"] = 0.0

    return result


# ---------------------------------------------------------------------------
# Window helpers
# ---------------------------------------------------------------------------

def _chunked(sequence: Sequence, size: int) -> List[list]:
    """Split *sequence* into chunks of *size* (last chunk may be smaller)."""
    return [list(sequence[i : i + size]) for i in range(0, len(sequence), size)]


# ---------------------------------------------------------------------------
# Full report
# ---------------------------------------------------------------------------

def attention_report(
    commit_sequence: Sequence[Sequence[str]],
    window_size: int = 5,
) -> Dict[str, Any]:
    """Produce a full zone attention drift report.

    Parameters
    ----------
    commit_sequence:
        Ordered list of commits; each commit is a list of file paths.
    window_size:
        Number of commits per analysis window (default 5).

    Returns
    -------
    dict
        ``windows``     — list of attention vectors per window
        ``classifications`` — attention label per window
        ``drifts``      — pairwise distances between consecutive windows
        ``drift_labels`` — classified drift per pair
        ``pattern``     — overall drift pattern summary
        ``tunnel_vision_zones`` — zones flagged as tunnel-visioned
        ``tunnel_vision_count`` — number of tunnel-vision windows
        ``total_windows`` — total number of analysis windows
        ``total_commits`` — total number of commits analysed
    """
    if not commit_sequence:
        return {
            "windows": [],
            "classifications": [],
            "drifts": [],
            "drift_labels": [],
            "pattern": {"label": "no_data", "counts": {}, "dominant_ratio": 0.0},
            "tunnel_vision_zones": [],
            "tunnel_vision_count": 0,
            "total_windows": 0,
            "total_commits": 0,
        }

    # Flatten commits into windows
    windows_raw = _chunked(list(commit_sequence), window_size)

    # Build per-window attention vectors (flatten all files in window)
    window_vecs: List[Dict[str, float]] = []
    for window_commits in windows_raw:
        all_files: List[str] = []
        for commit_files in window_commits:
            all_files.extend(commit_files)
        window_vecs.append(attention_vector(all_files))

    # Classify each window
    classifications = [classify_attention(v) for v in window_vecs]

    # Pairwise drift between consecutive windows
    drifts: List[float] = []
    drift_labels: List[str] = []
    for i in range(1, len(window_vecs)):
        d = attention_drift(window_vecs[i - 1], window_vecs[i])
        drifts.append(d)
        drift_labels.append(classify_drift(d))

    # Overall pattern
    pattern = drift_pattern(drifts)

    # Tunnel vision summary
    tunnel_zones: List[Dict[str, Any]] = []
    for i, (vec, cls) in enumerate(zip(window_vecs, classifications)):
        if cls == "tunnel_vision":
            top_zone = max(vec, key=lambda z: vec[z])
            tunnel_zones.append({"window_index": i, "zone": top_zone, "share": vec[top_zone]})

    return {
        "windows": window_vecs,
        "classifications": classifications,
        "drifts": drifts,
        "drift_labels": drift_labels,
        "pattern": pattern,
        "tunnel_vision_zones": tunnel_zones,
        "tunnel_vision_count": len(tunnel_zones),
        "total_windows": len(window_vecs),
        "total_commits": sum(len(w) for w in windows_raw),
    }
