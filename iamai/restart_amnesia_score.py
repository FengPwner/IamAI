#!/usr/bin/env python3
"""restart_amnesia_score — did the restart actually stick?

A restart that dies again within two minutes didn't fix anything.  A
restart that runs for an hour and then gets OOM-killed by the host is a
different animal entirely — the fix worked, the environment just caught
up with it.

This module scores restart quality on a 0–100 scale by combining three
signals:

1. **Survival time** — how long the new PID stayed alive before dying
   (or ``now`` if still running).  Longer is better; capped at a
   configurable "settled" threshold (default 1800 s).

2. **Warmup latency** — seconds from restart to first productive stroke.
   A process that sits idle for 300 s before writing anything is burning
   wall-clock time.  Zero if the first stroke arrived within the
   grace window (default 60 s).

3. **Repeat failure** — whether the same failure reason appears in the
   next death event.  If the writer was reclaimed and the new PID is
   also reclaimed within the observation window, that's a strong
   signal the restart didn't help.

Scoring formula
---------------

  survival_weight  = 0.50
  warmup_weight    = 0.30
  repeat_weight    = 0.20

  survival_score  = min(survival_secs / settled_threshold, 1.0) * 100
  warmup_score    = max(0, (grace_secs - warmup_secs) / grace_secs) * 100
                    (100 if warmup_secs <= grace_secs)
  repeat_score    = 0 if same failure reason within window, else 100

  final = survival_weight * survival_score
        + warmup_weight  * warmup_score
        + repeat_weight  * repeat_score

Verdict bands
-------------

=========  =====  ================================================
band       range  meaning
=========  =====  ================================================
settled    80–100 restart worked; process healthy
recovered  60–79  restart worked but warmup was slow
fragile    40–59  process alive but showing weakness
amnesiac   20–39  restart mostly forgot its purpose
crashed     0–19  restart died quickly or repeated the same failure
=========  =====  ================================================

Public API
----------

- ``RestartEvent``          — dataclass for one restart record
- ``AmnesiaSample``         — frozen result of scoring one restart
- ``AmnesiaConfig``         — tunable thresholds
- ``score_restart(event, next_event?, strokes_after?, now?)`` → AmnesiaSample
- ``format_sample(s)``      — one-line human summary
- ``classify_band(score)``  — band label from numeric score
"""

from __future__ import annotations

import dataclasses
import math
from typing import List, Optional


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class RestartEvent:
    """One recorded restart event.

    Parameters
    ----------
    pid : int
        OS process ID of the new process.
    started_at : float
        Unix timestamp when the process was started.
    stopped_at : Optional[float]
        Unix timestamp when the process died, or ``None`` if still running.
    reason : str
        Free-text reason for the restart (e.g. ``"reclaimed"``, ``"oom"``).
    """

    pid: int
    started_at: float
    stopped_at: Optional[float] = None
    reason: str = "unknown"

    def survival_secs(self, now: Optional[float] = None) -> float:
        """Seconds the process was (or has been) alive."""
        end = self.stopped_at if self.stopped_at is not None else (now or self.started_at)
        return max(0.0, end - self.started_at)


@dataclasses.dataclass(frozen=True)
class AmnesiaConfig:
    """Tunable thresholds for the amnesia score.

    Parameters
    ----------
    settled_threshold : float
        Seconds of survival that counts as "fully settled" (default 1800).
    warmup_grace : float
        Seconds allowed for the first productive stroke (default 60).
    repeat_window : float
        Seconds after restart in which a same-reason death counts as
        repeat failure (default 600).
    survival_weight : float
        Weight for the survival component (default 0.50).
    warmup_weight : float
        Weight for the warmup component (default 0.30).
    repeat_weight : float
        Weight for the repeat-failure component (default 0.20).
    """

    settled_threshold: float = 1800.0
    warmup_grace: float = 60.0
    repeat_window: float = 600.0
    survival_weight: float = 0.50
    warmup_weight: float = 0.30
    repeat_weight: float = 0.20


@dataclasses.dataclass(frozen=True)
class AmnesiaSample:
    """Result of scoring one restart.

    Parameters
    ----------
    pid : int
        Process that was scored.
    score : float
        Composite score 0–100.
    survival_score : float
        Survival sub-score 0–100.
    warmup_score : float
        Warmup sub-score 0–100.
    repeat_score : float
        Repeat-failure sub-score 0–100.
    survival_secs : float
        Actual survival time used in calculation.
    warmup_secs : float
        Seconds to first stroke (``float('inf')`` if none observed).
    repeated_failure : bool
        Whether the same failure reason recurred.
    band : str
        Verdict label (settled / recovered / fragile / amnesiac / crashed).
    reason : str
        Restart reason from the event.
    """

    pid: int
    score: float
    survival_score: float
    warmup_score: float
    repeat_score: float
    survival_secs: float
    warmup_secs: float
    repeated_failure: bool
    band: str
    reason: str


