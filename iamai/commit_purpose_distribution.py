"""commit_purpose_distribution — classify commits by intent and measure purpose balance.

Every commit in a repo has a *purpose*: adding new content, improving existing
work, maintaining infrastructure, recovering from failures, or doing meta-work
(caretaker visits, health checks, etc.).  A healthy auto-writing process spends
most of its time on new content and improvement; when maintenance and recovery
start dominating, the process is churning — alive but not productive.

Classification strategy
======================

We look at the **leading phrase** of the commit message (first ~6 tokens or up
to the first colon).  This is where the commit's *action verb* lives, which
best reflects intent.  Keywords appearing later in the message (e.g. "caretaker"
in "add tests for caretaker module") are descriptive, not intentional.

Purpose categories
==================

================  ============================================================
category          leading-action signals
================  ============================================================
``new_content``   add, create, introduce, new, implement, build, stroke, note
``improvement``   rewrite, refactor, restructure, enhance, expand, upgrade,
                  tune, optimize, improve, polish, narrow, broaden, sharpen
``maintenance``   catch-up, batch, sync, hourly, auto-commit, push guard,
                  pending changes, commit pending, backlog, housekeeping
``recovery``      restart, rescue, revive, restore, unstick, unstall,
                  recover, re-launch, process restart
``meta``          caretaker, visit-N, health-check, monitor, sentinel,
                  dashboard, preflight, handoff, briefing
================  ============================================================

Metrics
=======

``purpose_ratio(purposes, category)``
    Fraction of commits in a given category (0–1).

``distribution_score(purposes)``
    Weighted health score 0–100.  Higher = more productive.

    * ``new_content`` weight 1.0
    * ``improvement`` weight 0.7
    * ``meta`` weight 0.4
    * ``maintenance`` weight 0.15
    * ``recovery`` weight 0.0

``classify_health(score)``
    0–25   → ``churning``  (recovery/maintenance dominate)
    26–50  → ``scattered`` (too much overhead)
    51–75  → ``balanced``  (healthy mix)
    76–100 → ``focused``   (mostly new content and improvement)

Usage::

    from iamai.commit_purpose_distribution import classify_commit, distribution_score, classify_health

    messages = ["add stroke velocity module", "catch-up: commit pending", "visit-833: entropy detector"]
    purposes = [classify_commit(m) for m in messages]
    score = distribution_score(purposes)
    health = classify_health(score)
"""

from __future__ import annotations

import re
from collections import Counter
from typing import List, Sequence


# ── Leading-phrase extraction ─────────────────────────────────────────

def _leading_phrase(message: str, max_tokens: int = 6) -> str:
    """Extract the actionable prefix of a commit message.

    Takes everything before the first colon (if present), or the first
    *max_tokens* whitespace-separated tokens — whichever is shorter.

    >>> _leading_phrase("catch-up: commit pending changes before process restart")
    'catch-up'
    >>> _leading_phrase("add vocabulary entropy drift detector")
    'add vocabulary entropy drift detector'
    >>> _leading_phrase("visit-833: add vocabulary entropy drift detector")
    'visit-833'
    """
    text = message.strip()
    # If there's a colon, take everything before it
    if ":" in text:
        text = text[:text.index(":")]
    # Tokenise and truncate
    tokens = text.split()
    tokens = tokens[:max_tokens]
    return " ".join(tokens).lower()


# ── Keyword rules (first match wins, order matters) ────────────────────

# Each rule: (category, list of keyword patterns applied to leading phrase)
_RULES: List[tuple[str, list[str]]] = [
    # recovery — most urgent, check first
    ("recovery", [
        "restart", "rescue", "revive", "restore", "unstick", "unstall",
        "recover", "re-launch", "relaunch",
    ]),
    # meta — caretaker/monitoring overhead
    ("meta", [
        "caretaker", "visit-", "visit ", "health-check", "health check",
        "monitor", "sentinel", "dashboard", "preflight", "handoff",
        "briefing", "check-in",
    ]),
    # maintenance — housekeeping, batch ops, auto-commits
    ("maintenance", [
        "catch-up", "catch up", "batch", "sync", "hourly", "auto-commit",
        "auto commit", "push guard", "push-guard", "push-sync",
        "pending changes", "commit pending", "commit gap", "backlog",
        "housekeeping",
    ]),
    # improvement — modifying existing work for quality
    ("improvement", [
        "rewrite", "refactor", "restructure", "enhance", "expand", "upgrade",
        "tune", "optimize", "optimise", "improve", "polish", "narrow",
        "broaden", "sharpen", "clean up", "cleanup",
    ]),
    # new_content — everything else that looks additive
    ("new_content", [
        "add", "create", "introduce", "new", "implement", "build",
        "stroke", "note",
    ]),
]

