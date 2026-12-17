"""stroke_topic_loop_detector — detect when the writer is stuck in a topic loop.

A healthy writer explores diverse topics over time.  When the same
module names, keywords, or phrases dominate consecutive strokes, the
writer has entered a **topic loop** — producing text that looks
productive but covers no new ground.

Typical causes:

- Prompt template re-feeds the same context without advancing.
- State file lists a small pool of "recent modules" and the writer
  picks from them round-robin.
- The writer logs a rejection ("nothing new to add") but keeps
  retrying the same candidates.

Severity grades:

===========  ===================================================
grade        meaning
===========  ===================================================
diverse      loop score < 0.30 — good topic variety
narrowing    ≥ 0.30 — a few topics dominate
looping      ≥ 0.55 — systematic repetition
stuck        ≥ 0.75 — nearly all strokes repeat the same tokens
===========  ===================================================

The loop score is computed as::

    loop_score = top_k_share(window)

where *top_k_share* is the fraction of strokes in the window that
mention at least one of the top-k most-frequent tokens (k = 3 by
default).  A score of 1.0 means every stroke in the window talks
about one of three topics.

Usage::

    from iamai.stroke_topic_loop_detector import (
        detect, loop_score, loop_grade, loop_report, loop_trend,
    )

    strokes = load_strokes("data/strokes.jsonl")
    result  = detect(strokes, window=60, top_k=3)
    print(result["grade"])   # "looping"
    print(result["score"])   # 0.62
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence


# ── token extraction ─────────────────────────────────────────────────

_WORD_RE = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]{2,}")

_STOPWORDS = frozenset({
    "the", "and", "for", "that", "this", "with", "from", "are",
    "was", "were", "been", "have", "has", "had", "not", "but",
    "can", "will", "all", "its", "into", "than", "then", "them",
    "these", "those", "some", "such", "each", "which", "their",
    "would", "could", "should", "about", "what", "when", "where",
    "how", "who", "why", "may", "might", "shall", "must",
    "add", "nothing", "new", "pool", "modules", "already",
})


def extract_tokens(text: str) -> List[str]:
    """Return lowercased identifier-like tokens, excluding stopwords."""
    return [
        t.lower()
        for t in _WORD_RE.findall(text)
        if t.lower() not in _STOPWORDS and len(t) > 3
    ]


# ── core metrics ─────────────────────────────────────────────────────

def token_frequencies(
    strokes: Sequence[Dict[str, Any]],
    text_key: str = "text",
) -> Counter:
    """Count token frequencies across all strokes."""
    counter: Counter = Counter()
    for s in strokes:
        text = s.get(text_key, "")
        counter.update(extract_tokens(text))
    return counter


def top_k_tokens(
    freq: Counter,
    k: int = 3,
) -> List[str]:
    """Return the k most frequent tokens."""
    return [tok for tok, _ in freq.most_common(k)]


def strokes_matching_tokens(
    strokes: Sequence[Dict[str, Any]],
    tokens: Sequence[str],
    text_key: str = "text",
) -> int:
    """Count strokes whose text contains at least one of *tokens*."""
    if not tokens:
        return 0
    count = 0
    for s in strokes:
        text = s.get(text_key, "").lower()
        if any(tok in text for tok in tokens):
            count += 1
    return count


def loop_score(
    strokes: Sequence[Dict[str, Any]],
    window: int = 60,
    top_k: int = 3,
    text_key: str = "text",
) -> float:
    """Fraction of the last *window* strokes dominated by top-k tokens.

    Returns 0.0 when the window is empty or has no extractable tokens.
    """
    if not strokes or window <= 0:
        return 0.0

    tail = strokes[-window:]
    freq = token_frequencies(tail, text_key=text_key)
    if not freq:
        return 0.0

    top = top_k_tokens(freq, k=top_k)
    if not top:
        return 0.0

    matched = strokes_matching_tokens(tail, top, text_key=text_key)
    return matched / len(tail)


# ── grading ──────────────────────────────────────────────────────────

_THRESHOLDS = [
    (0.75, "stuck"),
    (0.55, "looping"),
    (0.30, "narrowing"),
]


def loop_grade(score: float) -> str:
    """Map a loop score to a severity grade."""
    score = max(0.0, min(score, 1.0))
    for threshold, grade in _THRESHOLDS:
        if score >= threshold:
            return grade
    return "diverse"


# ── trend detection ──────────────────────────────────────────────────

def sliding_window_scores(
    strokes: Sequence[Dict[str, Any]],
    window: int = 60,
    step: int = 10,
    top_k: int = 3,
    text_key: str = "text",
) -> List[float]:
    """Compute loop scores over sliding windows."""
    if len(strokes) < window:
        return [loop_score(strokes, window=len(strokes), top_k=top_k, text_key=text_key)]

    scores = []
    for start in range(0, len(strokes) - window + 1, step):
        chunk = strokes[start : start + window]
        scores.append(loop_score(chunk, window=window, top_k=top_k, text_key=text_key))
    return scores


def loop_trend(
    strokes: Sequence[Dict[str, Any]],
    window: int = 60,
    step: int = 10,
    top_k: int = 3,
    text_key: str = "text",
) -> str:
    """Classify the trend of loop scores as increasing/decreasing/stable.

    Compares the mean of the first half vs the second half of sliding
    window scores.  A difference > 0.10 indicates a trend.
    """
    scores = sliding_window_scores(strokes, window=window, step=step, top_k=top_k, text_key=text_key)
    if len(scores) < 2:
        return "stable"

    mid = len(scores) // 2
    first_half = sum(scores[:mid]) / max(len(scores[:mid]), 1)
    second_half = sum(scores[mid:]) / max(len(scores[mid:]), 1)

    diff = second_half - first_half
    if diff > 0.10:
        return "increasing"
    elif diff < -0.10:
        return "decreasing"
    return "stable"


# ── per-token breakdown ──────────────────────────────────────────────

def dominant_tokens(
    strokes: Sequence[Dict[str, Any]],
    window: int = 60,
    top_k: int = 5,
    text_key: str = "text",
) -> List[Dict[str, Any]]:
    """Return the top-k tokens with their stroke counts in the window."""
    tail = strokes[-window:] if strokes else []
    freq = token_frequencies(tail, text_key=text_key)
    top = freq.most_common(top_k)
    result = []
    for tok, count in top:
        result.append({"token": tok, "count": count, "share": count / max(len(tail), 1)})
    return result


# ── high-level API ───────────────────────────────────────────────────

def detect(
    strokes: Sequence[Dict[str, Any]],
    window: int = 60,
    top_k: int = 3,
    text_key: str = "text",
) -> Dict[str, Any]:
    """Full topic-loop analysis.

    Returns a dict with:

    - score: float in [0, 1]
    - grade: str (diverse / narrowing / looping / stuck)
    - trend: str (increasing / decreasing / stable)
    - dominant: list of {token, count, share}
    - window_size: int
    - stroke_count: int
    """
    if not strokes:
        return {
            "score": 0.0,
            "grade": "diverse",
            "trend": "stable",
            "dominant": [],
            "window_size": window,
            "stroke_count": 0,
        }

    score_val = loop_score(strokes, window=window, top_k=top_k, text_key=text_key)
    grade_val = loop_grade(score_val)
    trend_val = loop_trend(strokes, window=window, top_k=top_k, text_key=text_key)
    dominant = dominant_tokens(strokes, window=window, top_k=5, text_key=text_key)

    return {
        "score": round(score_val, 4),
        "grade": grade_val,
        "trend": trend_val,
        "dominant": dominant,
        "window_size": window,
        "stroke_count": len(strokes),
    }


def loop_report(
    strokes: Sequence[Dict[str, Any]],
    window: int = 60,
    top_k: int = 3,
    text_key: str = "text",
) -> str:
    """Human-readable one-liner."""
    result = detect(strokes, window=window, top_k=top_k, text_key=text_key)
    if result["stroke_count"] == 0:
        return "no strokes to analyze"

    dom_str = ", ".join(
        f"{d['token']}({d['count']})"
        for d in result["dominant"][:3]
    )
    return (
        f"topic loop: {result['grade']} "
        f"(score={result['score']:.2f}, trend={result['trend']}) "
        f"— top tokens: {dom_str} "
        f"over last {result['window_size']} strokes"
    )
