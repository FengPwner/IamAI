"""stroke_rhythm_signature — capture the timing fingerprint of a writer session.

A long-running automated writer leaves behind a trail of timestamps.
The *intervals* between those timestamps form a rhythm, and that rhythm
carries information about the writer's health, focus, and operating mode.

This module extracts a compact rhythm signature from a sequence of
stroke timestamps and classifies the overall pattern.

Design
------

1. **Interval extraction** — Convert a list of timestamps (ISO-8601
   strings or Unix epoch floats) into a list of inter-stroke intervals
   in seconds.

2. **Rhythm classification** — Compute the coefficient of variation (CV)
   and the autocorrelation at lag 1 to classify the rhythm into one of
   six patterns:

   ===============  =================================================
   label            meaning
   ===============  =================================================
   metronomic       CV < 0.2 — highly regular, clock-like pacing
   steady           CV < 0.5, |autocorr| < 0.3 — consistent with
                    natural variation
   bursty           CV >= 0.5, positive autocorrelation >= 0.3 —
                    clusters of fast strokes separated by pauses
   accelerating     Spearman correlation between index and interval
                    is significantly negative — intervals shrinking
   decelerating     Spearman correlation between index and interval
                    is significantly positive — intervals growing
   irregular        CV >= 0.5, no significant trend or autocorrelation
   ===============  =================================================

3. **Rhythm signature hash** — A deterministic short string that
   encodes the classification, interval quartiles, and stroke count
   so that two sessions can be compared at a glance.

4. **Rhythm transition detection** — Split intervals into windows
   and detect when the classification changes between consecutive
   windows, pinpointing where the writer shifted gears.

5. **Session comparison** — Compare two rhythm signatures and return
   a similarity score between 0.0 (completely different rhythms) and
   1.0 (identical rhythm profiles).

Public API
----------

- ``extract_intervals(timestamps)`` — list of intervals in seconds
- ``classify_rhythm(intervals)`` — rhythm label string
- ``rhythm_signature(intervals)`` — compact dict with classification,
  quartiles, stroke count, and hash
- ``detect_transitions(intervals, window_size)`` — list of transition
  points where rhythm classification changed
- ``compare_signatures(sig_a, sig_b)`` — similarity score 0.0–1.0
"""

from __future__ import annotations

import hashlib
import math
import statistics
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union


# ---------------------------------------------------------------------------
# Interval extraction
# ---------------------------------------------------------------------------

def _parse_timestamp(ts: Union[str, int, float]) -> float:
    """Convert a timestamp to Unix epoch seconds."""
    if isinstance(ts, (int, float)):
        return float(ts)
    if isinstance(ts, str):
        # Try ISO-8601
        for fmt in (
            "%Y-%m-%dT%H:%M:%S%z",
            "%Y-%m-%dT%H:%M:%S.%f%z",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%dT%H:%M:%S.%f",
            "%Y-%m-%d %H:%M:%S%z",
            "%Y-%m-%d %H:%M:%S",
        ):
            try:
                dt = datetime.strptime(ts, fmt)
                return dt.timestamp()
            except ValueError:
                continue
        # Fallback: try float conversion
        try:
            return float(ts)
        except ValueError:
            raise ValueError(f"Cannot parse timestamp: {ts!r}")
    raise TypeError(f"Unsupported timestamp type: {type(ts)}")


def extract_intervals(timestamps: Sequence[Union[str, int, float]]) -> List[float]:
    """Return a list of inter-stroke intervals in seconds.

    Requires at least 2 timestamps; returns an empty list for fewer.
    """
    if len(timestamps) < 2:
        return []
    epochs = [_parse_timestamp(ts) for ts in timestamps]
    return [epochs[i + 1] - epochs[i] for i in range(len(epochs) - 1)]


# ---------------------------------------------------------------------------
# Statistical helpers
# ---------------------------------------------------------------------------

def _coefficient_of_variation(values: Sequence[float]) -> float:
    """CV = std / mean.  Returns 0.0 when mean is zero."""
    if len(values) < 2:
        return 0.0
    mean = statistics.mean(values)
    if mean == 0:
        return 0.0
    return statistics.stdev(values) / abs(mean)


