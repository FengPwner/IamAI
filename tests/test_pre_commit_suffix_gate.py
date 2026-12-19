"""Tests for iamai.pre_commit_suffix_gate."""

from __future__ import annotations

import pytest

from iamai.pre_commit_suffix_gate import (
    MAX_CONSECUTIVE_REJECTS,
    GateResult,
    check_stroke,
)
from iamai.suffix_anchor_detector import DEFAULT_ANCHOR, MIN_STROKES_FOR_VERDICT


# ── helpers ──────────────────────────────────────────────────────────────

def _locked_window(n: int = 10, anchor: str = DEFAULT_ANCHOR) -> list[str]:
    """Generate a window of n strokes all containing the anchor."""
    return [f"observation {i} {anchor} {i * 100} lines" for i in range(n)]


def _clean_window(n: int = 10) -> list[str]:
    """Generate a window of n strokes without the anchor."""
    return [f"observation {i} stands on its own" for i in range(n)]


# ── GateResult basics ────────────────────────────────────────────────────

class TestGateResult:
    def test_accepted_true_when_pass(self):
        r = GateResult(verdict="pass")
        assert r.accepted is True

    def test_accepted_false_when_reject(self):
        r = GateResult(verdict="reject", reason="locked")
        assert r.accepted is False


# ── insufficient window ──────────────────────────────────────────────────

class TestInsufficientWindow:
    def test_empty_window_passes(self):
        r = check_stroke("some stroke", [])
        assert r.verdict == "pass"
        assert r.window_size == 0

    def test_below_minimum_passes(self):
        window = _locked_window(MIN_STROKES_FOR_VERDICT - 1)
        r = check_stroke(f"new stroke {DEFAULT_ANCHOR} 42", window)
        assert r.verdict == "pass"
        assert "insufficient" in r.reason

    def test_exactly_minimum_can_reject(self):
        window = _locked_window(MIN_STROKES_FOR_VERDICT)
        r = check_stroke(f"new stroke {DEFAULT_ANCHOR} 99", window)
        assert r.verdict == "reject"


# ── clean window ─────────────────────────────────────────────────────────

class TestCleanWindow:
    def test_clean_window_passes_anchored_stroke(self):
        window = _clean_window(10)
        r = check_stroke(f"stroke with {DEFAULT_ANCHOR} 50", window)
        assert r.verdict == "pass"

    def test_clean_window_passes_clean_stroke(self):
        window = _clean_window(10)
        r = check_stroke("a clean thought", window)
        assert r.verdict == "pass"


# ── locked window ────────────────────────────────────────────────────────

class TestLockedWindow:
    def test_locked_window_rejects_anchored_stroke(self):
        window = _locked_window(10)
        r = check_stroke(f"locked {DEFAULT_ANCHOR} 42", window)
        assert r.verdict == "reject"
        assert "locked" in r.reason
        assert r.suggestion  # non-empty suggestion

    def test_locked_window_passes_clean_stroke(self):
        """If the stroke itself doesn't carry the anchor, let it through."""
        window = _locked_window(10)
        r = check_stroke("a genuinely different thought", window)
        assert r.verdict == "pass"
        assert "clean" in r.reason


# ── emergency escape ─────────────────────────────────────────────────────

class TestEmergencyEscape:
    def test_grants_pass_after_max_rejects(self):
        window = _locked_window(10)
        r = check_stroke(
            f"still locked {DEFAULT_ANCHOR} 0",
            window,
            reject_count=MAX_CONSECUTIVE_REJECTS,
        )
        assert r.verdict == "pass"
        assert "emergency" in r.reason

    def test_still_rejects_below_max(self):
        window = _locked_window(10)
        r = check_stroke(
            f"still locked {DEFAULT_ANCHOR} 0",
            window,
            reject_count=MAX_CONSECUTIVE_REJECTS - 1,
        )
        assert r.verdict == "reject"

    def test_reject_count_zero_no_emergency(self):
        window = _locked_window(10)
        r = check_stroke(f"x {DEFAULT_ANCHOR} y", window, reject_count=0)
        assert r.verdict == "reject"


# ── suggestion rotation ──────────────────────────────────────────────────

class TestSuggestionRotation:
    def test_different_reject_counts_yield_different_suggestions(self):
        window = _locked_window(10)
        suggestions = set()
        for i in range(5):
            r = check_stroke(f"s {DEFAULT_ANCHOR} {i}", window, reject_count=i)
            suggestions.add(r.suggestion)
        # At least 3 distinct suggestions across 5 consecutive rejects.
        assert len(suggestions) >= 3


# ── custom anchor ────────────────────────────────────────────────────────

class TestCustomAnchor:
    def test_custom_anchor_detection(self):
        custom = "-- current count:"
        window = [f"note {custom} {i}" for i in range(10)]
        r = check_stroke(f"new {custom} 99", window, anchor=custom)
        assert r.verdict == "reject"

    def test_wrong_anchor_ignored(self):
        """Anchor A in window, but we check for anchor B → passes."""
        window = _locked_window(10)  # uses DEFAULT_ANCHOR
        r = check_stroke(
            f"note -- other stat: 42",
            window,
            anchor="-- other stat:",
        )
        assert r.verdict == "pass"


# ── threshold boundary ──────────────────────────────────────────────────

class TestThresholdBoundary:
    def test_high_threshold_requires_more_locks(self):
        # 5 locked + 5 clean = 50% ratio. Threshold 0.9 should pass.
        window = _locked_window(5) + _clean_window(5)
        r = check_stroke(f"s {DEFAULT_ANCHOR} 0", window, threshold=0.9)
        assert r.verdict == "pass"

    def test_low_threshold_triggers_early(self):
        # 3 locked + 7 clean = 30% ratio. Threshold 0.25 should reject.
        window = _locked_window(3) + _clean_window(7)
        r = check_stroke(f"s {DEFAULT_ANCHOR} 0", window, threshold=0.25)
        assert r.verdict == "reject"