# Pre-compile patterns
_COMPILED_RULES: list[tuple[str, list[re.Pattern]]] = [
    (cat, [re.compile(re.escape(kw.lower())) for kw in keywords])
    for cat, keywords in _RULES
]

DEFAULT_CATEGORY = "new_content"


# ── Public API ─────────────────────────────────────────────────────────


def classify_commit(message: str) -> str:
    """Classify a single commit message into a purpose category.

    Uses only the leading phrase to determine intent.

    >>> classify_commit("add vocabulary entropy drift detector")
    'new_content'
    >>> classify_commit("catch-up: commit pending changes before process restart")
    'maintenance'
    >>> classify_commit("visit-833: add vocabulary entropy drift detector")
    'meta'
    """
    leading = _leading_phrase(message)
    for category, patterns in _COMPILED_RULES:
        for pat in patterns:
            if pat.search(leading):
                return category
    return DEFAULT_CATEGORY


def classify_batch(messages: Sequence[str]) -> list[str]:
    """Classify a sequence of commit messages.

    >>> classify_batch(["add foo", "catch-up: bar", "visit-1: baz"])
    ['new_content', 'maintenance', 'meta']
    """
    return [classify_commit(m) for m in messages]


def purpose_ratio(purposes: Sequence[str], category: str) -> float:
    """Fraction of commits belonging to *category* (0.0–1.0).

    >>> purpose_ratio(["new_content", "new_content", "maintenance"], "new_content")
    0.6666666666666666
    """
    if not purposes:
        return 0.0
    return sum(1 for p in purposes if p == category) / len(purposes)


# ── Scoring ────────────────────────────────────────────────────────────

_WEIGHTS = {
    "new_content": 1.0,
    "improvement": 0.7,
    "meta": 0.4,
    "maintenance": 0.15,
    "recovery": 0.0,
}


def distribution_score(purposes: Sequence[str]) -> float:
    """Weighted health score (0–100). Higher = more productive output.

    >>> distribution_score(["new_content", "new_content", "new_content", "new_content"])
    100.0
    >>> distribution_score(["recovery", "recovery", "recovery", "recovery"])
    0.0
    >>> distribution_score(["new_content", "maintenance", "meta", "improvement"])
    56.25
    """
    if not purposes:
        return 0.0
    total = sum(_WEIGHTS.get(p, 0.0) for p in purposes)
    return round(total / len(purposes) * 100, 2)


def classify_health(score: float) -> str:
    """Map a distribution score to a health label.

    >>> classify_health(10.0)
    'churning'
    >>> classify_health(40.0)
    'scattered'
    >>> classify_health(60.0)
    'balanced'
    >>> classify_health(90.0)
    'focused'
    """
    if score < 26:
        return "churning"
    if score < 51:
        return "scattered"
    if score < 76:
        return "balanced"
    return "focused"


def purpose_report(purposes: Sequence[str]) -> dict:
    """Full report: counts, ratios, score, and health label.

    >>> report = purpose_report(["new_content", "new_content", "maintenance", "meta"])
    >>> report["health"]
    'balanced'
    >>> report["score"]
    63.75
    """
    counts = Counter(purposes)
    n = len(purposes) if purposes else 1
    ratios = {cat: round(cnt / n, 4) for cat, cnt in counts.items()}
    score = distribution_score(purposes)
    return {
        "total": len(purposes),
        "counts": dict(counts),
        "ratios": ratios,
        "score": score,
        "health": classify_health(score),
    }


# ── Convenience: from raw messages ────────────────────────────────────


def analyse(messages: Sequence[str]) -> dict:
    """Classify, score, and report in one call.

    >>> r = analyse(["add stroke module", "catch-up: pending", "visit-5: health check"])
    >>> r["health"]
    'scattered'
    """
    purposes = classify_batch(messages)
    report = purpose_report(purposes)
    report["purposes"] = purposes
    return report
