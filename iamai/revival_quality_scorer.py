"""revival_quality_scorer — evaluate how well a writer revival performed.

When the writer process stalls and is restarted, the raw fact of "process
is running again" does not mean the system has recovered.  A zombie restart
that emits no strokes for twenty minutes is technically alive but
functionally dead.

This module scores a revival along four independent axes and combines
them into a single 0–1 quality score with a human-readable verdict.

Axes
----

1. **warmup_latency** — seconds between restart time and first new stroke.
   Lower is better.  Scoring saturates at ``max_warmup`` seconds.

2. **cadence_recovery** — ratio of observed post-restart mean interval to
   the expected cadence.  A ratio of 1.0 is perfect; >1 means the writer
   is slower than expected.  Score = ``1 - clamp((ratio - 1) / (max_ratio - 1), 0, 1)``.

3. **sustainability** — fraction of expected observation window that
   actually produced strokes before the next stall (or end of window).
   Score = ``clamp(active_span / expected_span, 0, 1)``.

4. **diversity** — fraction of post-restart strokes that are *not*
   near-duplicates of each other (using a simple trigram Jaccard check).
   A revival that produces only the same aphorism on repeat is hollow.
   Score = ``1 - duplicate_ratio``.

Composite::

    score = w_warmup   * warmup_score
          + w_cadence  * cadence_score
          + w_sustain  * sustain_score
          + w_diverse  * diversity_score

Verdicts
========

==========  =================================================
verdict     meaning
==========  =================================================
excellent   score >= 0.85 — clean restart, cadence restored
good        0.65–0.85 — minor warm-up delay but self-correcting
fair        0.40–0.65 — slow recovery, may need monitoring
poor        < 0.40 — revival failed or produced only noise
==========  =================================================

Usage::

    from iamai.revival_quality_scorer import score_revival

    result = score_revival(
        restart_time=datetime(2026, 12, 16, 6, 0, 0),
        stroke_timestamps=[
            datetime(2026, 12, 16, 6, 0, 18),
            datetime(2026, 12, 16, 6, 0, 33),
            datetime(2026, 12, 16, 6, 0, 48),
            # ...
        ],
        stroke_texts=["a repo that accumulates...", ...],
        expected_cadence=15,
    )
    print(result.score)    # 0.72
    print(result.verdict)  # "good"
    print(result.summary)  # "revival good: warmup 18s, cadence 1.1x, ..."
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Sequence


# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------

DEFAULT_EXPECTED_CADENCE = 15        # seconds between strokes
DEFAULT_MAX_WARMUP = 300             # warmup saturates at 5 minutes
DEFAULT_MAX_RATIO = 4.0              # cadence ratio saturation point
DEFAULT_OBSERVATION_WINDOW = 1800    # look at first 30 minutes post-restart
DEFAULT_DEDUP_THRESHOLD = 0.65       # trigram Jaccard threshold for "duplicate"
DEFAULT_MIN_STROKES_FOR_CADENCE = 3  # need at least 3 strokes to measure cadence

# Weights (must sum to 1.0)
DEFAULT_W_WARMUP = 0.20
DEFAULT_W_CADENCE = 0.30
DEFAULT_W_SUSTAIN = 0.25
DEFAULT_W_DIVERSITY = 0.25

# Verdict thresholds
_VERDICT_THRESHOLDS: list[tuple[float, str]] = [
    (0.40, "poor"),
    (0.65, "fair"),
    (0.85, "good"),
]
_VERDICT_EXCELLENT = "excellent"

# Helpers for text normalisation
STATS_PATTERN = re.compile(r"\s*at this moment:.*$", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _classify(score: float) -> str:
    for threshold, label in _VERDICT_THRESHOLDS:
        if score < threshold:
            return label
    return _VERDICT_EXCELLENT


def _normalise(text: str) -> str:
    """Lowercase, collapse whitespace, strip trailing stats."""
    t = text.lower().strip()
    t = STATS_PATTERN.sub("", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def _trigrams(text: str) -> set[str]:
    s = _normalise(text)
    if len(s) < 3:
        return {s} if s else set()
    return {s[i:i + 3] for i in range(len(s) - 2)}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def _count_near_duplicates(texts: Sequence[str], threshold: float) -> int:
    """Count how many texts are near-duplicates of an earlier text."""
    trigram_sets = [_trigrams(t) for t in texts]
    dupes = 0
    for i in range(1, len(trigram_sets)):
        for j in range(i):
            if _jaccard(trigram_sets[i], trigram_sets[j]) >= threshold:
                dupes += 1
                break  # only count once per stroke
    return dupes


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RevivalQualityResult:
    """Outcome of a single revival-quality assessment."""

    score: float                               # 0.0–1.0 composite
    verdict: str                               # excellent | good | fair | poor
    axes: Dict[str, float] = field(default_factory=dict)
    warmup_seconds: float = 0.0
    cadence_ratio: float = 0.0
    sustain_fraction: float = 0.0
    diversity_fraction: float = 0.0
    n_strokes: int = 0
    summary: str = ""

    @property
    def is_healthy(self) -> bool:
        return self.verdict in ("excellent", "good")

    @property
    def needs_attention(self) -> bool:
        return self.verdict in ("fair", "poor")


# ---------------------------------------------------------------------------
# Scoring functions (one per axis)
# ---------------------------------------------------------------------------


def warmup_score(
    restart_time: datetime,
    first_stroke: Optional[datetime],
    max_warmup: float = DEFAULT_MAX_WARMUP,
) -> float:
    """Score the warm-up latency.  Returns 0.0 if no stroke arrived."""
    if first_stroke is None:
        return 0.0
    elapsed = (first_stroke - restart_time).total_seconds()
    if elapsed < 0:
        elapsed = 0.0
    return 1.0 - _clamp(elapsed / max_warmup, 0.0, 1.0)


def cadence_score(
    timestamps: Sequence[datetime],
    expected_cadence: float = DEFAULT_EXPECTED_CADENCE,
    max_ratio: float = DEFAULT_MAX_RATIO,
    min_strokes: int = DEFAULT_MIN_STROKES_FOR_CADENCE,
) -> tuple[float, float]:
    """Score cadence recovery.  Returns (score, ratio)."""
    if len(timestamps) < min_strokes:
        return 0.0, 0.0
    sorted_ts = sorted(timestamps)
    intervals = [
        (sorted_ts[i + 1] - sorted_ts[i]).total_seconds()
        for i in range(len(sorted_ts) - 1)
    ]
    mean_interval = sum(intervals) / len(intervals)
    ratio = mean_interval / expected_cadence if expected_cadence > 0 else 0.0
    if ratio < 1.0:
        ratio = 1.0  # faster than expected is fine
    score = 1.0 - _clamp((ratio - 1.0) / (max_ratio - 1.0), 0.0, 1.0)
    return score, ratio


def sustainability_score(
    restart_time: datetime,
    timestamps: Sequence[datetime],
    observation_window: float = DEFAULT_OBSERVATION_WINDOW,
) -> float:
    """Fraction of observation window that produced strokes."""
    if not timestamps:
        return 0.0
    last = max(timestamps)
    active_span = (last - restart_time).total_seconds()
    return _clamp(active_span / observation_window, 0.0, 1.0)


def diversity_score(
    texts: Sequence[str],
    threshold: float = DEFAULT_DEDUP_THRESHOLD,
) -> float:
    """Fraction of strokes that are NOT near-duplicates."""
    if not texts:
        return 0.0
    if len(texts) == 1:
        return 1.0
    dupes = _count_near_duplicates(texts, threshold)
    return 1.0 - (dupes / len(texts))


# ---------------------------------------------------------------------------
# Composite scorer
# ---------------------------------------------------------------------------


def score_revival(
    restart_time: datetime,
    stroke_timestamps: Sequence[datetime],
    stroke_texts: Optional[Sequence[str]] = None,
    expected_cadence: float = DEFAULT_EXPECTED_CADENCE,
    max_warmup: float = DEFAULT_MAX_WARMUP,
    max_ratio: float = DEFAULT_MAX_RATIO,
    observation_window: float = DEFAULT_OBSERVATION_WINDOW,
    dedup_threshold: float = DEFAULT_DEDUP_THRESHOLD,
    weights: Optional[Dict[str, float]] = None,
) -> RevivalQualityResult:
    """Evaluate the quality of a writer revival.

    Parameters
    ----------
    restart_time : datetime
        When the writer process was restarted.
    stroke_timestamps : sequence of datetime
        Timestamps of strokes produced after the restart.
    stroke_texts : sequence of str, optional
        Text content of those strokes (for diversity check).
        If omitted, diversity axis scores 1.0 (assumed diverse).
    expected_cadence : float
        Expected seconds between strokes.
    max_warmup : float
        Warm-up seconds at which score saturates at 0.
    max_ratio : float
        Cadence ratio at which cadence score saturates at 0.
    observation_window : float
        How many seconds post-restart to consider.
    dedup_threshold : float
        Jaccard threshold for near-duplicate detection.
    weights : dict, optional
        Override default weights.  Keys: warmup, cadence, sustain, diversity.
    """
    w = {
        "warmup": DEFAULT_W_WARMUP,
        "cadence": DEFAULT_W_CADENCE,
        "sustain": DEFAULT_W_SUSTAIN,
        "diversity": DEFAULT_W_DIVERSITY,
    }
    if weights:
        w.update(weights)

    # Filter to observation window
    window_end = restart_time + timedelta(seconds=observation_window)
    in_window = [t for t in stroke_timestamps if restart_time <= t <= window_end]

    # Axis 1: warmup
    first = min(in_window) if in_window else None
    ws = warmup_score(restart_time, first, max_warmup)
    warmup_secs = (first - restart_time).total_seconds() if first else 0.0

    # Axis 2: cadence
    cs, ratio = cadence_score(in_window, expected_cadence, max_ratio)

    # Axis 3: sustainability
    ss = sustainability_score(restart_time, in_window, observation_window)

    # Axis 4: diversity
    if not in_window:
        ds = 0.0  # no strokes → no diversity
    elif stroke_texts and len(stroke_texts) == len(stroke_timestamps):
        in_window_texts = [
            txt for ts, txt in zip(stroke_timestamps, stroke_texts)
            if restart_time <= ts <= window_end
        ]
        ds = diversity_score(in_window_texts, dedup_threshold)
    else:
        ds = 1.0  # assume diverse if no texts provided

    # Composite
    total = (
        w["warmup"] * ws
        + w["cadence"] * cs
        + w["sustain"] * ss
        + w["diversity"] * ds
    )
    verdict = _classify(total)

    # Summary
    parts = [
        f"warmup {warmup_secs:.0f}s",
        f"cadence {ratio:.1f}x" if ratio > 0 else "cadence n/a",
        f"sustain {ss:.0%}",
        f"diversity {ds:.0%}",
    ]
    summary = f"revival {verdict}: {', '.join(parts)} ({len(in_window)} strokes)"

    return RevivalQualityResult(
        score=round(total, 4),
        verdict=verdict,
        axes={"warmup": round(ws, 4), "cadence": round(cs, 4),
              "sustain": round(ss, 4), "diversity": round(ds, 4)},
        warmup_seconds=round(warmup_secs, 1),
        cadence_ratio=round(ratio, 2),
        sustain_fraction=round(ss, 4),
        diversity_fraction=round(ds, 4),
        n_strokes=len(in_window),
        summary=summary,
    )


# ---------------------------------------------------------------------------
# Summary formatter
# ---------------------------------------------------------------------------


def revival_quality_report(result: RevivalQualityResult) -> str:
    """Return a multi-line human-readable report."""
    lines = [
        f"Revival Quality: {result.verdict.upper()} (score={result.score:.2f})",
        f"  Strokes in window : {result.n_strokes}",
        f"  Warm-up latency   : {result.warmup_seconds:.0f}s",
        f"  Cadence ratio     : {result.cadence_ratio:.2f}x" if result.cadence_ratio > 0
        else "  Cadence ratio     : n/a (insufficient strokes)",
        f"  Sustainability    : {result.sustain_fraction:.0%}",
        f"  Diversity         : {result.diversity_fraction:.0%}",
        f"  Axis scores       : {result.axes}",
    ]
    if result.needs_attention:
        lines.append("  ⚠ Revival needs attention — consider manual intervention.")
    return "\n".join(lines)
