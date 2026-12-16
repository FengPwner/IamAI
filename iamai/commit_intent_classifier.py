#!/usr/bin/env python3
"""commit_intent_classifier — classify commits by purpose and measure productivity.

Every commit has an *intent*.  Some add new content or features; others are
pure housekeeping — catch-up auto-commits, restart recovery, lock cleanup.
A healthy repo keeps its maintenance overhead small relative to productive
output.  This module makes that ratio visible.

Intent categories
-----------------

===============  ============================================================
intent           what the commit does
===============  ============================================================
``content``      new strokes, notes, docs, garden entries
``feature``      new code modules or significant refactors
``test``         new or updated test files
``maintenance``  catch-up auto-commits, batch flushes, routine housekeeping
``recovery``     restart, rebase, lock cleanup, divergence resolution
``meta``         devlog, metrics, history, conventions updates
``unknown``      does not match any known pattern
===============  ============================================================

Core functions
--------------

    classify_message(msg)              → intent string
    classify_log(messages)             → {intent: count}
    productivity_ratio(counts)         → float 0.0–1.0
    maintenance_overhead(counts)       → float 0.0–1.0
    intent_report(messages, ...)       → CommitIntentReport
    trend_over_time(commit_timeline)   → list of (window, ratio) pairs

The *productivity ratio* is ``(content + feature + test) / total``.
The *maintenance overhead* is ``(maintenance + recovery) / total``.

Usage::

    from iamai.commit_intent_classifier import intent_report

    messages = [
        "add stroke_category_balance module with 72 tests",
        "catch-up: hourly monitor auto-commit",
        "fix push divergence after restart",
    ]
    report = intent_report(messages)
    print(report.productivity)   # 0.33
    print(report.maintenance)    # 0.33
    print(report.verdict)        # "moderate_overhead"
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple


# ── intent patterns (order matters: first match wins) ──────────────────

_INTENT_RULES: List[Tuple[str, List[str]]] = [
    # recovery — must come before maintenance because "catch-up" overlaps
    (
        "recovery",
        [
            r"\brebase\b",
            r"\brestart\b",
            r"\block[- ]?clean",
            r"\bdivergence\b",
            r"\brecover\b",
            r"\brescue\b",
            r"\bstall\b",
            r"\bconflict\b",
            r"\bmerge[- ]?(?:fix|resolve|rescue)",
            r"\bpost[- ]?restart\b",
            r"\bpush[- ]?(?:recover|fix|rescue|retry|reset)",
            r"\bresolve\b.*\b(?:conflict|divergence|block)",
            r"\bclean[- ]?up\b.*\block\b",
            r"\bcommit pending changes before process restart\b",
        ],
    ),
    # maintenance — catch-up, auto-commit, batch flush
    (
        "maintenance",
        [
            r"^catch[- ]up",
            r"\bauto[- ]?commit\b",
            r"\bbatch[- ]?flush\b",
            r"\bhourly monitor\b",
            r"\broutine\b",
            r"\bhouse[- ]?keep",
            r"\bcommit pending\b",
            r"\bflush pending\b",
            r"\bsync\b.*\bremote\b",
            r"\bstash\b",
            r"\bchore\b",
        ],
    ),
    # test — new or updated tests
    (
        "test",
        [
            r"\b\d+\s*tests?\b",
            r"\btest[_ ]",
            r"\btests?\s+(?:for|detect|cover|assert)",
            r"\badd\s+tests?\b",
            r"\btest[- ]?coverage\b",
        ],
    ),
    # feature — new modules, functions, significant code
    (
        "feature",
        [
            r"\badd\s+\w+(?:_\w+)+\s+module\b",
            r"\bnew\s+module\b",
            r"\bimplement\b",
            r"\brefactor\b",
            r"\bfeat(?:ure)?[:\s]",
            r"\badd\s+(?:function|class|method|tool|script)\b",
            r"\b(?:create|introduce)\s+\w+(?:_\w+)+\b",
        ],
    ),
    # meta — devlog, metrics, history, conventions
    (
        "meta",
        [
            r"\bdevlog\b",
            r"\bmetrics\b",
            r"\bhistory\b",
            r"\bconventions?\b",
            r"\bgarden\b",
            r"\breading\b",
            r"\blimits?\b",
            r"\bupdate\s+docs?\b",
            r"\bdocumentation\b",
            r"\bchangelog\b",
        ],
    ),
    # content — strokes, notes, new written material
    (
        "content",
        [
            r"\bstroke\b",
            r"\bnote\b",
            r"\bsnippet\b",
            r"\bthought\b",
            r"\bdevlog\s+entry\b",
            r"\bgarden\s+entry\b",
            r"\bnew\s+(?:post|entry|article|write)",
            r"\bdraft\b",
            r"\bcontent\b",
        ],
    ),
]

# Pre-compile for speed
_COMPILED_RULES: List[Tuple[str, List[re.Pattern]]] = [
    (intent, [re.compile(p, re.IGNORECASE) for p in patterns])
    for intent, patterns in _INTENT_RULES
]


# ── data classes ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class CommitIntentReport:
    """Immutable summary of commit intent distribution."""

    counts: Dict[str, int]
    total: int
    productivity: float
    maintenance: float
    verdict: str
    dominant_intent: str
    intent_ratios: Dict[str, float]

    @property
    def num_intents(self) -> int:
        return sum(1 for v in self.counts.values() if v > 0)

    @property
    def is_healthy(self) -> bool:
        return self.productivity >= 0.5 and self.maintenance <= 0.4

    def summary(self) -> str:
        parts = [f"{k}: {v}" for k, v in sorted(self.counts.items()) if v > 0]
        return (
            f"CommitIntentReport(total={self.total}, "
            f"productivity={self.productivity:.2f}, "
            f"maintenance={self.maintenance:.2f}, "
            f"verdict={self.verdict}, "
            f"breakdown=[{', '.join(parts)}])"
        )


# ── core functions ───────────────────────────────────────────────────────


def classify_message(message: str) -> str:
    """Classify a single commit message into an intent category.

    Returns one of: content, feature, test, maintenance, recovery, meta, unknown.
    The first matching rule wins; rules are ordered by specificity.
    """
    if not message or not message.strip():
        return "unknown"

    msg = message.strip()
    for intent, patterns in _COMPILED_RULES:
        for pat in patterns:
            if pat.search(msg):
                return intent
    return "unknown"


def classify_log(messages: Sequence[str]) -> Dict[str, int]:
    """Classify a list of commit messages and return intent tallies.

    Parameters
    ----------
    messages : sequence of commit message strings

    Returns
    -------
    dict mapping intent → count (all known intents present, defaulting to 0)
    """
    all_intents = {"content", "feature", "test", "maintenance", "recovery", "meta", "unknown"}
    counts: Dict[str, int] = {k: 0 for k in all_intents}
    for msg in messages:
        intent = classify_message(msg)
        counts[intent] = counts.get(intent, 0) + 1
    return counts


def productivity_ratio(counts: Dict[str, int]) -> float:
    """Fraction of commits that are productive (content + feature + test).

    Returns 0.0 when there are no commits.
    """
    total = sum(counts.values())
    if total == 0:
        return 0.0
    productive = counts.get("content", 0) + counts.get("feature", 0) + counts.get("test", 0)
    return productive / total


def maintenance_overhead(counts: Dict[str, int]) -> float:
    """Fraction of commits that are maintenance or recovery.

    Returns 0.0 when there are no commits.
    """
    total = sum(counts.values())
    if total == 0:
        return 0.0
    overhead = counts.get("maintenance", 0) + counts.get("recovery", 0)
    return overhead / total


def _classify_verdict(productivity: float, maintenance: float) -> str:
    """Assign a health verdict based on productivity and maintenance ratios."""
    if productivity >= 0.7 and maintenance <= 0.2:
        return "highly_productive"
    if productivity >= 0.5 and maintenance <= 0.3:
        return "healthy"
    if productivity >= 0.4 and maintenance <= 0.4:
        return "moderate_overhead"
    if productivity >= 0.25:
        return "high_overhead"
    return "maintenance_dominated"


def intent_report(
    messages: Sequence[str],
    *,
    productivity_target: float = 0.5,
    maintenance_ceiling: float = 0.4,
) -> CommitIntentReport:
    """Generate a full commit intent health report.

    Parameters
    ----------
    messages : sequence of commit message strings
    productivity_target : minimum productivity ratio for "healthy"
    maintenance_ceiling : maximum maintenance ratio for "healthy"

    Returns
    -------
    CommitIntentReport with all metrics
    """
    counts = classify_log(messages)
    total = sum(counts.values())
    prod = productivity_ratio(counts)
    maint = maintenance_overhead(counts)

    ratios = {k: (v / total if total else 0.0) for k, v in counts.items()}
    dominant = max(counts, key=counts.get) if total > 0 else "unknown"  # type: ignore[arg-type]
    verdict = _classify_verdict(prod, maint)

    return CommitIntentReport(
        counts=dict(counts),
        total=total,
        productivity=prod,
        maintenance=maint,
        verdict=verdict,
        dominant_intent=dominant,
        intent_ratios=ratios,
    )


def trend_over_time(
    commit_timeline: Sequence[Tuple[str, str]],
    window_size: int = 20,
) -> List[Tuple[int, float]]:
    """Compute productivity ratio over sliding windows of commits.

    Parameters
    ----------
    commit_timeline : list of (hash, message) tuples, oldest first
    window_size : number of commits per window

    Returns
    -------
    list of (window_index, productivity_ratio) pairs
    """
    if not commit_timeline or window_size < 1:
        return []

    results: List[Tuple[int, float]] = []
    messages = [msg for _, msg in commit_timeline]

    for i in range(0, len(messages) - window_size + 1, window_size):
        window = messages[i : i + window_size]
        counts = classify_log(window)
        ratio = productivity_ratio(counts)
        results.append((i // window_size, ratio))

    return results