def _autocorrelation_lag1(values: Sequence[float]) -> float:
    """Lag-1 autocorrelation coefficient."""
    n = len(values)
    if n < 3:
        return 0.0
    mean = statistics.mean(values)
    var = sum((x - mean) ** 2 for x in values)
    if var == 0:
        return 0.0
    cov = sum((values[i] - mean) * (values[i + 1] - mean) for i in range(n - 1))
    return cov / var


def _spearman_rank_correlation(x: Sequence[float], y: Sequence[float]) -> float:
    """Spearman rank correlation between two sequences of equal length."""
    n = len(x)
    if n < 3:
        return 0.0

    def _rank(seq: Sequence[float]) -> List[float]:
        indexed = sorted(enumerate(seq), key=lambda p: p[1])
        ranks = [0.0] * n
        for rank, (idx, _) in enumerate(indexed, 1):
            ranks[idx] = float(rank)
        return ranks

    rx = _rank(list(x))
    ry = _rank(list(y))

    mean_rx = statistics.mean(rx)
    mean_ry = statistics.mean(ry)

    num = sum((rx[i] - mean_rx) * (ry[i] - mean_ry) for i in range(n))
    den_x = math.sqrt(sum((rx[i] - mean_rx) ** 2 for i in range(n)))
    den_y = math.sqrt(sum((ry[i] - mean_ry) ** 2 for i in range(n)))

    if den_x == 0 or den_y == 0:
        return 0.0
    return num / (den_x * den_y)


# ---------------------------------------------------------------------------
# Rhythm classification
# ---------------------------------------------------------------------------

def classify_rhythm(intervals: Sequence[float]) -> str:
    """Classify the rhythm pattern of a sequence of intervals.

    Returns one of: metronomic, steady, bursty, accelerating,
    decelerating, irregular.
    """
    if len(intervals) < 3:
        return "metronomic" if len(intervals) == 1 else "irregular"

    cv = _coefficient_of_variation(intervals)

    # Metronomic: very regular pacing, regardless of anything else.
    if cv < 0.2:
        return "metronomic"

    # Strong monotonic trend → accelerating or decelerating.
    # The |trend| > 0.7 threshold separates clearly monotonic sequences
    # from merely noisy ones that happen to have a non-zero Spearman
    # rank correlation (e.g. periodic high-low patterns).
    indices = list(range(len(intervals)))
    trend = _spearman_rank_correlation(indices, list(intervals))
    if trend < -0.7:
        return "accelerating"
    if trend > 0.7:
        return "decelerating"

    autocorr = _autocorrelation_lag1(intervals)

    # Bursty: high variation with structured autocorrelation (positive
    # or negative — periodic high-low patterns are also bursty).
    if cv >= 0.5 and abs(autocorr) >= 0.25:
        return "bursty"

    if cv < 0.5 and abs(autocorr) < 0.25:
        return "steady"

    return "irregular"


# ---------------------------------------------------------------------------
# Rhythm signature
# ---------------------------------------------------------------------------

