"""stroke_freshness_monitor — measure how much new material each stroke contributes.

A long-running writer can fall into a loop: producing strokes that *look*
productive on paper (they change files, they add lines) but recycle the same
ideas, phrases, or structures.  Freshness is the signal that separates
genuine output from churn.

This module scores each stroke along three axes and combines them:

Axes
----

1. **lexical_novelty** — fraction of trigrams in the new stroke that do
   not appear in the recent window.  1.0 = entirely new vocabulary,
   0.0 = every trigram was seen before.

2. **structural_divergence** — how different the sentence-length profile
   is from the window's average.  Measured as 1 minus the normalised
   absolute difference in mean sentence length.

3. **topic_drift** — cosine distance between a simple TF bag-of-words
   vector for the new stroke and the centroid of recent strokes.
   1.0 = completely different topic, 0.0 = identical word distribution.

Composite::

    freshness = W_LEX * lexical_novelty
              + W_STRUCT * structural_divergence
              + W_TOPIC * topic_drift

Verdicts: ``fresh`` | ``varied`` | ``repetitive`` | ``stale`` | ``clone``.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple


# ── defaults ─────────────────────────────────────────────────────────────

DEFAULT_WINDOW_SIZE = 20          # how many recent strokes to compare against
DEFAULT_W_LEXICAL = 0.40
DEFAULT_W_STRUCTURAL = 0.25
DEFAULT_W_TOPIC = 0.35
DEFAULT_MIN_WORDS = 4             # strokes shorter than this cannot be scored
FRESHNESS_THRESHOLDS = [
    (0.80, "fresh"),
    (0.60, "varied"),
    (0.40, "repetitive"),
    (0.20, "stale"),
    (0.00, "clone"),
]


# ── helpers ───────────────────────────────────────────────────────────────


def _clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    """Clamp *value* to [lo, hi]."""
    return max(lo, min(hi, value))


_SENT_SPLIT = re.compile(r"[.!?。！？\n]+")
_WORD_SPLIT = re.compile(r"[a-zA-Z0-9\u4e00-\u9fff]+")


def _sentences(text: str) -> List[str]:
    """Split text into non-empty sentence fragments."""
    parts = _SENT_SPLIT.split(text)
    return [p.strip() for p in parts if p.strip()]


def _words(text: str) -> List[str]:
    """Extract word tokens (Latin + CJK)."""
    return _WORD_SPLIT.findall(text.lower())


def _trigrams(tokens: Sequence[str]) -> List[str]:
    """Build trigram list from token sequence."""
    if len(tokens) < 3:
        return []
    return [" ".join(tokens[i : i + 3]) for i in range(len(tokens) - 2)]


def _mean(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    return sum(values) / len(values)


# ── axis scorers ─────────────────────────────────────────────────────────


def lexical_novelty(stroke_text: str, window_texts: Sequence[str]) -> float:
    """Fraction of trigrams in *stroke_text* absent from the window.

    Returns 1.0 when the stroke has fewer than 3 tokens (no trigrams to
    check — assumed novel by default for very short strokes).
    """
    new_tokens = _words(stroke_text)
    new_tri = _trigrams(new_tokens)
    if not new_tri:
        return 1.0

    seen: set = set()
    for wt in window_texts:
        seen.update(_trigrams(_words(wt)))

    novel = sum(1 for t in new_tri if t not in seen)
    return novel / len(new_tri)


def structural_divergence(stroke_text: str, window_texts: Sequence[str]) -> float:
    """1 − normalised |mean_sentence_len(stroke) − mean_sentence_len(window)|.

    High score means the stroke's sentence rhythm differs from the norm.
    """
    stroke_sents = _sentences(stroke_text)
    if not stroke_sents:
        return 0.5  # neutral when no sentences to measure

    stroke_mean = _mean([len(s) for s in stroke_sents])

    window_means: List[float] = []
    for wt in window_texts:
        ws = _sentences(wt)
        if ws:
            window_means.append(_mean([len(s) for s in ws]))

    if not window_means:
        return 1.0  # no window to compare against

    window_mean = _mean(window_means)
    max_len = max(stroke_mean, window_mean, 1.0)
    diff_ratio = abs(stroke_mean - window_mean) / max_len
    return _clamp(1.0 - diff_ratio)


def topic_drift(stroke_text: str, window_texts: Sequence[str]) -> float:
    """Cosine distance between stroke TF vector and window centroid.

    1.0 = entirely different vocabulary, 0.0 = identical distribution.
    """
    stroke_words = _words(stroke_text)
    if not stroke_words:
        return 0.5

    stroke_tf: Counter = Counter(stroke_words)

    # Build window centroid as averaged counters
    centroid: Counter = Counter()
    n = 0
    for wt in window_texts:
        wt_words = _words(wt)
        if not wt_words:
            continue
        for w in set(wt_words):
            centroid[w] += wt_words.count(w) / len(wt_words)
        n += 1

    if n == 0:
        return 1.0  # empty window → maximum drift

    # Normalise stroke TF to frequencies
    total = sum(stroke_tf.values())
    stroke_vec = {w: c / total for w, c in stroke_tf.items()}

    # Cosine similarity
    all_keys = set(stroke_vec) | set(centroid)
    dot = sum(stroke_vec.get(k, 0.0) * centroid.get(k, 0.0) for k in all_keys)
    mag_s = math.sqrt(sum(v ** 2 for v in stroke_vec.values()))
    mag_c = math.sqrt(sum(v ** 2 for v in centroid.values()))

    if mag_s == 0.0 or mag_c == 0.0:
        return 1.0

    cosine_sim = dot / (mag_s * mag_c)
    return _clamp(1.0 - cosine_sim)


# ── composite ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class FreshnessResult:
    """Result of a single stroke freshness evaluation."""

    lexical: float
    structural: float
    topic: float
    score: float
    verdict: str
    word_count: int

    @property
    def is_fresh(self) -> bool:
        return self.verdict in ("fresh", "varied")

    @property
    def is_stale(self) -> bool:
        return self.verdict in ("stale", "clone")


def _classify(score: float) -> str:
    for threshold, label in FRESHNESS_THRESHOLDS:
        if score >= threshold:
            return label
    return "clone"


def score_freshness(
    stroke_text: str,
    window_texts: Sequence[str],
    *,
    w_lexical: float = DEFAULT_W_LEXICAL,
    w_structural: float = DEFAULT_W_STRUCTURAL,
    w_topic: float = DEFAULT_W_TOPIC,
) -> FreshnessResult:
    """Score a single stroke's freshness against a window of recent strokes."""
    words = _words(stroke_text)
    lex = lexical_novelty(stroke_text, window_texts)
    struct = structural_divergence(stroke_text, window_texts)
    top = topic_drift(stroke_text, window_texts)

    composite = w_lexical * lex + w_structural * struct + w_topic * top
    composite = _clamp(composite)

    return FreshnessResult(
        lexical=round(lex, 4),
        structural=round(struct, 4),
        topic=round(top, 4),
        score=round(composite, 4),
        verdict=_classify(composite),
        word_count=len(words),
    )


