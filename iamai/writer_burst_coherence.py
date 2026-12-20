#!/usr/bin/env python3
"""writer_burst_coherence — detect rapid writing bursts and score their coherence.

A healthy automated writer produces strokes at a steady cadence.  But
occasionally it *bursts*: several strokes land in quick succession, far
faster than the configured interval.  Bursts are not inherently bad —
they can signal productive exploration of a subtopic, or a rapid series
of corrective edits.  But they can also indicate a writer stuck in a
loop, regurgitating near-identical content, or thrashing between
unrelated ideas.

This module answers: **when a burst happens, is the content coherent?**

Design
------

1. **Burst detection** — A burst is a maximal run of consecutive strokes
   where every inter-stroke gap is below ``burst_threshold`` seconds
   (default: half the configured cadence).  Runs of fewer than
   ``min_burst_size`` strokes (default: 3) are ignored.

2. **Coherence scoring** — For each burst, we compute pairwise lexical
   similarity between consecutive stroke texts using Jaccard overlap on
   lowercased word tokens.  The burst coherence score is the mean of
   these pairwise similarities, ranging from 0.0 (no shared vocabulary)
   to 1.0 (identical word sets).

3. **Classification** — Based on the coherence score:

==============  =====================================================
label           meaning
==============  =====================================================
coherent        score >= 0.60 — burst stays on topic; productive
drifting        0.35 <= score < 0.60 — topic is shifting but related
fragmented      0.15 <= score < 0.35 — strokes jump between ideas
scattered       score < 0.15 — no lexical thread; likely thrashing
==============  =====================================================

4. **Burst report** — Summarises all detected bursts with their sizes,
   durations, coherence scores, and labels.

Zero dependencies.  stdlib only.

>>> strokes = [
...     {"text": "the cat sat on the mat", "ts": 0},
...     {"text": "the cat sat on the rug", "ts": 5},
...     {"text": "the cat lay on the rug", "ts": 10},
... ]
>>> bursts = detect_bursts(strokes, cadence_s=15, min_burst_size=3)
>>> len(bursts)
1
>>> score_burst_coherence(bursts[0]) >= 0.5
True
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence


# ---------------------------------------------------------------------------
# Tokenisation
# ---------------------------------------------------------------------------

_WORD_RE = re.compile(r"[a-z0-9']+")


def tokenize(text: str) -> set[str]:
    """Extract lowercased word tokens from text.

    Args:
        text: raw stroke text

    Returns:
        set of lowercase word tokens

    Examples:
        >>> sorted(tokenize("Hello, World! 123"))
        ['123', 'hello', 'world']
        >>> tokenize("")
        set()
        >>> tokenize("   ")
        set()
    """
    return set(_WORD_RE.findall(text.lower()))


# ---------------------------------------------------------------------------
# Jaccard similarity
# ---------------------------------------------------------------------------

def jaccard_similarity(a: set[str], b: set[str]) -> float:
    """Jaccard similarity between two token sets.

    Args:
        a: first token set
        b: second token set

    Returns:
        float in [0.0, 1.0]; 0.0 if both sets are empty

    Examples:
        >>> jaccard_similarity({"a", "b", "c"}, {"b", "c", "d"})
        0.5
        >>> jaccard_similarity({"a"}, {"a"})
        1.0
        >>> jaccard_similarity(set(), set())
        0.0
        >>> jaccard_similarity({"a"}, {"b"})
        0.0
    """
    if not a and not b:
        return 0.0
    intersection = len(a & b)
    union = len(a | b)
    return intersection / union if union > 0 else 0.0


# ---------------------------------------------------------------------------
# Burst detection
# ---------------------------------------------------------------------------

def _get_ts(stroke: dict) -> float:
    """Extract timestamp from a stroke dict."""
    ts = stroke.get("ts", stroke.get("timestamp", stroke.get("at", 0)))
    if hasattr(ts, "timestamp"):
        return ts.timestamp()
    return float(ts)


def _get_text(stroke: dict) -> str:
    """Extract text from a stroke dict."""
    return str(stroke.get("text", stroke.get("content", "")))


def detect_bursts(
    strokes: Sequence[dict],
    cadence_s: float = 15.0,
    burst_threshold_ratio: float = 0.5,
    min_burst_size: int = 3,
) -> list[dict[str, Any]]:
    """Detect writing bursts in a stroke sequence.

    A burst is a maximal run of consecutive strokes where every gap
    is below ``cadence_s * burst_threshold_ratio``.

    Args:
        strokes: ordered sequence of stroke dicts with 'text' and
            'ts'/'timestamp'/'at' fields
        cadence_s: expected inter-stroke interval in seconds
        burst_threshold_ratio: fraction of cadence below which a gap
            is considered "rapid" (default 0.5)
        min_burst_size: minimum strokes to qualify as a burst

    Returns:
        list of burst dicts, each with keys:
            strokes: list of the stroke dicts in the burst
            size: number of strokes
            start_ts: timestamp of first stroke
            end_ts: timestamp of last stroke
            duration_s: end_ts - start_ts
            gaps: list of inter-stroke gaps within the burst

    Examples:
        >>> s = [
        ...     {"text": "a", "ts": 0},
        ...     {"text": "b", "ts": 5},
        ...     {"text": "c", "ts": 10},
        ...     {"text": "d", "ts": 100},
        ... ]
        >>> b = detect_bursts(s, cadence_s=15, min_burst_size=3)
        >>> len(b)
        1
        >>> b[0]["size"]
        3
    """
    if len(strokes) < min_burst_size:
        return []

    threshold = cadence_s * burst_threshold_ratio
    bursts: list[dict[str, Any]] = []
    run_start = 0

    for i in range(1, len(strokes)):
        gap = _get_ts(strokes[i]) - _get_ts(strokes[i - 1])
        if gap >= threshold:
            # End of a potential run from run_start to i-1
            run_length = i - run_start
            if run_length >= min_burst_size:
                burst_strokes = list(strokes[run_start:i])
                gaps = [
                    _get_ts(burst_strokes[j + 1]) - _get_ts(burst_strokes[j])
                    for j in range(len(burst_strokes) - 1)
                ]
                bursts.append({
                    "strokes": burst_strokes,
                    "size": run_length,
                    "start_ts": _get_ts(burst_strokes[0]),
                    "end_ts": _get_ts(burst_strokes[-1]),
                    "duration_s": _get_ts(burst_strokes[-1]) - _get_ts(burst_strokes[0]),
                    "gaps": gaps,
                })
            run_start = i

    # Check trailing run
    run_length = len(strokes) - run_start
    if run_length >= min_burst_size:
        burst_strokes = list(strokes[run_start:])
        gaps = [
            _get_ts(burst_strokes[j + 1]) - _get_ts(burst_strokes[j])
            for j in range(len(burst_strokes) - 1)
        ]
        bursts.append({
            "strokes": burst_strokes,
            "size": run_length,
            "start_ts": _get_ts(burst_strokes[0]),
            "end_ts": _get_ts(burst_strokes[-1]),
            "duration_s": _get_ts(burst_strokes[-1]) - _get_ts(burst_strokes[0]),
            "gaps": gaps,
        })

    return bursts


# ---------------------------------------------------------------------------
# Coherence scoring
# ---------------------------------------------------------------------------

def score_burst_coherence(burst: dict[str, Any]) -> float:
    """Score the lexical coherence of a burst.

    Computes the mean pairwise Jaccard similarity of consecutive
    stroke token sets within the burst.

    Args:
        burst: a burst dict as returned by detect_bursts

    Returns:
        float in [0.0, 1.0]; higher means more coherent

    Examples:
        >>> b = {"strokes": [
        ...     {"text": "the cat sat on the mat", "ts": 0},
        ...     {"text": "the cat sat on the rug", "ts": 5},
        ...     {"text": "the cat lay on the rug", "ts": 10},
        ... ]}
        >>> 0.5 <= score_burst_coherence(b) <= 1.0
        True
    """
    texts = [_get_text(s) for s in burst["strokes"]]
    token_sets = [tokenize(t) for t in texts]

    if len(token_sets) < 2:
        return 1.0

    similarities = []
    for i in range(len(token_sets) - 1):
        sim = jaccard_similarity(token_sets[i], token_sets[i + 1])
        similarities.append(sim)

    return sum(similarities) / len(similarities)


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

def classify_coherence(score: float) -> str:
    """Classify a coherence score into a label.

    Args:
        score: coherence score in [0.0, 1.0]

    Returns:
        One of: "coherent", "drifting", "fragmented", "scattered"

    Examples:
        >>> classify_coherence(0.8)
        'coherent'
        >>> classify_coherence(0.45)
        'drifting'
        >>> classify_coherence(0.25)
        'fragmented'
        >>> classify_coherence(0.05)
        'scattered'
    """
    if score < 0:
        score = 0.0
    if score >= 0.60:
        return "coherent"
    if score >= 0.35:
        return "drifting"
    if score >= 0.15:
        return "fragmented"
    return "scattered"


# ---------------------------------------------------------------------------
# Full report
# ---------------------------------------------------------------------------

def burst_coherence_report(
    strokes: Sequence[dict],
    cadence_s: float = 15.0,
    burst_threshold_ratio: float = 0.5,
    min_burst_size: int = 3,
) -> dict[str, Any]:
    """Full burst coherence analysis.

    Args:
        strokes: ordered stroke sequence
        cadence_s: expected inter-stroke interval
        burst_threshold_ratio: rapid-gap threshold as fraction of cadence
        min_burst_size: minimum strokes to form a burst

    Returns:
        dict with keys:
            burst_count: number of bursts detected
            total_burst_strokes: sum of strokes across all bursts
            bursts: list of per-burst dicts (size, duration_s,
                coherence_score, label)
            overall_coherence: mean coherence across all bursts
                (1.0 if no bursts)
            overall_label: classification of overall coherence

    Examples:
        >>> s = [
        ...     {"text": "alpha beta gamma", "ts": 0},
        ...     {"text": "alpha beta delta", "ts": 3},
        ...     {"text": "alpha gamma delta", "ts": 6},
        ...     {"text": "something else entirely", "ts": 100},
        ... ]
        >>> r = burst_coherence_report(s, cadence_s=15, min_burst_size=3)
        >>> r["burst_count"]
        1
    """
    bursts = detect_bursts(
        strokes,
        cadence_s=cadence_s,
        burst_threshold_ratio=burst_threshold_ratio,
        min_burst_size=min_burst_size,
    )

    if not bursts:
        return {
            "burst_count": 0,
            "total_burst_strokes": 0,
            "bursts": [],
            "overall_coherence": 1.0,
            "overall_label": "coherent",
        }

    scored = []
    for b in bursts:
        cs = score_burst_coherence(b)
        scored.append({
            "size": b["size"],
            "duration_s": round(b["duration_s"], 3),
            "coherence_score": round(cs, 4),
            "label": classify_coherence(cs),
        })

    overall = sum(s["coherence_score"] for s in scored) / len(scored)
    total_strokes = sum(s["size"] for s in scored)

    return {
        "burst_count": len(scored),
        "total_burst_strokes": total_strokes,
        "bursts": scored,
        "overall_coherence": round(overall, 4),
        "overall_label": classify_coherence(overall),
    }


# ---------------------------------------------------------------------------
# One-line summary
# ---------------------------------------------------------------------------

def burst_summary(
    strokes: Sequence[dict],
    cadence_s: float = 15.0,
) -> str:
    """One-line human-readable burst coherence summary.

    Examples:
        >>> burst_summary([], cadence_s=15)
        'no bursts detected'
    """
    r = burst_coherence_report(strokes, cadence_s=cadence_s)
    if r["burst_count"] == 0:
        return "no bursts detected"
    return (
        f"{r['burst_count']} burst(s), "
        f"{r['total_burst_strokes']} strokes total, "
        f"coherence {r['overall_coherence']:.2f} ({r['overall_label']})"
    )
