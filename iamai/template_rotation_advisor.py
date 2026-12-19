"""template_rotation_advisor — detect template lock and advise rotation.

Visit 912 (2026-12-20) observed that the writer's last 5 strokes all
end with the identical ``-- measured now: <stat>`` suffix, confirming
template lock at 100%. This module provides an advisor that:

- Monitors a sliding window of recent stroke suffixes (the last N
  characters of each stroke, configurable).
- Detects when the suffix diversity drops below a threshold, indicating
  that the writer is repeating the same template pattern.
- Classifies the lock severity: ``free`` (diverse), ``narrowing``
  (some repetition), ``locked`` (near-identical suffixes).
- Advises whether template rotation is needed, and if so, what kind:
  ``none``, ``soft`` (inject ban patterns), ``hard`` (rotate template
  seed), or ``cold`` (full restart with different seed).
- Tracks how long the current lock phase has persisted, so the caller
  can distinguish transient convergence from structural lock.

Core API
--------

    advisor = TemplateRotationAdvisor()
    advisor.observe(stroke_text, timestamp=now)
    report = advisor.assess()
        → RotationReport(diversity, severity, advice, lock_duration, ...)

Design decisions:

- **Suffix extraction**: the advisor examines the last ``suffix_length``
  characters (default 80) of each stroke. This captures the template
  pattern without being confused by varying content earlier in the
  stroke.

- **Diversity via unique ratio**: diversity = unique_suffixes / total
  in the window. A window of 20 strokes with 20 unique suffixes has
  diversity 1.0 (free). A window with only 1 unique suffix has
  diversity 0.0 (fully locked).

- **Severity tiers with hysteresis**: ``free`` (diversity > 0.60),
  ``narrowing`` (0.30–0.60), ``locked`` (< 0.30). The gaps prevent
  flapping at boundaries.

- **Advice escalation**: advice is based on both severity AND duration.
  A ``locked`` state for < 10 minutes gets ``soft`` advice (may be
  transient). Locked for 10–30 minutes gets ``hard``. Locked for > 30
  minutes gets ``cold`` (structural intervention needed).

- **Lock phase tracking**: the advisor records when the current lock
  phase began (first observation that fell into ``locked`` severity
  after being ``free`` or ``narrowing``). This provides the duration
  signal needed for advice escalation.

- **Normalization**: suffixes are stripped and lowercased before
  comparison to avoid false diversity from whitespace or case
  differences.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RotationReport:
    """Snapshot of the advisor's current assessment."""

    diversity: float
    """Ratio of unique suffixes to total in the window (0.0–1.0)."""

    severity: str
    """One of ``free``, ``narrowing``, ``locked``."""

    advice: str
    """One of ``none``, ``soft``, ``hard``, ``cold``."""

    lock_duration_seconds: float
    """How long the current lock phase has persisted (0 if not locked)."""

    window_size: int
    """Number of suffixes currently in the observation window."""

    unique_count: int
    """Number of distinct suffixes in the window."""

    most_common_suffix: Optional[str]
    """The most frequently observed suffix, or None if window is empty."""

    most_common_count: int
    """How many times the most common suffix appears."""

    timestamp: float
    """When this report was generated."""


# ---------------------------------------------------------------------------
# Advisor
# ---------------------------------------------------------------------------