def freshness_report(
    strokes: Sequence[str],
    *,
    window_size: int = DEFAULT_WINDOW_SIZE,
    w_lexical: float = DEFAULT_W_LEXICAL,
    w_structural: float = DEFAULT_W_STRUCTURAL,
    w_topic: float = DEFAULT_W_TOPIC,
) -> List[FreshnessResult]:
    """Score every stroke against its preceding window.

    The first ``window_size`` strokes use a smaller (growing) window.
    """
    results: List[FreshnessResult] = []
    for i, stroke in enumerate(strokes):
        start = max(0, i - window_size)
        window = [s for j, s in enumerate(strokes[start:i]) if s.strip()]
        results.append(
            score_freshness(
                stroke,
                window,
                w_lexical=w_lexical,
                w_structural=w_structural,
                w_topic=w_topic,
            )
        )
    return results


def freshness_trend(results: Sequence[FreshnessResult]) -> str:
    """Classify the trend of a sequence of freshness results.

    Returns one of: ``improving``, ``stable``, ``declining``.
    """
    if len(results) < 3:
        return "stable"
    scores = [r.score for r in results]
    mid = len(scores) // 2
    first_half = _mean(scores[:mid])
    second_half = _mean(scores[mid:])
    diff = second_half - first_half
    if diff > 0.05:
        return "improving"
    if diff < -0.05:
        return "declining"
    return "stable"
