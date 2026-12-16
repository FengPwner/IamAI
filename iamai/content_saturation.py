"""Detect content saturation — when strokes become repetitive.

A writer that keeps producing near-identical output is technically
"alive" but not creating value.  This module measures how much *new*
information each stroke contributes versus how much is recycled.

Three complementary signals:

1. **n-gram overlap ratio** — fraction of character n-grams in recent
   strokes that already appear in the historical corpus.  High overlap
   means the writer is echoing itself.

2. **uniqueness ratio** — fraction of recent strokes whose content hash
   has never been seen before.

3. **diminishing-returns score** — rolling average of novel-token
   proportion per stroke, normalised to [0, 1].  A low score means each
   new stroke adds very little.

A combined ``classify`` function maps these signals to one of four
health labels: *fresh*, *warming*, *saturated*, *stale*.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from typing import Dict, List, Sequence, Tuple


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _char_ngrams(text: str, n: int = 4) -> List[str]:
    """Extract character n-grams from *text*."""
    text = text.lower().strip()
    if len(text) < n:
        return []
    return [text[i : i + n] for i in range(len(text) - n + 1)]


def _content_hash(text: str) -> str:
    """Cheap content fingerprint (ignores whitespace jitter)."""
    normalised = " ".join(text.split())
    return hashlib.sha256(normalised.encode()).hexdigest()[:16]


def _token_set(text: str) -> set:
    """Whitespace-split token set, lowercased."""
    return set(text.lower().split())


# ---------------------------------------------------------------------------
# core metrics
# ---------------------------------------------------------------------------

def ngram_overlap(
    recent: Sequence[str],
    historical: Sequence[str],
    n: int = 4,
) -> float:
    """Fraction of recent n-grams already present in historical corpus.

    Returns 0.0 when *recent* yields no n-grams.
    Range: [0, 1] — higher means more repetition.
    """
    recent_grams = set()
    for text in recent:
        recent_grams.update(_char_ngrams(text, n))
    if not recent_grams:
        return 0.0

    hist_grams = set()
    for text in historical:
        hist_grams.update(_char_ngrams(text, n))

    overlap = recent_grams & hist_grams
    return len(overlap) / len(recent_grams)


def uniqueness_ratio(strokes: Sequence[str]) -> float:
    """Fraction of strokes with a never-before-seen content hash.

    Walks *strokes* in order; the first occurrence of each hash counts
    as unique, subsequent duplicates do not.

    Returns 0.0 when *strokes* is empty.
    """
    if not strokes:
        return 0.0
    seen: set = set()
    unique = 0
    for s in strokes:
        h = _content_hash(s)
        if h not in seen:
            seen.add(h)
            unique += 1
    return unique / len(strokes)


def novel_token_proportion(
    stroke: str,
    known_tokens: set,
) -> float:
    """Proportion of tokens in *stroke* not present in *known_tokens*.

    Returns 0.0 when the stroke has no tokens.
    """
    tokens = _token_set(stroke)
    if not tokens:
        return 0.0
    novel = tokens - known_tokens
    return len(novel) / len(tokens)


def diminishing_returns(
    strokes: Sequence[str],
    window: int = 10,
) -> float:
    """Rolling average of novel-token proportion over the last *window* strokes.

    Each stroke is evaluated against the cumulative token set of all
    preceding strokes.  Returns a value in [0, 1]; lower means the
    writer is running out of new things to say.

    Returns 0.0 when *strokes* is empty.
    """
    if not strokes:
        return 0.0
    tail = list(strokes)[-window:]
    cumulative: set = set()
    scores: List[float] = []
    for s in strokes[:-len(tail)] if len(strokes) > window else []:
        cumulative |= _token_set(s)
    for s in tail:
        scores.append(novel_token_proportion(s, cumulative))
        cumulative |= _token_set(s)
    if not scores:
        return 0.0
    return sum(scores) / len(scores)


# ---------------------------------------------------------------------------
# classification
# ---------------------------------------------------------------------------

def classify(
    overlap: float,
    uniqueness: float,
    novelty: float,
) -> str:
    """Map the three signals to a health label.

    * ``fresh``     — low overlap, high uniqueness, decent novelty
    * ``warming``   — some repetition creeping in
    * ``saturated`` — most output is recycled
    * ``stale``     — nearly identical content repeating
    """
    if overlap < 0.3 and uniqueness >= 0.8 and novelty >= 0.3:
        return "fresh"
    if overlap >= 0.8 and uniqueness < 0.3:
        return "stale"
    if overlap >= 0.6 or uniqueness < 0.5:
        return "saturated"
    return "warming"


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------

def saturation_report(
    recent: Sequence[str],
    historical: Sequence[str],
    window: int = 10,
) -> Dict[str, object]:
    """Produce a full saturation report as a plain dict."""
    ov = ngram_overlap(recent, historical)
    un = uniqueness_ratio(recent)
    nov = diminishing_returns(recent + list(historical) if historical else list(recent), window)
    return {
        "ngram_overlap": round(ov, 4),
        "uniqueness": round(un, 4),
        "novelty": round(nov, 4),
        "classification": classify(ov, un, nov),
        "recent_count": len(recent),
        "historical_count": len(historical),
    }
