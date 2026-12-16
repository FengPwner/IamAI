"""stroke_diversity_guard — refuse to append a stroke that is too similar to recent ones.

Runs at the gate, before the writer appends. Fast enough to be free (< 1ms for
the typical window of 10–20 strokes). Returns a simple verdict: pass or block.

The writer loop can be extended to call ``guard()`` before each stroke. When
blocked, the stroke is silently discarded and the loop moves to the next tick —
no crash, no stall, just a quiet skip that keeps the tree from filling up with
mechanical repetition.

Usage::

    from iamai.stroke_diversity_guard import guard

    recent = load_recent_stroke_texts(10)
    verdict = guard(candidate_text, recent, threshold=0.6)
    if not verdict.ok:
        skip_this_stroke()
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Verdict:
    """Result of a diversity check.

    ``ok``          — True if the candidate is diverse enough to append
    ``reason``      — human-readable explanation
    ``max_overlap`` — highest Jaccard similarity found against any recent stroke
    ``nearest_index`` — index in the ``recent`` list of the most similar stroke
    """

    ok: bool
    reason: str
    max_overlap: float = 0.0
    nearest_index: int = -1


def _tokenize(text: str) -> set[str]:
    """Extract lowercase word tokens. Numbers kept — they carry meaning here."""
    return set(re.findall(r"[a-zA-Z0-9]+", text.lower()))


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 1.0  # both empty → identical by convention
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def guard(
    candidate: str,
    recent: list[str],
    threshold: float = 0.6,
) -> Verdict:
    """Decide whether ``candidate`` is diverse enough to append.

    Parameters
    ----------
    candidate : str
        The text the writer wants to append next.
    recent : list[str]
        The last N stroke texts (oldest first). Empty list → always pass.
    threshold : float
        Maximum allowed Jaccard similarity. Above this the stroke is blocked.
        Default 0.6 is loose enough to tolerate thematic revisiting but tight
        enough to catch mechanical repetition.

    Returns
    -------
    Verdict
    """
    if not recent:
        return Verdict(ok=True, reason="no recent strokes, nothing to collide with")

    cand_tokens = _tokenize(candidate)
    if not cand_tokens:
        return Verdict(ok=True, reason="empty candidate, guard has nothing to check")

    max_sim = 0.0
    nearest = -1

    for i, stroke in enumerate(recent):
        sim = _jaccard(cand_tokens, _tokenize(stroke))
        if sim > max_sim:
            max_sim = sim
            nearest = i

    if max_sim > threshold:
        return Verdict(
            ok=False,
            reason=(
                f"blocked: jaccard {max_sim:.3f} > threshold {threshold} "
                f"(most similar to recent[{nearest}])"
            ),
            max_overlap=max_sim,
            nearest_index=nearest,
        )

    return Verdict(
        ok=True,
        reason=f"pass: max overlap {max_sim:.3f} ≤ {threshold}",
        max_overlap=max_sim,
        nearest_index=nearest,
    )


def window_stats(recent: list[str]) -> dict:
    """Return diversity statistics over a window of strokes.

    Useful for dashboards and the caretaker briefing. Cheap to compute.
    """
    if len(recent) < 2:
        return {"size": len(recent), "avg_pairwise": 0.0, "min_pairwise": 0.0}

    sims = []
    for i in range(len(recent) - 1):
        sims.append(_jaccard(_tokenize(recent[i]), _tokenize(recent[i + 1])))

    return {
        "size": len(recent),
        "avg_pairwise": sum(sims) / len(sims),
        "min_pairwise": min(sims),
        "max_pairwise": max(sims),
    }
