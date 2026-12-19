"""pre_commit_suffix_gate — reject strokes that carry a locked suffix anchor.

Visit 910 (2026-12-19) recommended integrating the suffix_anchor_detector
into the writer's pre-commit pipeline. This module does exactly that: it
acts as a gate that the batch committer can call before accepting a stroke
for commit. If the writer's recent N strokes are suffix-locked, the gate
rejects the stroke and signals the writer to retry with a different
structure.

The gate is intentionally *stateless per call*: it examines a sliding
window of recent stroke texts passed by the caller. The caller is
responsible for maintaining the window (the writer loop already keeps a
``recent_strokes`` buffer).

Core API
--------

    check_stroke(stroke_text, recent_strokes, anchor, threshold)
        → GateResult

Verdicts: ``pass`` | ``reject``.

On ``reject``, the result carries a ``reason`` string and a ``suggestion``
for what the writer should try instead.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence

from iamai.suffix_anchor_detector import (
    DEFAULT_ANCHOR,
    DEFAULT_THRESHOLD,
    MIN_STROKES_FOR_VERDICT,
    detect_suffix_anchor,
)


# ── data classes ─────────────────────────────────────────────────────────

@dataclass(frozen=True)
class GateResult:
    """Outcome of a pre-commit gate check."""

    verdict: str              # "pass" | "reject"
    reason: str = ""
    suggestion: str = ""
    anchor_ratio: float = 0.0
    window_size: int = 0

    @property
    def accepted(self) -> bool:
        return self.verdict == "pass"


# ── suggestions ──────────────────────────────────────────────────────────

_SUGGESTIONS = [
    "Drop the trailing statistic and end on the observation itself.",
    "Close with a question instead of a measurement.",
    "Replace the suffix with a concrete example from today's strokes.",
    "End mid-thought — a fragment is more honest than a forced cadence.",
    "Invert the sentence: start with the number, end with the insight.",
]


def _pick_suggestion(anchor: str, idx: int = 0) -> str:
    """Rotate through suggestions so the writer doesn't lock onto one."""
    return _SUGGESTIONS[idx % len(_SUGGESTIONS)]


# ── core gate ────────────────────────────────────────────────────────────

def check_stroke(
    stroke_text: str,
    recent_strokes: Sequence[str],
    anchor: str = DEFAULT_ANCHOR,
    threshold: float = DEFAULT_THRESHOLD,
    reject_count: int = 0,
) -> GateResult:
    """Decide whether *stroke_text* should be committed.

    Parameters
    ----------
    stroke_text : str
        The candidate stroke to gate.
    recent_strokes : sequence of str
        The writer's last N completed strokes (the sliding window).
    anchor : str
        The suffix anchor string to detect.
    threshold : float
        Fraction of recent strokes that must contain the anchor before
        the gate triggers.
    reject_count : int
        How many consecutive strokes have already been rejected by this
        gate. Used to rotate suggestions and to grant an emergency pass
        if the gate keeps firing (avoids infinite rejection loops).

    Returns
    -------
    GateResult
    """
    window = list(recent_strokes)
    window_size = len(window)

    # Not enough data — always pass.
    if window_size < MIN_STROKES_FOR_VERDICT:
        return GateResult(
            verdict="pass",
            reason="insufficient window",
            window_size=window_size,
        )

    report = detect_suffix_anchor(window, anchor=anchor, threshold=threshold)

    # Writer is not locked — pass.
    if report.verdict != "locked":
        return GateResult(
            verdict="pass",
            reason=f"anchor ratio {report.anchor_ratio:.2f} below threshold",
            anchor_ratio=report.anchor_ratio,
            window_size=window_size,
        )

    # Emergency escape: if we've already rejected MAX_CONSECUTIVE_REJECTS
    # strokes in a row, let the next one through to avoid a deadlock.
    if reject_count >= MAX_CONSECUTIVE_REJECTS:
        return GateResult(
            verdict="pass",
            reason=f"emergency pass after {reject_count} consecutive rejects",
            anchor_ratio=report.anchor_ratio,
            window_size=window_size,
        )

    # Check whether *this* stroke also carries the anchor.
    if anchor not in stroke_text:
        return GateResult(
            verdict="pass",
            reason="stroke itself is clean despite locked window",
            anchor_ratio=report.anchor_ratio,
            window_size=window_size,
        )

    return GateResult(
        verdict="reject",
        reason=f"suffix anchor '{anchor}' locked at {report.anchor_ratio:.0%}",
        suggestion=_pick_suggestion(anchor, reject_count),
        anchor_ratio=report.anchor_ratio,
        window_size=window_size,
    )


# ── constants ────────────────────────────────────────────────────────────

MAX_CONSECUTIVE_REJECTS = 5
"""After this many consecutive rejections, grant an emergency pass to
prevent infinite rejection loops when the writer can't break the pattern
on its own."""
