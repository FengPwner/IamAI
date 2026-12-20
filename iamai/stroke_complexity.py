#!/usr/bin/env python3
"""stroke_complexity — track how stroke content complexity evolves over time.

An automated writer that runs for hundreds of visits risks producing
formulaic, repetitive content.  This module quantifies *complexity* for
each stroke and detects whether the writing is growing richer, staying
steady, plateauing, or declining in sophistication.

Design
------

1. **Per-stroke complexity** — Three orthogonal signals are combined:

   - **lexical_richness** — type-token ratio (unique words / total words),
     measuring vocabulary diversity within a stroke.
   - **avg_sentence_length** — mean words per sentence, proxy for
     syntactic ambition.
   - **avg_word_length** — mean characters per word, proxy for using
     more specific / technical vocabulary.

   Each signal is normalised to [0, 1] using configurable ceilings, then
   averaged into a single complexity score.

2. **Window comparison** — Strokes are split into an *early* window
   (first ``window_pct`` %) and a *late* window (last ``window_pct`` %).
   The mean complexity of each window is compared.

3. **Classification** — Based on the delta (late − early):

=============  =====================================================
label           meaning
=============  =====================================================
growing        delta >= +0.05 — complexity is increasing
stable         −0.05 < delta < +0.05 — complexity is steady
plateaued      −0.10 < delta <= −0.05 — slight decline, risk zone
declining      delta <= −0.10 — complexity eroding; formulaic output
=============  =====================================================

4. **Complexity report** — Summarises the trajectory with per-window
   scores, the delta, the label, and a list of the simplest strokes
   (candidates for manual review or replacement).

Zero dependencies.  stdlib only.

>>> strokes = [
...     {"text": "the cat sat", "ts": 0},
...     {"text": "a dog ran", "ts": 1},
...     {"text": "the philosophical implications of recursive self-reference in computational epistemology warrant deeper investigation", "ts": 2},
... ]
>>> result = complexity_report(strokes)
>>> result["label"] in ("growing", "stable", "plateaued", "declining")
True
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence


# ---------------------------------------------------------------------------
# Tokenisation helpers
# ---------------------------------------------------------------------------

_WORD_RE = re.compile(r"[a-z0-9']+")
_SENT_RE = re.compile(r"[.!?]+")


def _tokenize(text: str) -> list[str]:
    """Extract lowercased word tokens.

    Args:
        text: raw stroke text

    Returns:
        list of lowercase word tokens (preserving duplicates)

    Examples:
        >>> _tokenize("Hello, World! Hello.")
        ['hello', 'world', 'hello']
    """
    return _WORD_RE.findall(text.lower())


def _split_sentences(text: str) -> list[str]:
    """Split text on sentence-ending punctuation.

    Empty fragments are discarded.

    Args:
        text: raw stroke text

    Returns:
        list of sentence strings (stripped)

    Examples:
        >>> _split_sentences("Hello world. How are you? Fine!")
        ['Hello world', 'How are you', 'Fine']
    """
    parts = _SENT_RE.split(text)
    return [p.strip() for p in parts if p.strip()]


# ---------------------------------------------------------------------------
# Per-stroke complexity
# ---------------------------------------------------------------------------

# Normalisation ceilings (configurable via function params)
_DEFAULT_TTR_CEIL = 1.0          # TTR is already in [0, 1]
_DEFAULT_SENT_LEN_CEIL = 30.0    # 30 words/sentence → 1.0
_DEFAULT_WORD_LEN_CEIL = 8.0     # 8 chars/word → 1.0


def lexical_richness(text: str) -> float:
    """Type-token ratio: unique words / total words.

    Returns 0.0 for empty text.

    Args:
        text: raw stroke text

    Returns:
        float in [0.0, 1.0]

    Examples:
        >>> lexical_richness("the cat the cat")
        0.5
        >>> lexical_richness("hello world")
        1.0
        >>> lexical_richness("")
        0.0
    """
    tokens = _tokenize(text)
    if not tokens:
        return 0.0
    return len(set(tokens)) / len(tokens)


def avg_sentence_length(text: str) -> float:
    """Mean words per sentence.

    Returns 0.0 for empty text or text with no sentences.

    Args:
        text: raw stroke text

    Returns:
        float — average word count per sentence

    Examples:
        >>> avg_sentence_length("Hello world. How are you?")
        3.5
        >>> avg_sentence_length("")
        0.0
    """
    sentences = _split_sentences(text)
    if not sentences:
        return 0.0
    word_counts = [len(_tokenize(s)) for s in sentences]
    return sum(word_counts) / len(word_counts)


def avg_word_length(text: str) -> float:
    """Mean character count per word token.

    Returns 0.0 for empty text.

    Args:
        text: raw stroke text

    Returns:
        float — average character count per word

    Examples:
        >>> avg_word_length("hi world")
        3.5
        >>> avg_word_length("")
        0.0
    """
    tokens = _tokenize(text)
    if not tokens:
        return 0.0
    return sum(len(t) for t in tokens) / len(tokens)


def stroke_complexity(
    text: str,
    *,
    sent_len_ceil: float = _DEFAULT_SENT_LEN_CEIL,
    word_len_ceil: float = _DEFAULT_WORD_LEN_CEIL,
) -> float:
    """Compute a single complexity score for one stroke.

    Combines three normalised signals with equal weight:
    - lexical_richness (already in [0, 1])
    - avg_sentence_length / sent_len_ceil (clamped to 1.0)
    - avg_word_length / word_len_ceil (clamped to 1.0)

    Args:
        text: raw stroke text
        sent_len_ceil: sentence length that maps to 1.0
        word_len_ceil: word length that maps to 1.0

    Returns:
        float in [0.0, 1.0]

    Examples:
        >>> stroke_complexity("") 
        0.0
        >>> 0.0 <= stroke_complexity("the quick brown fox jumps over the lazy dog") <= 1.0
        True
    """
    if not text or not text.strip():
        return 0.0

    lr = lexical_richness(text)
    asl = min(avg_sentence_length(text) / sent_len_ceil, 1.0)
    awl = min(avg_word_length(text) / word_len_ceil, 1.0)

    return (lr + asl + awl) / 3.0


# ---------------------------------------------------------------------------
# Batch analysis
# ---------------------------------------------------------------------------

def score_strokes(
    strokes: Sequence[Dict[str, Any]],
    *,
    text_key: str = "text",
    sent_len_ceil: float = _DEFAULT_SENT_LEN_CEIL,
    word_len_ceil: float = _DEFAULT_WORD_LEN_CEIL,
) -> list[Dict[str, Any]]:
    """Score every stroke for complexity.

    Args:
        strokes: sequence of stroke dicts
        text_key: key holding the stroke text
        sent_len_ceil: normalisation ceiling for sentence length
        word_len_ceil: normalisation ceiling for word length

    Returns:
        list of dicts with added 'complexity' field

    Examples:
        >>> scored = score_strokes([{"text": "hello world"}, {"text": ""}])
        >>> scored[0]["complexity"] > scored[1]["complexity"]
        True
    """
    results = []
    for s in strokes:
        text = s.get(text_key, "")
        entry = dict(s)
        entry["complexity"] = stroke_complexity(
            text,
            sent_len_ceil=sent_len_ceil,
            word_len_ceil=word_len_ceil,
        )
        results.append(entry)
    return results


def classify_delta(delta: float) -> str:
    """Classify a complexity delta into a trajectory label.

    Args:
        delta: late_mean - early_mean complexity

    Returns:
        one of 'growing', 'stable', 'plateaued', 'declining'

    Examples:
        >>> classify_delta(0.10)
        'growing'
        >>> classify_delta(0.02)
        'stable'
        >>> classify_delta(-0.07)
        'plateaued'
        >>> classify_delta(-0.15)
        'declining'
    """
    if delta >= 0.05:
        return "growing"
    elif delta > -0.05:
        return "stable"
    elif delta > -0.10:
        return "plateaued"
    else:
        return "declining"


def complexity_trajectory(
    strokes: Sequence[Dict[str, Any]],
    *,
    window_pct: float = 0.20,
    text_key: str = "text",
    sent_len_ceil: float = _DEFAULT_SENT_LEN_CEIL,
    word_len_ceil: float = _DEFAULT_WORD_LEN_CEIL,
) -> Dict[str, Any]:
    """Compare early vs late window complexity to detect trajectory.

    Args:
        strokes: sequence of stroke dicts (must have >= 2 strokes)
        window_pct: fraction of strokes in each window (default 20%)
        text_key: key holding the stroke text
        sent_len_ceil: normalisation ceiling for sentence length
        word_len_ceil: normalisation ceiling for word length

    Returns:
        dict with keys: early_mean, late_mean, delta, label

    Raises:
        ValueError: if fewer than 2 strokes provided

    Examples:
        >>> strokes = [{"text": "hi"}, {"text": "hi"}, {"text": "hi"},
        ...            {"text": "extraordinary philosophical contemplation"},
        ...            {"text": "extraordinary philosophical contemplation"}]
        >>> traj = complexity_trajectory(strokes, window_pct=0.4)
        >>> traj["label"] in ("growing", "stable", "plateaued", "declining")
        True
    """
    if len(strokes) < 2:
        raise ValueError(f"need >= 2 strokes, got {len(strokes)}")

    scored = score_strokes(
        strokes,
        text_key=text_key,
        sent_len_ceil=sent_len_ceil,
        word_len_ceil=word_len_ceil,
    )

    win_size = max(1, int(len(scored) * window_pct))
    early = scored[:win_size]
    late = scored[-win_size:]

    early_mean = sum(s["complexity"] for s in early) / len(early)
    late_mean = sum(s["complexity"] for s in late) / len(late)
    delta = late_mean - early_mean

    return {
        "early_mean": round(early_mean, 4),
        "late_mean": round(late_mean, 4),
        "delta": round(delta, 4),
        "label": classify_delta(delta),
    }


# ---------------------------------------------------------------------------
# Full report
# ---------------------------------------------------------------------------

def complexity_report(
    strokes: Sequence[Dict[str, Any]],
    *,
    window_pct: float = 0.20,
    text_key: str = "text",
    sent_len_ceil: float = _DEFAULT_SENT_LEN_CEIL,
    word_len_ceil: float = _DEFAULT_WORD_LEN_CEIL,
    simplest_n: int = 5,
) -> Dict[str, Any]:
    """Generate a full complexity analysis report.

    Args:
        strokes: sequence of stroke dicts
        window_pct: fraction of strokes in each window
        text_key: key holding the stroke text
        sent_len_ceil: normalisation ceiling for sentence length
        word_len_ceil: normalisation ceiling for word length
        simplest_n: number of lowest-complexity strokes to flag

    Returns:
        dict with trajectory info plus simplest stroke indices

    Examples:
        >>> report = complexity_report([
        ...     {"text": "a b c", "ts": 0},
        ...     {"text": "d e f", "ts": 1},
        ...     {"text": "philosophical contemplation of epistemology", "ts": 2},
        ... ])
        >>> "label" in report
        True
        >>> "simplest_indices" in report
        True
    """
    if not strokes:
        return {
            "early_mean": 0.0,
            "late_mean": 0.0,
            "delta": 0.0,
            "label": "stable",
            "total_strokes": 0,
            "simplest_indices": [],
            "overall_mean": 0.0,
        }

    scored = score_strokes(
        strokes,
        text_key=text_key,
        sent_len_ceil=sent_len_ceil,
        word_len_ceil=word_len_ceil,
    )

    trajectory = complexity_trajectory(
        strokes,
        window_pct=window_pct,
        text_key=text_key,
        sent_len_ceil=sent_len_ceil,
        word_len_ceil=word_len_ceil,
    )

    overall_mean = sum(s["complexity"] for s in scored) / len(scored)

    # Find the N simplest strokes (lowest complexity)
    indexed = [(i, s["complexity"]) for i, s in enumerate(scored)]
    indexed.sort(key=lambda x: x[1])
    simplest = [i for i, _ in indexed[:simplest_n]]

    return {
        **trajectory,
        "total_strokes": len(strokes),
        "overall_mean": round(overall_mean, 4),
        "simplest_indices": simplest,
    }
