"""commit_message_entropy — lexical diversity as a stall early-warning signal.

While ``commit_rhythm_entropy`` measures the *timing* regularity of commits,
this module measures the *content* diversity — specifically, the Shannon
entropy of tokens appearing in commit messages over a sliding window.

Why it matters
--------------

A writer entering a stall often passes through a detectable phase first:
commit messages become repetitive, formulaic, or near-duplicate.  The
caretaker visits start reading "catch-up: commit pending changes" over and
over, or the same module-description template with minor word swaps.

This lexical narrowing is an early-warning signal that the writer is losing
creative range *before* it actually stops producing.  By the time the stall
detector fires on timing alone, you've already lost 20-30 minutes of
productive output.

Metrics
-------

========================  =================================================
metric                    meaning
========================  =================================================
token_entropy             Shannon entropy (bits) of token distribution
                          in the current window
unique_ratio              unique tokens / total tokens in window
entropy_decline           (baseline_entropy - current_entropy) / baseline_entropy
                          positive = decline, negative = improvement
is_declining              True when entropy_decline > threshold
window_messages           number of messages in the evaluated window
severity                  none | mild | moderate | severe
========================  =================================================

Severity scale
--------------

===========  =========================================
severity     condition
===========  =========================================
none         entropy_decline <= 0.15
mild         0.15 < entropy_decline <= 0.30
moderate     0.30 < entropy_decline <= 0.50
severe       entropy_decline > 0.50
===========  =========================================
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import List, Sequence


# ---------------------------------------------------------------------------
# tokenisation
# ---------------------------------------------------------------------------

_STOP_WORDS = frozenset({
    "a", "an", "the", "and", "or", "but", "in", "on", "at", "to", "for",
    "of", "with", "by", "from", "is", "was", "are", "were", "be", "been",
    "being", "have", "has", "had", "do", "does", "did", "will", "would",
    "could", "should", "may", "might", "can", "shall", "as", "if", "than",
    "that", "this", "these", "those", "it", "its", "not", "no", "nor",
})


def tokenise(message: str) -> list[str]:
    """Lowercase, strip punctuation, remove stop words, return token list.

    >>> tokenise("caretaker visit 844: add process_resilience module")
    ['caretaker', 'visit', '844', 'add', 'process', 'resilience', 'module']
    """
    # Split on non-alphanumeric (keeping underscores as part of words)
    raw = re.findall(r"[a-z0-9_]+", message.lower())
    # Split underscores: "process_resilience" -> ["process", "resilience"]
    tokens: list[str] = []
    for tok in raw:
        if tok in _STOP_WORDS:
            continue
        parts = tok.split("_")
        for p in parts:
            if p and p not in _STOP_WORDS:
                tokens.append(p)
    return tokens


# ---------------------------------------------------------------------------
# core entropy
# ---------------------------------------------------------------------------


def shannon_entropy_bits(tokens: Sequence[str]) -> float:
    """Shannon entropy in bits for a sequence of tokens.

    Returns 0.0 for empty sequences or single-token sequences.

    >>> round(shannon_entropy_bits(["a", "b", "a", "b"]), 4)
    1.0
    >>> shannon_entropy_bits(["same", "same", "same"])
    0.0
    """
    if not tokens:
        return 0.0
    counts = Counter(tokens)
    total = len(tokens)
    entropy = 0.0
    for count in counts.values():
        p = count / total
        if p > 0:
            entropy -= p * math.log2(p)
    return entropy


def unique_ratio(tokens: Sequence[str]) -> float:
    """Fraction of unique tokens in the sequence.

    >>> unique_ratio(["a", "b", "c", "a"])
    0.75
    >>> unique_ratio(["x"])
    1.0
    >>> unique_ratio([])
    0.0
    """
    if not tokens:
        return 0.0
    return len(set(tokens)) / len(tokens)


# ---------------------------------------------------------------------------
# sliding-window analysis
# ---------------------------------------------------------------------------


@dataclass
class EntropySnapshot:
    """Entropy measurement for a single window of commit messages."""

    token_entropy: float
    unique_ratio: float
    window_messages: int
    total_tokens: int
    top_tokens: list[tuple[str, int]] = field(default_factory=list)


def measure_window(
    messages: Sequence[str],
    top_n: int = 10,
) -> EntropySnapshot:
    """Compute entropy metrics for a window of commit messages.

    Parameters
    ----------
    messages : sequence of commit message strings
    top_n : how many most-common tokens to include in the snapshot

    Returns
    -------
    EntropySnapshot with computed metrics
    """
    all_tokens: list[str] = []
    for msg in messages:
        all_tokens.extend(tokenise(msg))

    entropy = shannon_entropy_bits(all_tokens)
    uratio = unique_ratio(all_tokens)
    counts = Counter(all_tokens)
    top = counts.most_common(top_n)

    return EntropySnapshot(
        token_entropy=round(entropy, 4),
        unique_ratio=round(uratio, 4),
        window_messages=len(messages),
        total_tokens=len(all_tokens),
        top_tokens=top,
    )


# ---------------------------------------------------------------------------
# decline detection
# ---------------------------------------------------------------------------


def entropy_decline(
    baseline: EntropySnapshot,
    current: EntropySnapshot,
) -> float:
    """Compute relative entropy decline from baseline to current.

    Returns a value where:
    - 0.0 means no change
    - positive means decline (current < baseline)
    - negative means improvement (current > baseline)
    - 1.0 means total collapse (current entropy = 0)

    Returns 0.0 when baseline entropy is zero (can't measure decline
    from nothing).

    >>> round(entropy_decline(
    ...     EntropySnapshot(8.0, 0.6, 20, 100),
    ...     EntropySnapshot(6.0, 0.4, 20, 100),
    ... ), 4)
    0.25
    """
    if baseline.token_entropy <= 0:
        return 0.0
    return (baseline.token_entropy - current.token_entropy) / baseline.token_entropy


def classify_severity(decline: float) -> str:
    """Map entropy decline to a severity label.

    >>> classify_severity(0.05)
    'none'
    >>> classify_severity(0.20)
    'mild'
    >>> classify_severity(0.40)
    'moderate'
    >>> classify_severity(0.60)
    'severe'
    """
    if decline <= 0.15:
        return "none"
    elif decline <= 0.30:
        return "mild"
    elif decline <= 0.50:
        return "moderate"
    else:
        return "severe"


@dataclass
class DeclineReport:
    """Full decline analysis comparing two windows."""

    baseline: EntropySnapshot
    current: EntropySnapshot
    decline: float
    severity: str
    is_declining: bool

    def summary(self) -> str:
        """One-line human-readable summary."""
        pct = round(self.decline * 100, 1)
        return (
            f"commit message entropy: {self.severity} decline ({pct}%) | "
            f"baseline {self.baseline.token_entropy} bits / "
            f"current {self.current.token_entropy} bits | "
            f"unique ratio {self.current.unique_ratio}"
        )


def detect_decline(
    messages: Sequence[str],
    window_size: int = 20,
    threshold: float = 0.15,
) -> DeclineReport:
    """Analyse a commit message stream for entropy decline.

    Splits the most recent ``2 * window_size`` messages into a baseline
    (older half) and current (newer half) window, then compares entropy.

    Parameters
    ----------
    messages : full list of recent commit messages (oldest first)
    window_size : messages per window (need at least 2 * window_size)
    threshold : decline fraction above which ``is_declining`` is True

    Returns
    -------
    DeclineReport with both snapshots, decline fraction, and severity.

    Raises
    ------
    ValueError
        If fewer than ``2 * window_size`` messages are provided.
    """
    needed = 2 * window_size
    if len(messages) < needed:
        raise ValueError(
            f"need at least {needed} messages for window_size={window_size}, "
            f"got {len(messages)}"
        )

    baseline_msgs = messages[-needed:-window_size]
    current_msgs = messages[-window_size:]

    baseline = measure_window(baseline_msgs)
    current = measure_window(current_msgs)
    decline = entropy_decline(baseline, current)
    severity = classify_severity(decline)

    return DeclineReport(
        baseline=baseline,
        current=current,
        decline=round(decline, 4),
        severity=severity,
        is_declining=decline > threshold,
    )


# ---------------------------------------------------------------------------
# convenience: single-number health score
# ---------------------------------------------------------------------------


def message_health_score(messages: Sequence[str], window_size: int = 20) -> float:
    """Return a 0-1 health score based on message entropy stability.

    1.0 = entropy is stable or improving
    0.0 = entropy has collapsed completely

    Suitable for dashboards and caretaker health summaries.
    """
    try:
        report = detect_decline(messages, window_size=window_size)
    except ValueError:
        return 1.0  # not enough data → assume healthy

    # Clamp decline to [0, 1] range, invert to get health
    clamped = max(0.0, min(1.0, report.decline))
    return round(1.0 - clamped, 4)
