#!/usr/bin/env python3
"""escalation_cooldown.py — enforce a quiet period after ABANDON.

When restart_escalation decides to ABANDON a process, the cooldown
tracker prevents the caretaker from immediately restarting it on the
next check-in. This gives the system breathing room and avoids the
pattern of:

    ABANDON → (10 seconds later) → RETRY → ABANDON → RETRY → ...

Usage:

    from escalation_cooldown import CooldownTracker

    tracker = CooldownTracker(window_seconds=300)

    # After restart_escalation returns ABANDON:
    tracker.mark_abandoned("writer")

    # On next caretaker check:
    if not tracker.is_cooled_down("writer"):
        print("Still in cooldown, skipping restart")
    else:
        print("Cooldown expired, safe to restart")

    # After manual intervention / fix:
    tracker.clear("writer")
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Dict, Optional


@dataclass(frozen=True)
class CooldownConfig:
    """Configuration for the cooldown tracker."""

    window_seconds: float = 300.0  # 5 minutes default

    def __post_init__(self):
        if self.window_seconds <= 0:
            raise ValueError(
                f"window_seconds must be positive, got {self.window_seconds}"
            )


@dataclass
class CooldownTracker:
    """Track abandon events and enforce cooldown windows.

    Parameters:
        window_seconds: How long (in seconds) to wait after an
            abandon event before allowing a restart.  Default 300 (5 min).
    """

    window_seconds: float = 300.0
    _abandon_times: Dict[str, float] = field(default_factory=dict)
    _clock: Optional[callable] = None  # injectable for testing

    def __post_init__(self):
        if self.window_seconds <= 0:
            raise ValueError(
                f"window_seconds must be positive, got {self.window_seconds}"
            )

    def _now(self) -> float:
        """Return current time; uses injected clock or time.time()."""
        if self._clock is not None:
            return self._clock()
        return time.time()

    def mark_abandoned(self, process_name: str, at: Optional[float] = None) -> None:
        """Record that a process was abandoned.

        Args:
            process_name: Identifier for the process (e.g. "writer", "batch").
            at: Optional timestamp. If None, uses current time.
        """
        if not process_name or not process_name.strip():
            raise ValueError("process_name must be non-empty")
        self._abandon_times[process_name.strip()] = at if at is not None else self._now()

    def is_cooled_down(self, process_name: str) -> bool:
        """Check if a process is past its cooldown window.

        Returns True if:
        - The process was never abandoned.
        - The process was abandoned but the cooldown has expired.

        Returns False if:
        - The process was abandoned and the cooldown has not expired.
        """
        name = process_name.strip() if process_name else ""
        if name not in self._abandon_times:
            return True  # never abandoned → always OK to start

        elapsed = self._now() - self._abandon_times[name]
        return elapsed >= self.window_seconds

    def cooldown_remaining(self, process_name: str) -> float:
        """Return seconds remaining in the cooldown, or 0 if cooled down.

        Returns 0 for processes that were never abandoned.
        """
        name = process_name.strip() if process_name else ""
        if name not in self._abandon_times:
            return 0.0

        remaining = self.window_seconds - (self._now() - self._abandon_times[name])
        return max(0.0, remaining)

    def clear(self, process_name: str) -> bool:
        """Remove the abandon record for a process.

        Returns True if a record was removed, False if there was none.
        Typically called after manual intervention confirms the issue
        is resolved.
        """
        name = process_name.strip() if process_name else ""
        if name in self._abandon_times:
            del self._abandon_times[name]
            return True
        return False

    def clear_all(self) -> int:
        """Remove all abandon records. Returns count of records cleared."""
        count = len(self._abandon_times)
        self._abandon_times.clear()
        return count

    def active_cooldowns(self) -> Dict[str, float]:
        """Return dict of process names to seconds remaining.

        Only includes processes still in their cooldown window.
        """
        now = self._now()
        result = {}
        for name, abandon_time in self._abandon_times.items():
            remaining = self.window_seconds - (now - abandon_time)
            if remaining > 0:
                result[name] = remaining
        return result

    def tracked_processes(self) -> list:
        """Return list of all process names with abandon records."""
        return list(self._abandon_times.keys())
