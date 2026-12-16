"""Measure post-restart behavioral deviation.

A restarted process behaves differently from one that has been running
continuously.  This module quantifies the "shock" across three dimensions:
cadence delay, vocabulary collapse, and topic discontinuity.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# cadence shock
# ---------------------------------------------------------------------------

def cadence_ratio(
    pre_gaps: Sequence[float],
    post_gaps: Sequence[float],
) -> float:
    """Mean post-restart gap / mean pre-restart gap.

    Returns 1.0 when both sides are empty or zero, meaning no shock detected.
    """
    pre_mean = _safe_mean(pre_gaps)
    post_mean = _safe_mean(post_gaps)
    if pre_mean <= 0:
        return 1.0
    return post_mean / pre_mean


def classify_cadence_shock(ratio: float) -> str:
    """Classify cadence shock severity.

    <= 1.5  → 'normal'   (acceptable warm-up)
    <= 2.0  → 'elevated' (slow start, monitor)
    >  2.0  → 'critical' (cold-start path is broken)
    """
    if ratio <= 1.5:
        return "normal"
    if ratio <= 2.0:
        return "elevated"
    return "critical"


# ---------------------------------------------------------------------------
# vocabulary collapse
# ---------------------------------------------------------------------------

def type_token_ratio(text: str) -> float:
    """Unique tokens / total tokens, lowercased, alpha-only."""
    tokens = _tokenize(text)
    if not tokens:
        return 0.0
    return len(set(tokens)) / len(tokens)


def vocabulary_drop(pre_ttr: float, post_ttr: float) -> float:
    """post_ttr / pre_ttr.  Below 0.7 is transient, below 0.5 is filler."""
    if pre_ttr <= 0:
        return 1.0
    return post_ttr / pre_ttr


def classify_vocabulary_shock(drop_ratio: float) -> str:
    """Classify vocabulary shock severity.

    >= 0.7  → 'normal'
    >= 0.5  → 'transient'
    <  0.5  → 'collapse'
    """
    if drop_ratio >= 0.7:
        return "normal"
    if drop_ratio >= 0.5:
        return "transient"
    return "collapse"


# ---------------------------------------------------------------------------
# topic discontinuity
# ---------------------------------------------------------------------------

def _word_vector(text: str) -> Counter:
    tokens = _tokenize(text)
    return Counter(tokens)


def cosine_similarity(a: str, b: str) -> float:
    """Cosine similarity between two texts based on word frequency vectors."""
    va = _word_vector(a)
    vb = _word_vector(b)
    if not va or not vb:
        return 0.0

    all_keys = set(va) | set(vb)
    dot = sum(va.get(k, 0) * vb.get(k, 0) for k in all_keys)
    mag_a = math.sqrt(sum(v ** 2 for v in va.values()))
    mag_b = math.sqrt(sum(v ** 2 for v in vb.values()))
    if mag_a == 0 or mag_b == 0:
        return 0.0
    return dot / (mag_a * mag_b)


def classify_topic_shock(similarity: float) -> str:
    """Classify topic discontinuity.

    >= 0.4  → 'continuous'
    >= 0.2  → 'drift'
    <  0.2  → 'disconnect'
    """
    if similarity >= 0.4:
        return "continuous"
    if similarity >= 0.2:
        return "drift"
    return "disconnect"


# ---------------------------------------------------------------------------
# composite shock report
# ---------------------------------------------------------------------------

def shock_report(
    pre_gaps: Sequence[float],
    post_gaps: Sequence[float],
    pre_ttr: float,
    post_ttr: float,
    pre_text: str,
    post_text: str,
) -> dict:
    """Full shock assessment across all three dimensions.

    Returns a dict with keys: cadence, vocabulary, topic, overall.
    overall is the worst of the three.
    """
    cr = cadence_ratio(pre_gaps, post_gaps)
    vd = vocabulary_drop(pre_ttr, post_ttr)
    cs = cosine_similarity(pre_text, post_text)

    cadence_sev = classify_cadence_shock(cr)
    vocab_sev = classify_vocabulary_shock(vd)
    topic_sev = classify_topic_shock(cs)

    severity_rank = {"normal": 0, "continuous": 0,
                     "elevated": 1, "transient": 1, "drift": 1,
                     "critical": 2, "collapse": 2, "disconnect": 2}

    worst = max(
        severity_rank.get(cadence_sev, 0),
        severity_rank.get(vocab_sev, 0),
        severity_rank.get(topic_sev, 0),
    )
    overall_map = {0: "recovered", 1: "shocked", 2: "failed"}

    return {
        "cadence": {"ratio": round(cr, 3), "severity": cadence_sev},
        "vocabulary": {"drop": round(vd, 3), "severity": vocab_sev},
        "topic": {"similarity": round(cs, 3), "severity": topic_sev},
        "overall": overall_map.get(worst, "unknown"),
    }


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

_STOPWORDS = frozenset({
    "the", "a", "an", "is", "was", "are", "were", "be", "been", "being",
    "have", "has", "had", "do", "does", "did", "will", "would", "could",
    "should", "may", "might", "shall", "can", "need", "dare", "ought",
    "used", "to", "of", "in", "for", "on", "with", "at", "by", "from",
    "as", "into", "through", "during", "before", "after", "above", "below",
    "between", "out", "off", "over", "under", "again", "further", "then",
    "once", "and", "but", "or", "nor", "not", "so", "yet", "both", "either",
    "neither", "each", "every", "all", "any", "few", "more", "most", "other",
    "some", "such", "no", "only", "own", "same", "than", "too", "very",
    "just", "because", "if", "when", "where", "how", "what", "which", "who",
    "whom", "this", "that", "these", "those", "it", "its",
})


def _tokenize(text: str) -> list:
    """Lowercase, alpha-only, stopwords removed."""
    words = re.findall(r"[a-z]+", text.lower())
    return [w for w in words if w not in _STOPWORDS]


def _safe_mean(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    return sum(values) / len(values)
