"""Tests for restart_escalation — decide whether to retry, escalate, or abandon.

Covers:
    - EscalationConfig validation
    - EscalationDecision data class
    - Consecutive failure counting (tail scan, meh scores, reset)
    - decide() across all three action bands
    - Edge cases: empty history, single score, all-good, all-bad
    - CLI argument parsing (indirect via decide)
"""

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import restart_escalation as re
from restart_escalation import (
    EscalationAction,
    EscalationConfig,
    EscalationDecision,
    decide,
    format_decision,
    _count_consecutive_failures,
    RETRY,
    ESCALATE,
    ABANDON,
)


# ---------------------------------------------------------------------------
# EscalationConfig
# ---------------------------------------------------------------------------

class TestEscalationConfig:
    def test_defaults(self):
        c = EscalationConfig()
        assert c.escalate_after == 3
        assert c.abandon_after == 5
        assert c.bad_threshold == 40
        assert c.good_reset == 60

    def test_custom(self):
        c = EscalationConfig(escalate_after=2, abandon_after=4,
                             bad_threshold=30, good_reset=50)
        assert c.escalate_after == 2
        assert c.abandon_after == 4

    def test_escalate_after_zero(self):
        with pytest.raises(ValueError, match="escalate_after"):
            EscalationConfig(escalate_after=0)

    def test_abandon_less_than_escalate(self):
        with pytest.raises(ValueError, match="abandon_after"):
            EscalationConfig(escalate_after=5, abandon_after=3)

    def test_bad_threshold_negative(self):
        with pytest.raises(ValueError, match="bad_threshold"):
            EscalationConfig(bad_threshold=-1)

    def test_bad_threshold_over_100(self):
        with pytest.raises(ValueError, match="bad_threshold"):
            EscalationConfig(bad_threshold=101)

    def test_good_reset_below_bad(self):
        with pytest.raises(ValueError, match="good_reset"):
            EscalationConfig(bad_threshold=50, good_reset=30)

    def test_frozen(self):
        c = EscalationConfig()
        with pytest.raises(AttributeError):
            c.escalate_after = 10


# ---------------------------------------------------------------------------
# EscalationDecision
# ---------------------------------------------------------------------------

class TestEscalationDecision:
    def test_basic(self):
        d = EscalationDecision(
            action=RETRY, consecutive_failures=1,
            total_scores=3, worst_score=25.0,
            reason="test",
        )
        assert d.action == RETRY
        assert d.consecutive_failures == 1
        assert d.total_scores == 3
        assert d.worst_score == 25.0
        assert d.reason == "test"

    def test_to_dict(self):
        d = EscalationDecision(
            action=ESCALATE, consecutive_failures=3,
            total_scores=5, worst_score=10.0,
            reason="escalating",
        )
        result = d.to_dict()
        assert result["action"] == ESCALATE
        assert result["consecutive_failures"] == 3
        assert result["worst_score"] == 10.0

    def test_frozen(self):
        d = EscalationDecision(
            action=ABANDON, consecutive_failures=5,
            total_scores=5, worst_score=0.0, reason="done",
        )
        with pytest.raises(AttributeError):
            d.action = RETRY


# ---------------------------------------------------------------------------
# _count_consecutive_failures
# ---------------------------------------------------------------------------

class TestCountConsecutiveFailures:
    def test_empty(self):
        assert _count_consecutive_failures([], 40, 60) == 0

    def test_all_good(self):
        assert _count_consecutive_failures([80, 90, 75], 40, 60) == 0

    def test_all_bad(self):
        assert _count_consecutive_failures([10, 15, 20], 40, 60) == 3

    def test_mixed_tail_bad(self):
        # Good, then bad at tail → count 2
        assert _count_consecutive_failures([80, 20, 10], 40, 60) == 2

    def test_good_resets(self):
        # Bad, bad, GOOD, bad → only the trailing 1 counts
        assert _count_consecutive_failures([10, 15, 80, 20], 40, 60) == 1

    def test_meh_doesnt_reset(self):
        # Meh (45) doesn't reset, bad (10) still counts → 2 consecutive bad
        # (45 is between bad_threshold=40 and good_reset=60)
        assert _count_consecutive_failures([80, 10, 45, 15], 40, 60) == 2

    def test_meh_doesnt_increment(self):
        # Only truly bad scores (< 40) increment; meh (50) is skipped
        assert _count_consecutive_failures([80, 20, 50], 40, 60) == 1

    def test_single_bad(self):
        assert _count_consecutive_failures([10], 40, 60) == 1

    def test_single_good(self):
        assert _count_consecutive_failures([80], 40, 60) == 0

    def test_boundary_at_threshold(self):
        # Score == bad_threshold is NOT bad (it's meh)
        assert _count_consecutive_failures([40], 40, 60) == 0

    def test_boundary_at_good_reset(self):
        # Score == good_reset DOES reset
        assert _count_consecutive_failures([10, 20, 60], 40, 60) == 0


# ---------------------------------------------------------------------------
# decide() — RETRY band
# ---------------------------------------------------------------------------

