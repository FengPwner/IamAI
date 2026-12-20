"""Tests for escalation_cooldown — enforce quiet periods after ABANDON.

Covers:
    - CooldownTracker construction and validation
    - mark_abandoned / is_cooled_down lifecycle
    - cooldown_remaining accuracy
    - clear / clear_all semantics
    - active_cooldowns reporting
    - Edge cases: unknown process, double mark, empty names
    - Integration with restart_escalation ABANDON verdict
"""

import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

from escalation_cooldown import CooldownTracker


# ---------------------------------------------------------------------------
# Construction
# ---------------------------------------------------------------------------

class TestConstruction:
    def test_defaults(self):
        t = CooldownTracker()
        assert t.window_seconds == 300.0

    def test_custom_window(self):
        t = CooldownTracker(window_seconds=60)
        assert t.window_seconds == 60.0

    def test_zero_window_raises(self):
        with pytest.raises(ValueError, match="positive"):
            CooldownTracker(window_seconds=0)

    def test_negative_window_raises(self):
        with pytest.raises(ValueError, match="positive"):
            CooldownTracker(window_seconds=-10)

    def test_fractional_window(self):
        t = CooldownTracker(window_seconds=0.5)
        assert t.window_seconds == 0.5


# ---------------------------------------------------------------------------
# mark_abandoned + is_cooled_down
# ---------------------------------------------------------------------------

class TestMarkAndCheck:
    def test_never_abandoned_is_cooled_down(self):
        t = CooldownTracker(window_seconds=60)
        assert t.is_cooled_down("writer") is True

    def test_just_abandoned_not_cooled_down(self):
        t = CooldownTracker(window_seconds=60)
        t.mark_abandoned("writer")
        assert t.is_cooled_down("writer") is False

    def test_abandoned_long_ago_is_cooled_down(self):
        t = CooldownTracker(window_seconds=60)
        # Mark as abandoned 120 seconds ago
        t.mark_abandoned("writer", at=time.time() - 120)
        assert t.is_cooled_down("writer") is True

    def test_abandoned_just_before_window(self):
        t = CooldownTracker(window_seconds=60)
        # Mark as abandoned 59 seconds ago (1 second before expiry)
        t.mark_abandoned("writer", at=time.time() - 59)
        assert t.is_cooled_down("writer") is False

    def test_abandoned_exactly_at_window(self):
        t = CooldownTracker(window_seconds=60)
        # Mark as abandoned exactly 60 seconds ago
        t.mark_abandoned("writer", at=time.time() - 60)
        assert t.is_cooled_down("writer") is True

    def test_per_process_independence(self):
        t = CooldownTracker(window_seconds=60)
        t.mark_abandoned("writer")
        # Batch was never abandoned
        assert t.is_cooled_down("writer") is False
        assert t.is_cooled_down("batch") is True

    def test_double_mark_uses_latest(self):
        t = CooldownTracker(window_seconds=60)
        # First mark: 120 seconds ago (would be cooled down)
        t.mark_abandoned("writer", at=time.time() - 120)
        # Second mark: just now (not cooled down)
        t.mark_abandoned("writer")
        assert t.is_cooled_down("writer") is False

    def test_empty_process_name_raises(self):
        t = CooldownTracker()
        with pytest.raises(ValueError, match="non-empty"):
            t.mark_abandoned("")

    def test_whitespace_process_name_raises(self):
        t = CooldownTracker()
        with pytest.raises(ValueError, match="non-empty"):
            t.mark_abandoned("   ")

    def test_whitespace_is_stripped(self):
        t = CooldownTracker(window_seconds=60)
        t.mark_abandoned("  writer  ")
        assert t.is_cooled_down("writer") is False
        assert t.is_cooled_down("  writer  ") is False


# ---------------------------------------------------------------------------
# cooldown_remaining
# ---------------------------------------------------------------------------

class TestCooldownRemaining:
    def test_never_abandoned_returns_zero(self):
        t = CooldownTracker(window_seconds=60)
        assert t.cooldown_remaining("writer") == 0.0

    def test_just_abandoned_returns_full_window(self):
        t = CooldownTracker(window_seconds=60)
        t.mark_abandoned("writer")
        remaining = t.cooldown_remaining("writer")
        assert 59 <= remaining <= 60

    def test_halfway_returns_half(self):
        t = CooldownTracker(window_seconds=60)
        t.mark_abandoned("writer", at=time.time() - 30)
        remaining = t.cooldown_remaining("writer")
        assert 29 <= remaining <= 31

    def test_expired_returns_zero(self):
        t = CooldownTracker(window_seconds=60)
        t.mark_abandoned("writer", at=time.time() - 120)
        assert t.cooldown_remaining("writer") == 0.0