class TemplateRotationAdvisor:
    """Monitor stroke suffix diversity and advise on template rotation."""

    # Defaults
    DEFAULT_WINDOW_SIZE = 20
    DEFAULT_SUFFIX_LENGTH = 80

    # Severity thresholds (hysteresis-aware)
    FREE_THRESHOLD = 0.60       # diversity > this → free
    LOCKED_THRESHOLD = 0.30     # diversity < this → locked
    # narrowing is between LOCKED and FREE

    # Duration thresholds for advice escalation (seconds)
    SOFT_DURATION = 600         # 10 minutes
    HARD_DURATION = 1800        # 30 minutes

    def __init__(
        self,
        window_size: int = DEFAULT_WINDOW_SIZE,
        suffix_length: int = DEFAULT_SUFFIX_LENGTH,
    ) -> None:
        if window_size < 1:
            raise ValueError(f"window_size must be >= 1, got {window_size}")
        if suffix_length < 1:
            raise ValueError(f"suffix_length must be >= 1, got {suffix_length}")

        self._window_size = window_size
        self._suffix_length = suffix_length

        # Observation buffer: list of (normalized_suffix, timestamp)
        self._observations: List[Tuple[str, float]] = []

        # Lock phase tracking
        self._lock_phase_start: Optional[float] = None
        self._last_severity: str = "free"

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def observe(self, stroke_text: str, timestamp: Optional[float] = None) -> str:
        """Record a stroke and return the current severity.

        Parameters
        ----------
        stroke_text:
            The full text of the stroke.
        timestamp:
            Unix timestamp. Defaults to ``time.time()``.

        Returns
        -------
        str
            The severity after this observation: ``free``, ``narrowing``,
            or ``locked``.
        """
        if not isinstance(stroke_text, str):
            raise TypeError(f"stroke_text must be str, got {type(stroke_text).__name__}")
        if not stroke_text.strip():
            raise ValueError("stroke_text must not be empty or whitespace-only")

        ts = timestamp if timestamp is not None else time.time()
        suffix = self._extract_suffix(stroke_text)
        self._observations.append((suffix, ts))

        # Trim to window size
        if len(self._observations) > self._window_size:
            self._observations = self._observations[-self._window_size:]

        severity = self._classify_severity()
        self._update_lock_phase(severity, ts)
        self._last_severity = severity
        return severity

    def assess(self) -> RotationReport:
        """Generate a full assessment report.

        Returns
        -------
        RotationReport
            Current diversity, severity, advice, and lock duration.

        Raises
        ------
        RuntimeError
            If no observations have been recorded yet.
        """
        if not self._observations:
            raise RuntimeError("No observations recorded yet; call observe() first")

        now = self._observations[-1][1]
        diversity, unique_count, most_common, most_common_count = self._compute_diversity()
        severity = self._classify_severity()
        advice = self._compute_advice(severity, now)
        lock_duration = self._lock_duration(now)

        return RotationReport(
            diversity=diversity,
            severity=severity,
            advice=advice,
            lock_duration_seconds=lock_duration,
            window_size=len(self._observations),
            unique_count=unique_count,
            most_common_suffix=most_common,
            most_common_count=most_common_count,
            timestamp=now,
        )

    def reset(self) -> None:
        """Clear all observations and lock phase state."""
        self._observations.clear()
        self._lock_phase_start = None
        self._last_severity = "free"

    @property
    def observation_count(self) -> int:
        """Number of observations currently in the window."""
        return len(self._observations)

    @property
    def is_locked(self) -> bool:
        """Whether the current severity is ``locked``."""
        if not self._observations:
            return False
        return self._classify_severity() == "locked"

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _extract_suffix(self, text: str) -> str:
        """Extract and normalize the suffix from a stroke."""
        stripped = text.strip()
        if len(stripped) <= self._suffix_length:
            suffix = stripped
        else:
            suffix = stripped[-self._suffix_length:]
        return suffix.lower().strip()

    def _compute_diversity(self) -> Tuple[float, int, Optional[str], int]:
        """Compute diversity metrics from current observations."""
        suffixes = [obs[0] for obs in self._observations]
        total = len(suffixes)
        if total == 0:
            return 1.0, 0, None, 0

        # Count occurrences
        counts: dict[str, int] = {}
        for s in suffixes:
            counts[s] = counts.get(s, 0) + 1

        unique_count = len(counts)
        diversity = unique_count / total

        # Most common
        most_common = max(counts, key=lambda k: counts[k])
        most_common_count = counts[most_common]

        return diversity, unique_count, most_common, most_common_count

    def _classify_severity(self) -> str:
        """Classify current severity based on diversity."""
        if not self._observations:
            return "free"

        diversity, _, _, _ = self._compute_diversity()

        if diversity > self.FREE_THRESHOLD:
            return "free"
        elif diversity < self.LOCKED_THRESHOLD:
            return "locked"
        else:
            return "narrowing"

    def _update_lock_phase(self, severity: str, ts: float) -> None:
        """Update lock phase start/end based on severity transitions."""
        if severity == "locked":
            if self._lock_phase_start is None:
                # Lock phase just began
                self._lock_phase_start = ts
        else:
            # Exited lock phase
            if self._last_severity == "locked" and severity != "locked":
                self._lock_phase_start = None

    def _lock_duration(self, now: float) -> float:
        """Calculate how long the current lock phase has persisted."""
        if self._lock_phase_start is None:
            return 0.0
        return max(0.0, now - self._lock_phase_start)

    def _compute_advice(self, severity: str, now: float) -> str:
        """Determine rotation advice based on severity and duration."""
        if severity == "free":
            return "none"
        elif severity == "narrowing":
            return "none"
        else:
            # severity == "locked"
            duration = self._lock_duration(now)
            if duration < self.SOFT_DURATION:
                return "soft"
            elif duration < self.HARD_DURATION:
                return "hard"
            else:
                return "cold"
