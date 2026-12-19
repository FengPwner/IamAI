"""caretaker_visit_yield — measure whether caretaker visits produce real artifacts.

Visit 913 (2026-12-20) recommended tracking visit ROI: with 913
consecutive visits logged, the question is no longer *whether* the
caretaker shows up, but *what the caretaker actually delivers* when
they arrive. Many visits produce only observational notes — documenting
a stall, recording a restart, noting a pattern — without implementing
any structural improvement. This module quantifies that ratio.

The yield signal matters because a caretaker that only observes is a
monitor, not an improver. If the yield drops below a threshold, the
caretaker protocol itself needs intervention: either the visit
instructions need to mandate implementation, or the visit frequency
should decrease in favor of fewer, higher-impact visits.

Core concepts:

- **Artifact types**: each visit is scored by what it produced.
  ``code_module`` (new .py in iamai/), ``tests`` (new test file),
  ``note`` (caretaker visit note in notes/), ``tooling`` (changes to
  tools/ or scripts/), ``docs`` (updates to docs/).
- **Yield classification**: ``productive`` (code_module or tests),
  ``observational`` (note only), ``empty`` (no recorded artifact).
- **Rolling yield ratio**: over a configurable window, what fraction
  of visits were productive. A ratio below the threshold signals
  caretaker fatigue or protocol drift.
- **Streak tracking**: how many consecutive visits were observational.
  Long observational streaks suggest the caretaker has stopped
  implementing and is only monitoring — exactly the pattern that
  leads to the midnight reclamation clustering seen in visits 911-913.

Core API
--------

    tracker = CaretakerVisitYield()
    tracker.record(visit=914, artifacts={"code_module", "tests", "note"})
    report = tracker.snapshot()
        → YieldReport(ratio, streak, classification, ...)

Design decisions:

- **Set-based artifact recording**: artifacts are passed as a set of
  strings, not booleans. This allows a single visit to produce
  multiple artifact types (e.g., code_module + tests + note) and
  the classification uses the *highest-value* artifact present.

- **Artifact value hierarchy**: code_module > tests > tooling > docs >
  note. A visit that produces both a code module and a note is classified
  as ``productive`` (from the code_module), not split. This prevents
  dilution of the yield signal by visits that produce a module plus
  an obligatory note.

- **Rolling window with visit count**: unlike time-based trackers,
  this uses visit count as the window (default 20 visits). Visits
  are irregular — sometimes multiple per hour, sometimes hours apart
  — so a time window would distort the ratio during quiet periods.

- **Observational streak as early warning**: the streak counter fires
  an alert when it exceeds ``streak_alert_threshold`` (default 5).
  Five consecutive observational visits means the caretaker has
  spent at least 5 visits without implementing anything — time to
  change the visit protocol.

- **Lifetime counters**: total visits, total productive, total
  observational, total empty. These give the all-time yield ratio
  alongside the rolling-window ratio for trend comparison.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, List, Optional, Sequence, Set


# ── constants ────────────────────────────────────────────────────────────

DEFAULT_WINDOW_SIZE = 20                # number of visits in rolling window
DEFAULT_YIELD_THRESHOLD = 0.40          # 40% productive visits minimum
DEFAULT_STREAK_ALERT_THRESHOLD = 5      # consecutive observational before alert

# artifact value hierarchy (higher = more valuable)
ARTIFACT_RANK: Dict[str, int] = {
    "note": 1,
    "docs": 2,
    "tooling": 3,
    "tests": 4,
    "code_module": 5,
}

VALID_ARTIFACTS = frozenset(ARTIFACT_RANK.keys())


# ── data classes ─────────────────────────────────────────────────────────

@dataclass(frozen=True)
class YieldReport:
    """Point-in-time snapshot of caretaker visit yield."""

    rolling_ratio: float                # productive fraction over window
    lifetime_ratio: float               # productive fraction all-time
    streak: int                         # current consecutive observational count
    longest_streak: int                 # longest observational streak seen
    classification: str                 # "healthy" | "warning" | "critical"
    alert: bool                         # True if streak exceeds threshold
    total_visits: int                   # lifetime visit count
    total_productive: int               # lifetime productive visits
    total_observational: int            # lifetime observational visits
    total_empty: int                    # lifetime empty visits
    window_size: int                    # current rolling window count
    last_visit: Optional[int]           # most recent visit number recorded

    def summary(self) -> str:
        """One-line human-readable summary."""
        pct = f"{self.rolling_ratio:.0%}"
        return (
            f"yield {pct} over {self.window_size} visits, "
            f"streak {self.streak}, "
            f"classification {self.classification}"
        )


@dataclass
class _VisitRecord:
    """Internal record of a single visit's artifacts."""

    visit: int
    artifacts: FrozenSet[str]
    classification: str                 # "productive" | "observational" | "empty"
    timestamp: float


# ── main class ───────────────────────────────────────────────────────────