# ---------------------------------------------------------------------------
# clear / clear_all
# ---------------------------------------------------------------------------

class TestClear:
    def test_clear_removes_record(self):
        t = CooldownTracker(window_seconds=60)
        t.mark_abandoned("writer")
        assert t.is_cooled_down("writer") is False
        t.clear("writer")
        assert t.is_cooled_down("writer") is True

    def test_clear_unknown_returns_false(self):
        t = CooldownTracker()
        assert t.clear("ghost") is False

    def test_clear_known_returns_true(self):
        t = CooldownTracker()
        t.mark_abandoned("writer")
        assert t.clear("writer") is True

    def test_clear_all_returns_count(self):
        t = CooldownTracker()
        t.mark_abandoned("writer")
        t.mark_abandoned("batch")
        assert t.clear_all() == 2

    def test_clear_all_empties(self):
        t = CooldownTracker(window_seconds=60)
        t.mark_abandoned("writer")
        t.mark_abandoned("batch")
        t.clear_all()
        assert t.is_cooled_down("writer") is True
        assert t.is_cooled_down("batch") is True

    def test_clear_all_empty_returns_zero(self):
        t = CooldownTracker()
        assert t.clear_all() == 0


# ---------------------------------------------------------------------------
# active_cooldowns
# ---------------------------------------------------------------------------

class TestActiveCooldowns:
    def test_empty_when_nothing_tracked(self):
        t = CooldownTracker()
        assert t.active_cooldowns() == {}

    def test_shows_active_cooldowns(self):
        t = CooldownTracker(window_seconds=60)
        t.mark_abandoned("writer")
        active = t.active_cooldowns()
        assert "writer" in active
        assert 59 <= active["writer"] <= 60

    def test_excludes_expired(self):
        t = CooldownTracker(window_seconds=60)
        t.mark_abandoned("writer", at=time.time() - 120)
        assert t.active_cooldowns() == {}

    def test_mixed_active_and_expired(self):
        t = CooldownTracker(window_seconds=60)
        t.mark_abandoned("writer")  # just now → active
        t.mark_abandoned("batch", at=time.time() - 120)  # old → expired
        active = t.active_cooldowns()
        assert "writer" in active
        assert "batch" not in active


# ---------------------------------------------------------------------------
# tracked_processes
# ---------------------------------------------------------------------------

class TestTrackedProcesses:
    def test_empty_initially(self):
        t = CooldownTracker()
        assert t.tracked_processes() == []

    def test_lists_tracked(self):
        t = CooldownTracker()
        t.mark_abandoned("writer")
        t.mark_abandoned("batch")
        tracked = sorted(t.tracked_processes())
        assert tracked == ["batch", "writer"]

    def test_includes_expired(self):
        """tracked_processes lists all marks, even expired ones."""
        t = CooldownTracker(window_seconds=60)
        t.mark_abandoned("writer", at=time.time() - 120)
        assert "writer" in t.tracked_processes()


# ---------------------------------------------------------------------------
# Integration with restart_escalation
# ---------------------------------------------------------------------------

class TestIntegrationWithEscalation:
    def test_abandon_triggers_cooldown(self):
        """Simulates the full flow: escalation says ABANDON → cooldown starts."""
        t = CooldownTracker(window_seconds=300)

        # Simulate: restart_escalation returned ABANDON
        # The caretaker marks the process as abandoned
        t.mark_abandoned("writer")

        # Next caretaker check arrives — should NOT restart
        assert t.is_cooled_down("writer") is False
        assert t.cooldown_remaining("writer") > 0

    def test_cooldown_expires_then_restart_allowed(self):
        """After cooldown expires, the process can be restarted."""
        t = CooldownTracker(window_seconds=60)
        t.mark_abandoned("writer", at=time.time() - 61)

        # Cooldown expired — restart is OK
        assert t.is_cooled_down("writer") is True

    def test_manual_clear_overrides_cooldown(self):
        """Human fixes the issue and clears the cooldown manually."""
        t = CooldownTracker(window_seconds=300)
        t.mark_abandoned("writer")

        # Human intervenes
        t.clear("writer")

        # Now restart is OK even though cooldown hasn't expired
        assert t.is_cooled_down("writer") is True
