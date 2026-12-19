"""suffix_anchor_detector — detect when a writer appends a fixed suffix to every stroke.

Distinct from stroke_template_detector (which strips digits and looks for
skeleton rotation) and content_loop_detector (which finds periodic kind
sequences). This module targets one specific degradation mode: the writer
appends a fixed string like ``-- measured now:`` followed by a varying
statistic to the end of every thought.

The suffix itself is the anchor. The content before it may vary freely;
the content after it is always a number or short stat. When the anchor
appears in more than ``threshold`` fraction of recent strokes, the writer
is in **suffix lock**.

Core functions
--------------

    detect_suffix_anchor(strokes, anchor, threshold)
        returns SuffixAnchorReport

Verdicts: ``clean`` | ``mild`` | ``locked``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence


# ── defaults ─────────────────────────────────────────────────────────────

DEFAULT_ANCHOR = "-- measured now:"
DEFAULT_THRESHOLD = 0.80
MIN_STROKES_FOR_VERDICT = 5


# ── data classes ─────────────────────────────────────────────────────────

@dataclass(frozen=True)
class SuffixAnchorReport:
    """Result of a suffix-anchor analysis."""

    verdict: str  # "clean" | "mild" | "locked"
    anchor_ratio: float  # fraction of strokes containing the anchor
    anchor_count: int  # strokes containing the anchor
    total_strokes: int  # strokes examined
    anchor: str  # the anchor string searched for
    threshold: float  # the threshold used for "locked"
    sample_matches: tuple  # up to 3 matching stroke texts (truncated)

    @property
    def is_locked(self) -> bool:
        return self.verdict == "locked"


# ── detection ────────────────────────────────────────────────────────────

def detect_suffix_anchor(
    strokes: Sequence[str],
    anchor: str = DEFAULT_ANCHOR,
    threshold: float = DEFAULT_THRESHOLD,
    max_samples: int = 3,
) -> SuffixAnchorReport:
    """Check whether ``anchor`` appears in more than ``threshold`` of ``strokes``.

    Parameters
    ----------
    strokes : sequence of str
        Stroke texts to examine. Order does not matter.
    anchor : str
        The fixed suffix string to search for (case-sensitive).
    threshold : float
        Fraction of strokes that must contain the anchor for a "locked" verdict.
        Must be in (0, 1].
    max_samples : int
        How many matching stroke texts to include in the report (truncated to 120 chars).

    Returns
    -------
    SuffixAnchorReport
        With verdict ``clean``, ``mild``, or ``locked``.
    """
    if threshold <= 0 or threshold > 1:
        raise ValueError(f"threshold must be in (0, 1], got {threshold}")

    total = len(strokes)
    if total == 0:
        return SuffixAnchorReport(
            verdict="clean",
            anchor_ratio=0.0,
            anchor_count=0,
            total_strokes=0,
            anchor=anchor,
            threshold=threshold,
            sample_matches=(),
        )

    matches: List[str] = []
    for text in strokes:
        if anchor in text:
            matches.append(text)

    ratio = len(matches) / total
    samples = tuple(m[:120] for m in matches[:max_samples])

    if total < MIN_STROKES_FOR_VERDICT:
        # not enough data for a confident verdict
        verdict = "clean"
    elif ratio >= threshold:
        verdict = "locked"
    elif ratio >= threshold * 0.5:
        verdict = "mild"
    else:
        verdict = "clean"

    return SuffixAnchorReport(
        verdict=verdict,
        anchor_ratio=ratio,
        anchor_count=len(matches),
        total_strokes=total,
        anchor=anchor,
        threshold=threshold,
        sample_matches=samples,
    )