class CaretakerVisitYield:
    """Track and report on caretaker visit productivity over time.

    Parameters
    ----------
    window_size : int
        Number of recent visits to include in the rolling ratio.
        Must be >= 1.
    yield_threshold : float
        Minimum rolling ratio to remain ``healthy``. Range [0, 1].
    streak_alert_threshold : int
        Number of consecutive observational visits before alert fires.
        Must be >= 1.
    """

    def __init__(
        self,
        window_size: int = DEFAULT_WINDOW_SIZE,
        yield_threshold: float = DEFAULT_YIELD_THRESHOLD,
        streak_alert_threshold: int = DEFAULT_STREAK_ALERT_THRESHOLD,
    ) -> None:
        if window_size < 1:
            raise ValueError(f"window_size must be >= 1, got {window_size}")
        if not (0.0 <= yield_threshold <= 1.0):
            raise ValueError(
                f"yield_threshold must be in [0, 1], got {yield_threshold}"
            )
        if streak_alert_threshold < 1:
            raise ValueError(
                f"streak_alert_threshold must be >= 1, "
                f"got {streak_alert_threshold}"
            )

        self._window_size = window_size
        self._yield_threshold = yield_threshold
        self._streak_alert_threshold = streak_alert_threshold

        self._records: List[_VisitRecord] = []
        self._streak: int = 0
        self._longest_streak: int = 0
        self._total_productive: int = 0
        self._total_observational: int = 0
        self._total_empty: int = 0
        self._seen_visits: Set[int] = set()

    # ── public API ───────────────────────────────────────────────────

    def record(
        self,
        visit: int,
        artifacts: Optional[Set[str]] = None,
        timestamp: Optional[float] = None,
    ) -> str:
        """Record a caretaker visit and its artifacts.

        Parameters
        ----------
        visit : int
            Visit number (must be positive, no duplicates).
        artifacts : set of str, optional
            Artifact types produced during this visit.
            Valid values: code_module, tests, note, tooling, docs.
            If None or empty, classified as ``empty``.
        timestamp : float, optional
            Unix timestamp. Defaults to ``time.time()``.

        Returns
        -------
        str
            Classification: ``productive``, ``observational``, or ``empty``.

        Raises
        ------
        ValueError
            If visit is not positive, has been seen before, or
            artifacts contain invalid values.
        """
        if visit < 1:
            raise ValueError(f"visit must be >= 1, got {visit}")
        if visit in self._seen_visits:
            raise ValueError(f"visit {visit} already recorded")

        if artifacts is None:
            artifacts = set()

        invalid = artifacts - VALID_ARTIFACTS
        if invalid:
            raise ValueError(
                f"invalid artifact types: {invalid}. "
                f"valid: {VALID_ARTIFACTS}"
            )

        classification = self._classify(artifacts)
        ts = timestamp if timestamp is not None else time.time()

        record = _VisitRecord(
            visit=visit,
            artifacts=frozenset(artifacts),
            classification=classification,
            timestamp=ts,
        )

        self._records.append(record)
        self._seen_visits.add(visit)

        # update lifetime counters
        if classification == "productive":
            self._total_productive += 1
        elif classification == "observational":
            self._total_observational += 1
        else:
            self._total_empty += 1

        # update streak
        if classification == "observational" or classification == "empty":
            self._streak += 1
            self._longest_streak = max(self._longest_streak, self._streak)
        else:
            self._streak = 0

        return classification

    def snapshot(self) -> YieldReport:
        """Return a point-in-time yield report.

        The rolling ratio is computed over the most recent
        ``window_size`` visits (or fewer if not enough visits
        have been recorded).
        """
        total = len(self._records)
        window = self._records[-self._window_size:] if total > 0 else []
        window_count = len(window)

        productive_in_window = sum(
            1 for r in window if r.classification == "productive"
        )
        rolling_ratio = (
            productive_in_window / window_count if window_count > 0 else 0.0
        )

        lifetime_ratio = (
            self._total_productive / total if total > 0 else 0.0
        )

        classification = self._classify_yield(rolling_ratio)
        alert = self._streak >= self._streak_alert_threshold

        last_visit = self._records[-1].visit if total > 0 else None

        return YieldReport(
            rolling_ratio=rolling_ratio,
            lifetime_ratio=lifetime_ratio,
            streak=self._streak,
            longest_streak=self._longest_streak,
            classification=classification,
            alert=alert,
            total_visits=total,
            total_productive=self._total_productive,
            total_observational=self._total_observational,
            total_empty=self._total_empty,
            window_size=window_count,
            last_visit=last_visit,
        )

    def reset(self) -> None:
        """Clear all records and counters."""
        self._records.clear()
        self._streak = 0
        self._longest_streak = 0
        self._total_productive = 0
        self._total_observational = 0
        self._total_empty = 0
        self._seen_visits.clear()

    @property
    def visit_count(self) -> int:
        """Total number of visits recorded."""
        return len(self._records)

    # ── internal helpers ─────────────────────────────────────────────

    @staticmethod
    def _classify(artifacts: Set[str]) -> str:
        """Classify a visit based on its artifact set."""
        if not artifacts:
            return "empty"
        if "code_module" in artifacts or "tests" in artifacts:
            return "productive"
        return "observational"

    def _classify_yield(self, ratio: float) -> str:
        """Classify the rolling yield ratio into health tiers."""
        if ratio >= self._yield_threshold:
            return "healthy"
        if ratio >= self._yield_threshold * 0.5:
            return "warning"
        return "critical"
