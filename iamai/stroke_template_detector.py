"""stroke_template_detector — detect when a writer rotates through fixed sentence
skeletons, only varying numeric values.

The content_loop_detector finds periodic *kind* sequences (note → thought → devlog →
note …). The freshness_monitor checks trigram overlap. Neither catches the case where
every stroke is a different sentence drawn from a small pool of **templates** with
only the numbers swapped out.

This module strips digits (and surrounding whitespace) from each stroke body, then
looks for duplicate skeletons in a sliding window. When the same 5–10 skeletons
cycle in rotation, that's a template loop.

Core functions
--------------

    strip_numbers(text)       remove digit runs, normalise whitespace
    extract_skeletons(strokes) list of skeletons from stroke dicts
    detect_template_loop(skeletons, ...)  returns TemplateLoopReport

Verdicts: ``none`` | ``mild`` | ``moderate`` | ``severe``.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

# ── defaults ─────────────────────────────────────────────────────────────

DEFAULT_WINDOW = 60              # how many recent strokes to examine
DEFAULT_MIN_REPEAT = 3           # a skeleton must appear ≥ this many times to count
DEFAULT_LOOP_RATIO = 0.60       # fraction of window that must be "looping" skeletons
MIN_BODY_WORDS = 4               # strokes shorter than this are skipped


# ── data classes ─────────────────────────────────────────────────────────

@dataclass(frozen=True)
class TemplateLoopReport:
    """Result of a template-loop analysis."""
    has_loop: bool
    severity: str                # "none" | "mild" | "moderate" | "severe"
    loop_ratio: float            # fraction of strokes that match a looping skeleton
    unique_skeletons: int        # distinct skeletons in the window
    looping_skeletons: Tuple[str, ...]  # the repeating templates
    total_strokes: int           # strokes examined
    confidence: float            # 0.0–1.0

    @property
    def verdict(self) -> str:
        return self.severity


# ── core helpers ─────────────────────────────────────────────────────────

def strip_numbers(text: str) -> str:
    """Remove digit runs and collapse whitespace.

    >>> strip_numbers("7625 strokes written so far into 2788 files")
    'strokes written so far into files'
    >>> strip_numbers("commit 1544: the count of times")
    'commit : the count of times'
    >>> strip_numbers("")
    ''
    """
    stripped = re.sub(r"\d+", "", text)
    return re.sub(r"\s+", " ", stripped).strip()


def _word_count(text: str) -> int:
    return len(text.split()) if text.strip() else 0


def extract_skeletons(
    strokes: Sequence[dict],
    body_key: str = "text",
    min_words: int = MIN_BODY_WORDS,
) -> List[str]:
    """Convert a sequence of stroke dicts into skeleton strings.

    Short strokes (fewer than *min_words*) are skipped so that single-word
    category labels don't create false positives.
    """
    skeletons: List[str] = []
    for s in strokes:
        body = s.get(body_key, "")
        if _word_count(body) < min_words:
            continue
        skeletons.append(strip_numbers(body))
    return skeletons


# ── loop detection ───────────────────────────────────────────────────────

def detect_template_loop(
    skeletons: Sequence[str],
    *,
    window: int = DEFAULT_WINDOW,
    min_repeat: int = DEFAULT_MIN_REPEAT,
    loop_ratio: float = DEFAULT_LOOP_RATIO,
) -> TemplateLoopReport:
    """Analyse a sequence of skeletons for template rotation.

    Parameters
    ----------
    skeletons : sequence of str
        Output of ``extract_skeletons``.
    window : int
        How many of the most recent skeletons to examine.
    min_repeat : int
        Minimum occurrences for a skeleton to be considered "looping".
    loop_ratio : float
        Fraction of the window that must consist of looping skeletons
        before we declare a loop.

    Returns
    -------
    TemplateLoopReport
    """
    recent = list(skeletons[-window:])
    if not recent:
        return TemplateLoopReport(
            has_loop=False,
            severity="none",
            loop_ratio=0.0,
            unique_skeletons=0,
            looping_skeletons=(),
            total_strokes=0,
            confidence=0.0,
        )

    counts = Counter(recent)
    unique = len(counts)
    looping = tuple(s for s, c in counts.items() if c >= min_repeat)
    looping_count = sum(c for s, c in counts.items() if c >= min_repeat)
    ratio = looping_count / len(recent) if recent else 0.0

    has_loop = ratio >= loop_ratio and len(looping) >= 1
    severity = _classify_severity(ratio, has_loop)
    confidence = _compute_confidence(ratio, unique, looping, len(recent))

    return TemplateLoopReport(
        has_loop=has_loop,
        severity=severity,
        loop_ratio=round(ratio, 4),
        unique_skeletons=unique,
        looping_skeletons=looping,
        total_strokes=len(recent),
        confidence=round(confidence, 4),
    )


def _classify_severity(ratio: float, has_loop: bool) -> str:
    if not has_loop:
        return "none"
    if ratio >= 0.90:
        return "severe"
    if ratio >= 0.75:
        return "moderate"
    return "mild"


def _compute_confidence(
    ratio: float,
    unique: int,
    looping: tuple,
    total: int,
) -> float:
    """Blend loop_ratio, skeleton scarcity, and sample size into 0–1 score."""
    if total < 5 or not looping:
        return 0.0
    # ratio component: how much of the window is loop
    r_score = min(ratio / 0.90, 1.0)
    # scarcity component: fewer unique skeletons = more suspicious
    scarcity = 1.0 - min(unique / max(total * 0.5, 1), 1.0)
    # size component: more data = more confidence
    size = min(total / 30.0, 1.0)
    return round(0.50 * r_score + 0.30 * scarcity + 0.20 * size, 4)


# ── convenience ──────────────────────────────────────────────────────────

def template_report(
    strokes: Sequence[dict],
    *,
    body_key: str = "text",
    window: int = DEFAULT_WINDOW,
) -> TemplateLoopReport:
    """One-call helper: strokes in, report out."""
    skeletons = extract_skeletons(strokes, body_key=body_key)
    return detect_template_loop(skeletons, window=window)


def template_summary(report: TemplateLoopReport) -> str:
    """Human-readable one-liner."""
    if not report.has_loop:
        return f"no template loop detected ({report.unique_skeletons} unique skeletons across {report.total_strokes} strokes)"
    return (
        f"{report.severity} template loop: {len(report.looping_skeletons)} cycling templates "
        f"cover {report.loop_ratio:.0%} of last {report.total_strokes} strokes "
        f"(confidence {report.confidence:.2f})"
    )