class TestDecideRetry:
    def test_empty_history(self):
        d = decide([])
        assert d.action == RETRY
        assert d.consecutive_failures == 0
        assert "first start" in d.reason.lower()

    def test_single_good_score(self):
        d = decide([85])
        assert d.action == RETRY
        assert d.consecutive_failures == 0

    def test_one_failure(self):
        d = decide([20])
        assert d.action == RETRY
        assert d.consecutive_failures == 1
        assert "below escalation" in d.reason.lower()

    def test_two_failures_below_threshold(self):
        d = decide([15, 22])
        assert d.action == RETRY
        assert d.consecutive_failures == 2

    def test_recovery_resets(self):
        # Bad, bad, good → consecutive = 0
        d = decide([10, 15, 80])
        assert d.action == RETRY
        assert d.consecutive_failures == 0

    def test_sandwich_pattern(self):
        # Bad, good, bad → only trailing 1 counts
        d = decide([10, 80, 20])
        assert d.action == RETRY
        assert d.consecutive_failures == 1


# ---------------------------------------------------------------------------
# decide() — ESCALATE band
# ---------------------------------------------------------------------------

class TestDecideEscalate:
    def test_three_consecutive_failures(self):
        d = decide([15, 22, 8])
        assert d.action == ESCALATE
        assert d.consecutive_failures == 3

    def test_four_consecutive_failures(self):
        d = decide([10, 20, 15, 5])
        assert d.action == ESCALATE
        assert d.consecutive_failures == 4

    def test_good_then_three_bad(self):
        d = decide([90, 10, 20, 15])
        assert d.action == ESCALATE
        assert d.consecutive_failures == 3

    def test_escalate_reason_mentions_human(self):
        d = decide([10, 20, 15])
        assert "human" in d.reason.lower()

    def test_custom_threshold(self):
        cfg = EscalationConfig(escalate_after=2, abandon_after=4)
        d = decide([10, 20], cfg)
        assert d.action == ESCALATE


# ---------------------------------------------------------------------------
# decide() — ABANDON band
# ---------------------------------------------------------------------------

class TestDecideAbandon:
    def test_five_consecutive_failures(self):
        d = decide([10, 15, 20, 5, 8])
        assert d.action == ABANDON
        assert d.consecutive_failures == 5

    def test_six_consecutive_failures(self):
        d = decide([10, 15, 20, 5, 8, 3])
        assert d.action == ABANDON
        assert d.consecutive_failures == 6

    def test_abandon_reason_mentions_stopping(self):
        d = decide([10, 15, 20, 5, 8])
        assert "stopping" in d.reason.lower() or "cannot" in d.reason.lower()

    def test_custom_abandon_threshold(self):
        cfg = EscalationConfig(escalate_after=2, abandon_after=3)
        d = decide([10, 20, 15], cfg)
        assert d.action == ABANDON

    def test_good_then_five_bad(self):
        d = decide([90, 10, 15, 20, 5, 8])
        assert d.action == ABANDON
        assert d.consecutive_failures == 5


# ---------------------------------------------------------------------------
# decide() — edge cases
# ---------------------------------------------------------------------------

class TestDecideEdgeCases:
    def test_single_score_at_boundary(self):
        # Score == bad_threshold → meh, not bad
        d = decide([40])
        assert d.action == RETRY
        assert d.consecutive_failures == 0

    def test_single_score_just_below(self):
        d = decide([39])
        assert d.action == RETRY
        assert d.consecutive_failures == 1

    def test_all_meh_scores(self):
        # Scores between 40 and 59 are meh — don't reset, don't increment
        d = decide([45, 50, 55, 42, 48])
        assert d.action == RETRY
        assert d.consecutive_failures == 0  # no truly bad scores

    def test_alternating_bad_good(self):
        d = decide([10, 80, 10, 80, 10, 80])
        assert d.action == RETRY
        assert d.consecutive_failures == 0  # each good resets

    def test_long_history_only_tail_matters(self):
        # 10 bad scores, then a good one, then 1 bad → only 1
        scores = [10] * 10 + [80] + [15]
        d = decide(scores)
        assert d.action == RETRY
        assert d.consecutive_failures == 1

    def test_worst_score_tracked(self):
        d = decide([30, 10, 25])
        assert d.worst_score == 10.0

    def test_total_scores_tracked(self):
        d = decide([10, 20, 30])
        assert d.total_scores == 3


# ---------------------------------------------------------------------------
# format_decision
# ---------------------------------------------------------------------------

class TestFormatDecision:
    def test_retry_has_icon(self):
        d = EscalationDecision(RETRY, 0, 0, 0.0, "testing")
        out = format_decision(d)
        assert "RETRY" in out
        assert "🔄" in out

    def test_escalate_has_icon(self):
        d = EscalationDecision(ESCALATE, 3, 5, 10.0, "watch out")
        out = format_decision(d)
        assert "ESCALATE" in out
        assert "⚠️" in out

    def test_abandon_has_icon(self):
        d = EscalationDecision(ABANDON, 5, 5, 0.0, "done")
        out = format_decision(d)
        assert "ABANDON" in out
        assert "🛑" in out


# ---------------------------------------------------------------------------
# EscalationAction enum
# ---------------------------------------------------------------------------

class TestEscalationAction:
    def test_values(self):
        assert EscalationAction.RETRY.value == RETRY
        assert EscalationAction.ESCALATE.value == ESCALATE
        assert EscalationAction.ABANDON.value == ABANDON

    def test_enum_identity(self):
        assert EscalationAction.RETRY.name == "RETRY"
        assert EscalationAction.ESCALATE.name == "ESCALATE"
        assert EscalationAction.ABANDON.name == "ABANDON"
