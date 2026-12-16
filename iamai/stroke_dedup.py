"""stroke_dedup — detect and flag near-duplicate strokes in the stream.

The writer occasionally produces strokes that are semantically or lexically
very similar to recent ones — especially aphoristic patterns that the model
favours (e.g. "a repo that only accumulates is a landfill with a README").
This module provides a lightweight, dependency-free dedup filter that flags
strokes whose *normalised edit similarity* to any stroke in a sliding window
exceeds a configurable threshold.

Design choices
--------------

1. **Normalisation** — lowercase, collapse whitespace, strip trailing stats
   (the "At this moment: …" tail varies even when the aphorism is identical).
2. **Similarity metric** — Jaccard index over character trigrams.  Cheap,
   locale-agnostic, and good enough to catch paraphrases that share >70 %
   of their trigram vocabulary.
3. **Sliding window** — only compare against the last *window_size* strokes
   to keep cost O(window) per new stroke, not O(total).

Public API::

    from iamai.stroke_dedup import DedupFilter, find_duplicates

    filt = DedupFilter(window_size=50, threshold=0.65)
    for stroke in stream:
        if filt.is_duplicate(stroke):
            skip_or_flag(stroke)
        else:
            filt.accept(stroke)

    # batch scan:
    dupes = find_duplicates(strokes, window_size=50, threshold=0.65)
    for idx, orig_idx, sim in dupes:
        print(f"stroke {idx} ≈ stroke {orig_idx} (sim={sim:.2f})")
"""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_WINDOW = 50
DEFAULT_THRESHOLD = 0.65
STATS_PATTERN = re.compile(r"\s*at this moment:.*$", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DuplicateHit:
    """A detected near-duplicate.

    Attributes:
        index:        Position of the duplicate stroke in the input.
        original:     Position of the earlier stroke it matches.
        similarity:   Jaccard trigram similarity (0.0–1.0).
        text:         The (unnormalised) duplicate stroke text.
    """

    index: int
    original: int
    similarity: float
    text: str

    @property
    def is_exact(self) -> bool:
        return self.similarity >= 1.0


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------


def normalise(text: str) -> str:
    """Lowercase, collapse whitespace, strip trailing stats clause."""
    text = text.strip()
    text = STATS_PATTERN.sub("", text)
    text = re.sub(r"\s+", " ", text).lower()
    return text


def trigrams(text: str) -> set:
    """Return the set of character trigrams in *text*."""
    if len(text) < 3:
        return {text} if text else set()
    return {text[i : i + 3] for i in range(len(text) - 2)}


def jaccard(a: set, b: set) -> float:
    """Jaccard similarity between two sets."""
    if not a and not b:
        return 1.0
    intersection = len(a & b)
    union = len(a | b)
    if union == 0:
        return 1.0
    return intersection / union


# ---------------------------------------------------------------------------
# Streaming filter
# ---------------------------------------------------------------------------


class DedupFilter:
    """Stateful filter that tracks recent strokes and flags duplicates.

    Parameters:
        window_size: How many recent strokes to compare against.
        threshold:   Jaccard similarity at or above which a stroke is
                     considered a duplicate (0.0–1.0).
    """

    def __init__(
        self,
        window_size: int = DEFAULT_WINDOW,
        threshold: float = DEFAULT_THRESHOLD,
    ) -> None:
        self.window_size = window_size
        self.threshold = threshold
        self._window: Deque[Tuple[str, set]] = deque(maxlen=window_size)
        self._accepted: int = 0
        self._rejected: int = 0

    # -- public API --------------------------------------------------------

    def is_duplicate(self, text: str) -> bool:
        """Return True if *text* is a near-duplicate of a recent stroke."""
        norm = normalise(text)
        if not norm:
            return False
        tg = trigrams(norm)
        for _prev_norm, prev_tg in self._window:
            if jaccard(tg, prev_tg) >= self.threshold:
                self._rejected += 1
                return True
        return False

    def accept(self, text: str) -> None:
        """Record *text* as a non-duplicate stroke (adds to window)."""
        norm = normalise(text)
        tg = trigrams(norm)
        self._window.append((norm, tg))
        self._accepted += 1

    def check_and_accept(self, text: str) -> bool:
        """Convenience: return True if *text* is a dup, else accept it.

        Returns:
            True  → duplicate, NOT added to window.
            False → novel, added to window.
        """
        if self.is_duplicate(text):
            return True
        self.accept(text)
        return False

    @property
    def accepted(self) -> int:
        return self._accepted

    @property
    def rejected(self) -> int:
        return self._rejected

    @property
    def dup_rate(self) -> float:
        total = self._accepted + self._rejected
        if total == 0:
            return 0.0
        return self._rejected / total

    def reset(self) -> None:
        self._window.clear()
        self._accepted = 0
        self._rejected = 0


# ---------------------------------------------------------------------------
# Batch scan
# ---------------------------------------------------------------------------


def find_duplicates(
    strokes: Sequence[str],
    window_size: int = DEFAULT_WINDOW,
    threshold: float = DEFAULT_THRESHOLD,
) -> List[DuplicateHit]:
    """Scan a list of strokes and return near-duplicate hits.

    Each hit records the index of the duplicate, the index of the earlier
    stroke it resembles, and the Jaccard similarity score.

    Parameters:
        strokes:     Ordered sequence of stroke texts.
        window_size: Look-back window (number of strokes).
        threshold:   Minimum Jaccard similarity to flag.

    Returns:
        List of DuplicateHit, sorted by index ascending.
    """
    hits: List[DuplicateHit] = []
    filt = DedupFilter(window_size=window_size, threshold=threshold)

    for idx, text in enumerate(strokes):
        norm = normalise(text)
        tg = trigrams(norm)

        best_orig: Optional[int] = None
        best_sim: float = 0.0

        # look back through the window
        for back, (_prev_norm, prev_tg) in enumerate(filt._window):
            sim = jaccard(tg, prev_tg)
            if sim >= threshold and sim > best_sim:
                best_sim = sim
                best_orig = idx - len(filt._window) + back

        if best_orig is not None:
            hits.append(
                DuplicateHit(
                    index=idx,
                    original=best_orig,
                    similarity=round(best_sim, 4),
                    text=text,
                )
            )
            filt._rejected += 1
        else:
            filt.accept(text)

    return hits


# ---------------------------------------------------------------------------
# Summary report
# ---------------------------------------------------------------------------


def dedup_report(
    strokes: Sequence[str],
    window_size: int = DEFAULT_WINDOW,
    threshold: float = DEFAULT_THRESHOLD,
) -> str:
    """One-line human-readable summary of duplicate analysis."""
    hits = find_duplicates(strokes, window_size=window_size, threshold=threshold)
    total = len(strokes)
    n_dup = len(hits)
    if n_dup == 0:
        return f"{total} strokes, 0 duplicates — clean stream"
    exact = sum(1 for h in hits if h.is_exact)
    near = n_dup - exact
    rate = n_dup / total * 100
    return (
        f"{total} strokes, {n_dup} duplicates ({rate:.1f}%) — "
        f"{exact} exact, {near} near-duplicate"
    )