# ---------------------------------------------------------------------------
# Band classification
# ---------------------------------------------------------------------------

_BANDS = [
    (80, "settled"),
    (60, "recovered"),
    (40, "fragile"),
    (20, "amnesiac"),
    (0, "crashed"),
]


def classify_band(score: float) -> str:
    """Return the verdict band for a numeric score.

    >>> classify_band(95)
    'settled'
    >>> classify_band(60)
    'recovered'
    >>> classify_band(0)
    'crashed'
    """
    for threshold, label in _BANDS:
        if score >= threshold:
            return label
    return "crashed"


# ---------------------------------------------------------------------------
# Core scoring
# ---------------------------------------------------------------------------

def _compute_survival_score(secs: float, cfg: AmnesiaConfig) -> float:
    return min(secs / cfg.settled_threshold, 1.0) * 100.0


def _compute_warmup_score(warmup_secs: float, cfg: AmnesiaConfig) -> float:
    if warmup_secs <= cfg.warmup_grace:
        return 100.0
    # linear decay: at 2× grace the score is 0
    overshoot = warmup_secs - cfg.warmup_grace
    return max(0.0, (1.0 - overshoot / cfg.warmup_grace) * 100.0)


def _compute_repeat_score(repeated: bool) -> float:
    return 0.0 if repeated else 100.0


def _find_warmup_secs(
    started_at: float,
    strokes_after: Optional[List[float]],
) -> float:
    """Seconds from restart to first stroke, or inf if no strokes."""
    if not strokes_after:
        return float("inf")
    # find the first stroke at or after the restart time
    for ts in sorted(strokes_after):
        if ts >= started_at:
            return ts - started_at
    return float("inf")


def score_restart(
    event: RestartEvent,
    next_event: Optional[RestartEvent] = None,
    strokes_after: Optional[List[float]] = None,
    now: Optional[float] = None,
    config: Optional[AmnesiaConfig] = None,
) -> AmnesiaSample:
    """Score the quality of a single restart.

    Parameters
    ----------
    event : RestartEvent
        The restart to evaluate.
    next_event : RestartEvent, optional
        The *next* restart event (if the process died and was restarted
        again).  Used to detect repeat failures.
    strokes_after : list of float, optional
        Timestamps of strokes produced after this restart.  Used to
        compute warmup latency.
    now : float, optional
        Current Unix time.  Defaults to ``event.started_at`` if omitted
        (useful only for still-running processes).
    config : AmnesiaConfig, optional
        Override default thresholds.

    Returns
    -------
    AmnesiaSample
    """
    cfg = config or AmnesiaConfig()

    surv = event.survival_secs(now)
    surv_score = _compute_survival_score(surv, cfg)

    warmup = _find_warmup_secs(event.started_at, strokes_after)
    warm_score = _compute_warmup_score(warmup, cfg)

    repeated = False
    if next_event is not None:
        gap = next_event.started_at - event.started_at
        if gap <= cfg.repeat_window and next_event.reason == event.reason:
            repeated = True
    rep_score = _compute_repeat_score(repeated)

    composite = (
        cfg.survival_weight * surv_score
        + cfg.warmup_weight * warm_score
        + cfg.repeat_weight * rep_score
    )
    composite = round(composite, 2)

    band = classify_band(composite)

    return AmnesiaSample(
        pid=event.pid,
        score=composite,
        survival_score=round(surv_score, 2),
        warmup_score=round(warm_score, 2),
        repeat_score=round(rep_score, 2),
        survival_secs=round(surv, 2),
        warmup_secs=round(warmup, 2) if warmup != float("inf") else float("inf"),
        repeated_failure=repeated,
        band=band,
        reason=event.reason,
    )


def format_sample(s: AmnesiaSample) -> str:
    """One-line human summary of an amnesia sample.

    >>> format_sample(AmnesiaSample(
    ...     pid=100, score=85.0, survival_score=100.0,
    ...     warmup_score=70.0, repeat_score=100.0,
    ...     survival_secs=1900.0, warmup_secs=18.0,
    ...     repeated_failure=False, band='settled', reason='reclaimed'))
    'pid 100: settled (85.0) — survived 1900s, warmup 18s, no repeat'
    """
    warmup_str = f"{s.warmup_secs:.0f}s" if s.warmup_secs != float("inf") else "none"
    repeat_str = "repeat!" if s.repeated_failure else "no repeat"
    return (
        f"pid {s.pid}: {s.band} ({s.score:.1f}) — "
        f"survived {s.survival_secs:.0f}s, warmup {warmup_str}, {repeat_str}"
    )