def rhythm_signature(intervals: Sequence[float]) -> Dict[str, Any]:
    """Compute a compact rhythm signature for a session.

    Returns a dict with:
    - classification: rhythm label
    - stroke_count: number of strokes (intervals + 1)
    - mean_interval: mean interval in seconds
    - median_interval: median interval
    - q1, q3: first and third quartiles
    - cv: coefficient of variation
    - autocorrelation: lag-1 autocorrelation
    - trend: Spearman rank correlation of index vs interval
    - hash: short deterministic hex string for quick comparison
    """
    if not intervals:
        return {
            "classification": "irregular",
            "stroke_count": 0,
            "mean_interval": 0.0,
            "median_interval": 0.0,
            "q1": 0.0,
            "q3": 0.0,
            "cv": 0.0,
            "autocorrelation": 0.0,
            "trend": 0.0,
            "hash": "0" * 8,
        }

    sorted_ivs = sorted(intervals)
    n = len(sorted_ivs)
    q1 = sorted_ivs[n // 4] if n >= 4 else sorted_ivs[0]
    q3 = sorted_ivs[(3 * n) // 4] if n >= 4 else sorted_ivs[-1]

    cv = _coefficient_of_variation(intervals)
    autocorr = _autocorrelation_lag1(intervals)
    indices = list(range(len(intervals)))
    trend = _spearman_rank_correlation(indices, list(intervals))

    classification = classify_rhythm(intervals)

    # Build a deterministic hash from the key features
    hash_input = (
        f"{classification}:{n}:"
        f"{statistics.mean(intervals):.2f}:"
        f"{statistics.median(intervals):.2f}:"
        f"{q1:.2f}:{q3:.2f}:"
        f"{cv:.4f}:{autocorr:.4f}:{trend:.4f}"
    )
    sig_hash = hashlib.sha256(hash_input.encode()).hexdigest()[:8]

    return {
        "classification": classification,
        "stroke_count": n + 1,
        "mean_interval": round(statistics.mean(intervals), 2),
        "median_interval": round(statistics.median(intervals), 2),
        "q1": round(q1, 2),
        "q3": round(q3, 2),
        "cv": round(cv, 4),
        "autocorrelation": round(autocorr, 4),
        "trend": round(trend, 4),
        "hash": sig_hash,
    }


# ---------------------------------------------------------------------------
# Transition detection
# ---------------------------------------------------------------------------

def detect_transitions(
    intervals: Sequence[float],
    window_size: int = 10,
) -> List[Dict[str, Any]]:
    """Detect points where the rhythm classification changes.

    Splits the interval sequence into consecutive windows of
    ``window_size`` and classifies each.  A transition is recorded
    whenever consecutive windows have different labels.

    Returns a list of dicts with:
    - index: the interval index where the new window starts
    - from_rhythm: previous classification
    - to_rhythm: new classification
    """
    if len(intervals) < window_size * 2:
        return []

    transitions: List[Dict[str, Any]] = []
    prev_label: Optional[str] = None

    for start in range(0, len(intervals) - window_size + 1, window_size):
        window = intervals[start : start + window_size]
        label = classify_rhythm(window)
        if prev_label is not None and label != prev_label:
            transitions.append({
                "index": start,
                "from_rhythm": prev_label,
                "to_rhythm": label,
            })
        prev_label = label

    return transitions


# ---------------------------------------------------------------------------
# Signature comparison
# ---------------------------------------------------------------------------

def compare_signatures(
    sig_a: Dict[str, Any],
    sig_b: Dict[str, Any],
) -> float:
    """Compare two rhythm signatures and return a similarity score.

    The score is a weighted combination of:
    - Classification match (0 or 1): weight 0.3
    - CV similarity (1 - |cv_a - cv_b| / max(cv_a, cv_b, 1)): weight 0.2
    - Autocorrelation similarity: weight 0.2
    - Trend similarity: weight 0.15
    - Mean interval similarity (log-space): weight 0.15

    Returns a float between 0.0 and 1.0.
    """
    # Classification match
    class_score = 1.0 if sig_a.get("classification") == sig_b.get("classification") else 0.0

    # CV similarity
    cv_a = sig_a.get("cv", 0.0)
    cv_b = sig_b.get("cv", 0.0)
    max_cv = max(cv_a, cv_b, 1.0)
    cv_score = max(0.0, 1.0 - abs(cv_a - cv_b) / max_cv)

    # Autocorrelation similarity
    ac_a = sig_a.get("autocorrelation", 0.0)
    ac_b = sig_b.get("autocorrelation", 0.0)
    ac_score = max(0.0, 1.0 - abs(ac_a - ac_b) / 2.0)  # range is [-1, 1]

    # Trend similarity
    tr_a = sig_a.get("trend", 0.0)
    tr_b = sig_b.get("trend", 0.0)
    tr_score = max(0.0, 1.0 - abs(tr_a - tr_b) / 2.0)

    # Mean interval similarity in log-space
    mean_a = sig_a.get("mean_interval", 0.0)
    mean_b = sig_b.get("mean_interval", 0.0)
    if mean_a > 0 and mean_b > 0:
        log_diff = abs(math.log(mean_a) - math.log(mean_b))
        mean_score = max(0.0, 1.0 - log_diff / 5.0)  # cap at 5 log-units
    elif mean_a == 0 and mean_b == 0:
        mean_score = 1.0
    else:
        mean_score = 0.0

    total = (
        0.30 * class_score
        + 0.20 * cv_score
        + 0.20 * ac_score
        + 0.15 * tr_score
        + 0.15 * mean_score
    )
    return round(total, 4)
