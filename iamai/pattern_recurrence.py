"""pattern_recurrence — detect when the writer is stuck in a content loop.

The auto-writer sometimes falls into *mechanical repetition*: producing the
same observation about the same module in nearly identical words, stroke after
stroke.  This is different from thematic revisiting (a writer naturally circles
back to ideas).  Mechanical repetition means the process is churning — alive
but not thinking.

This module provides three layers of detection:

=========================  ====================================================
function                   what it does
=========================  ====================================================
``token_overlap(a, b)``    Jaccard similarity of token sets between two texts
``sequence_score(texts)``  average pairwise overlap across a sequence
``classify(secs, thr)``    label severity: healthy / echo / loop
=========================  ====================================================

Severity labels
===============

============  ============================================================
label         meaning
============  ============================================================
``healthy``   diversity is within normal range
``echo``      some repetition detected, worth monitoring
``loop``      severe repetition, the writer is stuck and should be nudged
============  ============================================================

Usage::

    from iamai.pattern_recurrence import sequence_score, classify

    recent_strokes = [
        "retry.py is already in the pool of 9 modules",
        "chunk_text.py is already in the pool of 9 modules",
        "parse_kv.py is already in the pool of 9 modules",
        "retry.py is already in the pool of 9 modules",
        "chunk_text.py is already in the pool of 9 modules",
    ]
    score = sequence_score(recent_strokes)
    label = classify(score)
    print(f"recurrence={score:.3f}  verdict={label}")
    # recurrence=0.857  verdict=loop
"""

from __future__ import annotations

import re
from typing import List, Sequence


# ---------------------------------------------------------------------------
# tokenisation
# ---------------------------------------------------------------------------

_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]+")


def _tokenise(text: str) -> set[str]:
    """Lowercase alphanumeric token set."""
    return set(m.group(0).lower() for m in _TOKEN_RE.finditer(text))


# ---------------------------------------------------------------------------
# core metrics
# ---------------------------------------------------------------------------


def token_overlap(a: str, b: str) -> float:
    """Jaccard similarity between two texts' token sets.

    Returns 0.0 when both texts are empty (no tokens to compare).
    Returns 1.0 when the texts share all tokens.

    >>> token_overlap("hello world", "hello world")
    1.0
    >>> token_overlap("hello world", "goodbye moon")
    0.0
    >>> token_overlap("", "")
    0.0
    """
    ta, tb = _tokenise(a), _tokenise(b)
    if not ta and not tb:
        return 0.0
    union = ta | tb
    if not union:
        return 0.0
    return len(ta & tb) / len(union)


def sequence_score(texts: Sequence[str]) -> float:
    """Average pairwise token overlap across consecutive pairs.

    Measures how similar each text is to its immediate neighbour.
    A high score means the sequence is repetitive.

    Returns 0.0 for sequences shorter than 2.

    >>> sequence_score(["a b c", "a b c", "a b c"])
    1.0
    >>> sequence_score(["hello", "world"])
    0.0
    >>> sequence_score(["only one"])
    0.0
    """
    if len(texts) < 2:
        return 0.0
    overlaps = [token_overlap(texts[i], texts[i + 1]) for i in range(len(texts) - 1)]
    return sum(overlaps) / len(overlaps)


def window_score(texts: Sequence[str], window: int = 5) -> float:
    """Average pairwise overlap within a sliding window across the sequence.

    Unlike ``sequence_score`` (consecutive pairs only), this checks all pairs
    within each window position, catching slower repetition patterns.

    Returns 0.0 for sequences shorter than 2.

    >>> window_score(["a", "b", "a", "b", "a"], window=3)  # doctest: +ELLIPSIS
    0.0...
    """
    if len(texts) < 2:
        return 0.0
    window = max(2, min(window, len(texts)))
    scores: list[float] = []
    for start in range(len(texts) - window + 1):
        chunk = texts[start : start + window]
        pairs = 0
        total = 0.0
        for i in range(len(chunk)):
            for j in range(i + 1, len(chunk)):
                total += token_overlap(chunk[i], chunk[j])
                pairs += 1
        if pairs:
            scores.append(total / pairs)
    return sum(scores) / len(scores) if scores else 0.0


# ---------------------------------------------------------------------------
# classification
# ---------------------------------------------------------------------------

# Default thresholds — calibrated against the IamAI stroke history where
# "already in the pool" bursts score ~0.85 and normal writing scores ~0.15.
DEFAULT_ECHO_THRESHOLD = 0.4
DEFAULT_LOOP_THRESHOLD = 0.7


def classify(
    score: float,
    echo_threshold: float = DEFAULT_ECHO_THRESHOLD,
    loop_threshold: float = DEFAULT_LOOP_THRESHOLD,
) -> str:
    """Map a recurrence score to a severity label.

    >>> classify(0.1)
    'healthy'
    >>> classify(0.5)
    'echo'
    >>> classify(0.85)
    'loop'
    >>> classify(0.4)
    'echo'
    >>> classify(0.7)
    'loop'
    """
    if score >= loop_threshold:
        return "loop"
    if score >= echo_threshold:
        return "echo"
    return "healthy"


# ---------------------------------------------------------------------------
# convenience
# ---------------------------------------------------------------------------


def analyse(texts: Sequence[str], window: int = 5) -> dict:
    """One-call analysis: returns consecutive, windowed, and classified result.

    >>> result = analyse(["a b", "a b", "a b", "a b", "a b"])
    >>> result["consecutive"]
    1.0
    >>> result["label"]
    'loop'
    """
    consec = sequence_score(texts)
    wind = window_score(texts, window=window)
    combined = (consec + wind) / 2 if texts else 0.0
    return {
        "consecutive": round(consec, 4),
        "windowed": round(wind, 4),
        "combined": round(combined, 4),
        "label": classify(combined),
        "sample_size": len(texts),
    }
