"""rejection_rate_tracker — monitor the pre-commit suffix gate's rejection rate.

Visit 911 (2026-12-20) recommended tracking rejection rates once the
pre_commit_suffix_gate is integrated into the batch committer. If the
rejection rate exceeds 30% of all strokes for more than an hour, the
gate is too aggressive or the writer has a deeper structural problem.

This module provides:

- A rolling-window tracker that accepts verdicts (pass/reject) one at a
  time and maintains a time-bounded history.
- A health signal derived from the rejection ratio over configurable
  windows: ``healthy`` | ``warning`` | ``critical``.
- Streak detection: how many consecutive rejections have occurred, and
  whether the current streak has breached the emergency escape threshold.
- An alert predicate: returns True when the rejection rate has been above
  the warning threshold for longer than a configurable dwell time.

The tracker is intentionally *stateful* — unlike the suffix gate itself,
which is stateless per call. The tracker is a long-lived object that
accumulates verdicts over the lifetime of a batch committer session.

Core API
--------

    tracker = RejectionRateTracker()
    tracker.record(verdict="reject", timestamp=now)
    report = tracker.snapshot()
        → RejectionReport(ratio, streak, health, alert, ...)

Design decisions:

- **Time-bounded windows**: the tracker keeps verdicts within a
  configurable retention period (default 2 hours). Older verdicts are
  pruned on each ``record()`` call. This prevents stale data from
  skewing the ratio after the writer recovers.

- **Health tiers**: ``healthy`` (ratio < 0.20), ``warning`` (0.20–0.30),
  ``critical`` (> 0.30). These thresholds are adjustable at construction
  time. The gap between healthy and warning exists to prevent flapping
  at the boundary.

- **Alert dwell time**: an alert fires only when the ratio has been
  above the warning threshold for at least ``alert_dwell_seconds``
  (default 3600 = 1 hour). This prevents transient spikes from
  triggering false alarms during the post-restart settling period.

- **Streak tracking**: the current consecutive rejection count is
  maintained incrementally. When the streak reaches the gate's
  ``MAX_CONSECUTIVE_REJECTS`` (5), the tracker flags it so the caller
  can decide whether to intervene.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import List, Optional, Sequence


# ── constants ────────────────────────────────────────────────────────────

DEFAULT_RETENTION_SECONDS = 7200      # 2 hours
DEFAULT_WARNING_THRESHOLD = 0.20      # 20% rejection rate
DEFAULT_CRITICAL_THRESHOLD = 0.30     # 30% rejection rate
DEFAULT_ALERT_DWELL_SECONDS = 3600    # 1 hour above warning before alert
DEFAULT_STREAK_LIMIT = 5              # matches MAX_CONSECUTIVE_REJECTS


# ── data classes ─────────────────────────────────────────────────────────

@dataclass(frozen=True)
class RejectionReport:
    """Point-in-time snapshot of rejection rate health."""

    ratio: float                    # rejection fraction over the window
    streak: int                     # current consecutive rejection count
    longest_streak: int             # longest streak seen in this session
    health: str                     # "healthy" | "warning" | "critical"
    alert: bool                     # True if warning threshold exceeded
                                    #   for longer than dwell time
    total_verdicts: int             # total verdicts in the window
    total_rejections: int           # rejections in the window
    window_seconds: float           # actual span of retained verdicts
    first_above_warning: Optional[float] = None   # epoch ts or None


@dataclass
class _Verdict:
    """Internal record of a single gate verdict."""
    verdict: str        # "pass" | "reject"
    timestamp: float    # epoch seconds


# ── tracker ──────────────────────────────────────────────────────────────

class RejectionRateTracker:
    """Stateful rolling-window tracker for pre-commit gate rejection rates.

    Parameters
    ----------
    retention_seconds : float
        How far back to keep verdicts. Default 2 hours.
    warning_threshold : float
        Rejection ratio that triggers ``warning`` health. Default 0.20.
    critical_threshold : float
        Rejection ratio that triggers ``critical`` health. Default 0.30.
    alert_dwell_seconds : float
        How long the ratio must stay above ``warning_threshold`` before
        ``alert`` fires. Default 3600 (1 hour).
    streak_limit : int
        Consecutive rejection count that flags a streak breach.
        Default 5 (matches MAX_CONSECUTIVE_REJECTS in the gate).
    """

    def __init__(
        self,
        retention_seconds: float = DEFAULT_RETENTION_SECONDS,
        warning_threshold: float = DEFAULT_WARNING_THRESHOLD,
        critical_threshold: float = DEFAULT_CRITICAL_THRESHOLD,
        alert_dwell_seconds: float = DEFAULT_ALERT_DWELL_SECONDS,
        streak_limit: int = DEFAULT_STREAK_LIMIT,
    ) -> None:
        if warning_threshold >= critical_threshold:
            raise ValueError(
                f"warning_threshold ({warning_threshold}) must be "
                f"less than critical_threshold ({critical_threshold})"
            )
        if not (0.0 <= warning_threshold <= 1.0):
            raise ValueError("warning_threshold must be in [0, 1]")
        if not (0.0 <= critical_threshold <= 1.0):
            raise ValueError("critical_threshold must be in [0, 1]")
        if retention_seconds <= 0:
            raise ValueError("retention_seconds must be positive")
        if alert_dwell_seconds < 0:
            raise ValueError("alert_dwell_seconds must be non-negative")

        self._retention = retention_seconds
        self._warning = warning_threshold
        self._critical = critical_threshold
        self._dwell = alert_dwell_seconds
        self._streak_limit = streak_limit

        self._verdicts: List[_Verdict] = []
        self._current_streak = 0
        self._longest_streak = 0
        self._first_above_warning: Optional[float] = None
        self._total_ever = 0          # lifetime count (not pruned)
        self._rejections_ever = 0

    # ── recording ────────────────────────────────────────────────────

    def record(self, verdict: str, timestamp: Optional[float] = None) -> None:
        """Record a gate verdict.

        Parameters
        ----------
        verdict : str
            ``"pass"`` or ``"reject"``.
        timestamp : float, optional
            Epoch seconds. Defaults to ``time.time()``.
        """
        if verdict not in ("pass", "reject"):
            raise ValueError(f"verdict must be 'pass' or 'reject', got {verdict!r}")

        ts = timestamp if timestamp is not None else time.time()
        self._verdicts.append(_Verdict(verdict=verdict, timestamp=ts))
        self._total_ever += 1

        if verdict == "reject":
            self._current_streak += 1
            self._rejections_ever += 1
            if self._current_streak > self._longest_streak:
                self._longest_streak = self._current_streak
            # start the dwell clock at the first rejection — even a
            # single reject pushes the ratio to 1.0, which is above
            # any warning threshold < 1.0.
            if self._first_above_warning is None:
                self._first_above_warning = ts
        else:
            self._current_streak = 0
            # recalculate window ratio after this pass; if it drops
            # below warning, clear the dwell clock.
            self._prune(ts)
            total = len(self._verdicts)
            rejections = sum(1 for v in self._verdicts if v.verdict == "reject")
            ratio = rejections / total if total > 0 else 0.0
            if ratio < self._warning:
                self._first_above_warning = None
            return  # already pruned above

        self._prune(ts)

    def record_batch(
        self,
        verdicts: Sequence[str],
        base_timestamp: Optional[float] = None,
        interval: float = 15.0,
    ) -> None:
        """Record multiple verdicts at once, spaced by ``interval`` seconds.

        Useful for replaying a log of historical verdicts.
        """
        base = base_timestamp if base_timestamp is not None else time.time()
        for i, v in enumerate(verdicts):
            self.record(v, timestamp=base + i * interval)

    # ── querying ─────────────────────────────────────────────────────

    def snapshot(self, now: Optional[float] = None) -> RejectionReport:
        """Return a point-in-time report based on currently retained verdicts."""
        current_time = now if now is not None else time.time()
        self._prune(current_time)

        total = len(self._verdicts)
        rejections = sum(1 for v in self._verdicts if v.verdict == "reject")
        ratio = rejections / total if total > 0 else 0.0

        health = self._classify_health(ratio)
        self._update_first_above_warning(ratio, current_time)
        alert = self._check_alert(current_time)

        if total >= 2:
            span = self._verdicts[-1].timestamp - self._verdicts[0].timestamp
        else:
            span = 0.0

        return RejectionReport(
            ratio=ratio,
            streak=self._current_streak,
            longest_streak=self._longest_streak,
            health=health,
            alert=alert,
            total_verdicts=total,
            total_rejections=rejections,
            window_seconds=span,
            first_above_warning=self._first_above_warning,
        )

    def reset(self) -> None:
        """Clear all state. Useful between batch committer sessions."""
        self._verdicts.clear()
        self._current_streak = 0
        self._longest_streak = 0
        self._first_above_warning = None

    @property
    def lifetime_total(self) -> int:
        """Total verdicts ever recorded (not pruned by retention)."""
        return self._total_ever

    @property
    def lifetime_rejections(self) -> int:
        """Total rejections ever recorded."""
        return self._rejections_ever

    # ── internals ────────────────────────────────────────────────────

    def _prune(self, now: float) -> None:
        """Remove verdicts older than the retention window."""
        cutoff = now - self._retention
        # bisect would be faster but the list is small (< 500 in 2 hours
        # at 15-second cadence) and this keeps the code transparent.
        self._verdicts = [v for v in self._verdicts if v.timestamp > cutoff]

    def _classify_health(self, ratio: float) -> str:
        """Map a rejection ratio to a health tier."""
        if ratio >= self._critical:
            return "critical"
        if ratio >= self._warning:
            return "warning"
        return "healthy"

    def _update_first_above_warning(self, ratio: float, now: float) -> None:
        """Clear dwell clock if ratio has dropped below warning.

        The clock is *set* at record time (in ``record()``) so that it
        points to the verdict that first crossed the threshold, not to
        the snapshot time. Here we only clear it when the ratio drops
        back below warning.
        """
        if ratio < self._warning:
            self._first_above_warning = None

    def _check_alert(self, now: float) -> bool:
        """Fire alert if ratio has been above warning for dwell time."""
        if self._first_above_warning is None:
            return False
        return (now - self._first_above_warning) >= self._dwell

    @property
    def streak_breached(self) -> bool:
        """True when the current streak has reached the gate's limit."""
        return self._current_streak >= self._streak_limit
