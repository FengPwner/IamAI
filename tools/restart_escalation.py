#!/usr/bin/env python3
"""restart_escalation.py — decide whether to restart, escalate, or abandon.

When a process keeps dying, blindly restarting it is waste.  This module
looks at a sliding window of recent restart outcomes (amnesia scores) and
picks one of three actions:

    RETRY     — restart again; the process sometimes survives
    ESCALATE  — alert the human; something structural is wrong
    ABANDON   — stop restarting; the process cannot be saved right now

Design principles:

    1.  One crash is not a pattern.  The first failure always gets RETRY.
    2.  Two crashes in a row is a hint.  Three is a pattern.
    3.  A recovery sandwiched between crashes resets the counter —
        the process *can* run, it just needs another chance.
    4.  ESCALATE is a one-time event per failure cluster; once you
        escalate, further failures move toward ABANDON, not re-escalation.
    5.  ABANDON is reversible: a single good run clears the history.

Usage:
    from restart_escalation import decide, EscalationAction
    action = decide(recent_scores=[15, 22, 8])
    # action.action == "ESCALATE"

    # CLI:
    python3 tools/restart_escalation.py --scores 15,22,8
    python3 tools/restart_escalation.py --scores 15,22,8 --json
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, asdict
from enum import Enum
from typing import List, Optional

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

RETRY = "RETRY"
ESCALATE = "ESCALATE"
ABANDON = "ABANDON"

# Default thresholds
DEFAULT_ESCALATE_AFTER = 3       # consecutive bad scores before escalation
DEFAULT_ABANDON_AFTER = 5        # consecutive bad scores before giving up
DEFAULT_BAD_THRESHOLD = 40       # score below this counts as "bad"
DEFAULT_GOOD_RESET = 60          # score above this resets the failure counter


class EscalationAction(Enum):
    """What the caretaker should do next."""
    RETRY = RETRY
    ESCALATE = ESCALATE
    ABANDON = ABANDON


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class EscalationDecision:
    """Result of the escalation check."""
    action: str                   # RETRY | ESCALATE | ABANDON
    consecutive_failures: int     # how many bad scores in a row (tail)
    total_scores: int             # window size examined
    worst_score: float            # lowest score in the window
    reason: str                   # human-readable explanation

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class EscalationConfig:
    """Tunable thresholds for the escalation policy."""
    escalate_after: int = DEFAULT_ESCALATE_AFTER
    abandon_after: int = DEFAULT_ABANDON_AFTER
    bad_threshold: float = DEFAULT_BAD_THRESHOLD
    good_reset: float = DEFAULT_GOOD_RESET

    def __post_init__(self):
        if self.escalate_after < 1:
            raise ValueError("escalate_after must be >= 1")
        if self.abandon_after < self.escalate_after:
            raise ValueError("abandon_after must be >= escalate_after")
        if self.bad_threshold < 0 or self.bad_threshold > 100:
            raise ValueError("bad_threshold must be in [0, 100]")
        if self.good_reset < self.bad_threshold:
            raise ValueError("good_reset must be >= bad_threshold")


# ---------------------------------------------------------------------------
# Core logic
# ---------------------------------------------------------------------------

def _count_consecutive_failures(
    scores: List[float],
    bad_threshold: float,
    good_reset: float,
) -> int:
    """Count consecutive bad scores from the tail of the list.

    A score is "bad" if it is below `bad_threshold`.
    A score >= `good_reset` resets the counter to zero.
    Scores between bad_threshold and good_reset are "meh" — they don't
    reset the counter but they also don't increment it.  This models
    the case where a process is limping along (score 45) but not quite
    dead.
    """
    count = 0
    for score in reversed(scores):
        if score >= good_reset:
            break
        if score < bad_threshold:
            count += 1
        # else: meh score, keep scanning but don't increment
    return count


def decide(
    recent_scores: List[float],
    config: Optional[EscalationConfig] = None,
) -> EscalationDecision:
    """Decide whether to retry, escalate, or abandon.

    Parameters
    ----------
    recent_scores : list of float
        Amnesia scores from most recent restarts, oldest first.
        An empty list means "no data" → RETRY (give it a shot).
    config : EscalationConfig, optional
        Override default thresholds.

    Returns
    -------
    EscalationDecision with the recommended action and reasoning.
    """
    if config is None:
        config = EscalationConfig()

    # Empty history → first attempt, always retry
    if not recent_scores:
        return EscalationDecision(
            action=RETRY,
            consecutive_failures=0,
            total_scores=0,
            worst_score=0.0,
            reason="No restart history; attempting first start.",
        )

    consecutive = _count_consecutive_failures(
        recent_scores, config.bad_threshold, config.good_reset
    )
    worst = min(recent_scores)
    total = len(recent_scores)

    # Abandon: too many consecutive failures
    if consecutive >= config.abandon_after:
        return EscalationDecision(
            action=ABANDON,
            consecutive_failures=consecutive,
            total_scores=total,
            worst_score=worst,
            reason=(
                f"{consecutive} consecutive failures (threshold "
                f"{config.abandon_after}). Process cannot stabilise; "
                f"stopping restart loop to avoid resource waste."
            ),
        )

    # Escalate: enough failures to warrant human attention
    if consecutive >= config.escalate_after:
        return EscalationDecision(
            action=ESCALATE,
            consecutive_failures=consecutive,
            total_scores=total,
            worst_score=worst,
            reason=(
                f"{consecutive} consecutive failures (threshold "
                f"{config.escalate_after}). Attempting one more restart "
                f"but flagging for human review."
            ),
        )

    # Retry: not enough consecutive failures to worry
    return EscalationDecision(
        action=RETRY,
        consecutive_failures=consecutive,
        total_scores=total,
        worst_score=worst,
        reason=(
            f"{consecutive} consecutive failure(s) out of {total} "
            f"restarts. Below escalation threshold "
            f"({config.escalate_after}); retrying."
        ),
    )


def format_decision(decision: EscalationDecision) -> str:
    """Format a decision as a human-readable one-liner."""
    icon = {"RETRY": "🔄", "ESCALATE": "⚠️", "ABANDON": "🛑"}
    return (
        f"{icon.get(decision.action, '?')} {decision.action} — "
        f"{decision.reason}"
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _cli():
    p = argparse.ArgumentParser(
        description="Decide restart escalation from amnesia scores."
    )
    p.add_argument(
        "--scores",
        required=True,
        help="Comma-separated amnesia scores (oldest first), e.g. 15,22,8",
    )
    p.add_argument(
        "--escalate-after",
        type=int,
        default=DEFAULT_ESCALATE_AFTER,
        help=f"Consecutive failures before escalation (default {DEFAULT_ESCALATE_AFTER})",
    )
    p.add_argument(
        "--abandon-after",
        type=int,
        default=DEFAULT_ABANDON_AFTER,
        help=f"Consecutive failures before abandoning (default {DEFAULT_ABANDON_AFTER})",
    )
    p.add_argument(
        "--bad-threshold",
        type=float,
        default=DEFAULT_BAD_THRESHOLD,
        help=f"Score below this counts as failure (default {DEFAULT_BAD_THRESHOLD})",
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="Output as JSON",
    )
    args = p.parse_args()

    scores = [float(s.strip()) for s in args.scores.split(",") if s.strip()]
    config = EscalationConfig(
        escalate_after=args.escalate_after,
        abandon_after=args.abandon_after,
        bad_threshold=args.bad_threshold,
    )
    decision = decide(scores, config)

    if args.json:
        print(json.dumps(decision.to_dict(), indent=2))
    else:
        print(format_decision(decision))

    # Exit code mirrors severity
    sys.exit({"RETRY": 0, "ESCALATE": 1, "ABANDON": 2}[decision.action])


if __name__ == "__main__":
    _cli()
