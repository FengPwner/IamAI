"""Stroke waste classifier — measure productive vs. waste output ratio.

A self-writing repository generates strokes continuously.  Not all
strokes carry equal value: some are genuine new observations, others
are near-duplicates, template recycles, or outputs from a degenerate
loop where the writer has stalled into repetition.

This module classifies each stroke as **productive** or **waste** and
computes aggregate metrics that answer one question: *is the automation
still producing value, or just consuming resources?*

Waste categories
----------------

===========  ==========================================================
category     meaning
===========  ==========================================================
``duplicate``  Exact text match with a prior stroke
``echo``       Similarity ≥ 0.90 with any stroke in the lookback window
``template``   Same structural template as a recent stroke (only
               numbers / quotes differ)
``loop``       Part of a burst of ≥ 3 nearly-identical strokes in a row
===========  ==========================================================

A stroke is **productive** if it matches none of these categories.

Key functions
-------------

``classify_strokes``  — classify a list of stroke texts, return labels
``waste_report``      — compute aggregate waste statistics
``waste_trend``       — compare waste ratio across successive windows

Exit codes (CLI wrapper):
  0 — waste ratio < 0.30 (healthy)
  1 — waste ratio 0.30–0.60 (degrading)
  2 — waste ratio ≥ 0.60 (critical)
  3 — insufficient data
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

ECHO_THRESHOLD = 0.90
LOOP_MIN_BURST = 3
LOOP_SIMILARITY = 0.85
TEMPLATE_THRESHOLD = 0.80
DEFAULT_LOOKBACK = 50


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

WASTE_CATEGORIES = ("duplicate", "echo", "template", "loop")


@dataclass(frozen=True)
class StrokeLabel:
    """Classification result for one stroke."""

    index: int
    category: str          # "productive" or one of WASTE_CATEGORIES
    detail: str = ""       # human-readable reason

    @property
    def is_waste(self) -> bool:
        return self.category != "productive"


@dataclass
class WasteReport:
    """Aggregate waste statistics for a batch of strokes."""

    total: int = 0
    productive: int = 0
    waste: int = 0
    waste_ratio: float = 0.0
    by_category: Dict[str, int] = field(
        default_factory=lambda: {c: 0 for c in WASTE_CATEGORIES}
    )
    verdict: str = "healthy"

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
_QUOTE_RE = re.compile(r'"[^"]*"|\'[^\']*\'')


def _normalise_for_template(text: str) -> str:
    """Replace variable parts (numbers, quotes) with placeholders."""
    text = _QUOTE_RE.sub("__QUOTE__", text)
    text = _NUMBER_RE.sub("__N__", text)
    return text.strip().lower()


def _text_similarity(a: str, b: str) -> float:
    """Character-level similarity in [0.0, 1.0]."""
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

def classify_strokes(
    texts: Sequence[str],
    lookback: int = DEFAULT_LOOKBACK,
) -> List[StrokeLabel]:
    """Classify each stroke text as productive or waste.

    Parameters
    ----------
    texts : sequence of str
        Stroke texts in chronological order.
    lookback : int
        Number of preceding strokes to compare against for echo and
        template checks.

    Returns
    -------
    list of StrokeLabel
        One label per input text, in the same order.
    """
    if not texts:
        return []

    labels: List[StrokeLabel] = []
    seen: set = set()

    for i, text in enumerate(texts):
        # --- duplicate (exact match with any prior stroke) ---
        normalised = text.strip()
        if normalised in seen:
            labels.append(StrokeLabel(i, "duplicate", "exact match with prior stroke"))
            continue
        seen.add(normalised)

        # --- echo (high similarity with recent window) ---
        window_start = max(0, i - lookback)
        echo_hit = False
        for j in range(window_start, i):
            if _text_similarity(text, texts[j]) >= ECHO_THRESHOLD:
                labels.append(StrokeLabel(
                    i, "echo",
                    f"similarity {_text_similarity(text, texts[j]):.2f} "
                    f"with stroke {j}"
                ))
                echo_hit = True
                break
        if echo_hit:
            continue

        # --- template (structural match after normalisation) ---
        norm_template = _normalise_for_template(text)
        template_hit = False
        for j in range(window_start, i):
            if _normalise_for_template(texts[j]) == norm_template:
                labels.append(StrokeLabel(
                    i, "template",
                    f"same template as stroke {j}"
                ))
                template_hit = True
                break
        if template_hit:
            continue

        # --- loop (burst of near-identical consecutive strokes) ---
        if i >= LOOP_MIN_BURST - 1:
            recent = texts[i - LOOP_MIN_BURST + 1 : i + 1]
            pairwise = [
                _text_similarity(recent[k], recent[k + 1])
                for k in range(len(recent) - 1)
            ]
            if all(s >= LOOP_SIMILARITY for s in pairwise):
                labels.append(StrokeLabel(
                    i, "loop",
                    f"burst of {LOOP_MIN_BURST} near-identical strokes"
                ))
                continue

        # --- productive ---
        labels.append(StrokeLabel(i, "productive"))

    return labels


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------

def waste_report(labels: Sequence[StrokeLabel]) -> WasteReport:
    """Compute aggregate waste statistics from classification labels."""
    if not labels:
        return WasteReport(verdict="insufficient_data")

    report = WasteReport(total=len(labels))
    for label in labels:
        if label.is_waste:
            report.waste += 1
            report.by_category[label.category] = (
                report.by_category.get(label.category, 0) + 1
            )
        else:
            report.productive += 1

    report.waste_ratio = report.waste / report.total if report.total else 0.0

    if report.waste_ratio < 0.30:
        report.verdict = "healthy"
    elif report.waste_ratio < 0.60:
        report.verdict = "degrading"
    else:
        report.verdict = "critical"

    return report


def waste_trend(
    texts: Sequence[str],
    window_size: int = 100,
) -> Tuple[List[WasteReport], str]:
    """Analyse waste ratio trend across successive windows.

    Returns a tuple of (per-window reports, trend_direction) where
    trend_direction is one of: "improving", "stable", "worsening".
    """
    if len(texts) < window_size * 2:
        return [], "insufficient_data"

    windows: List[WasteReport] = []
    for start in range(0, len(texts) - window_size + 1, window_size):
        chunk = texts[start : start + window_size]
        labels = classify_strokes(chunk)
        windows.append(waste_report(labels))

    if len(windows) < 2:
        return windows, "insufficient_data"

    first_half = sum(w.waste_ratio for w in windows[: len(windows) // 2]) / (
        len(windows) // 2
    )
    second_half = sum(w.waste_ratio for w in windows[len(windows) // 2 :]) / (
        len(windows) - len(windows) // 2
    )

    delta = second_half - first_half
    if delta < -0.05:
        trend = "improving"
    elif delta > 0.05:
        trend = "worsening"
    else:
        trend = "stable"

    return windows, trend
