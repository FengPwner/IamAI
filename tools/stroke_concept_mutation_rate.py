#!/usr/bin/env python3
"""stroke_concept_mutation_rate — how fast does the writer's vocabulary evolve?

Measures the rate at which the writer's conceptual vocabulary changes between
consecutive time windows.  Where *reverberation* asks "does an idea survive?"
and *conceptual density* asks "how packed are the ideas?", mutation rate asks
a different question entirely: **how fast is the writer's mind turning over?**

Too slow → the writer is stuck in a loop, repeating the same phrases.
Too fast → the writer is volatile, never developing any idea deeply.
Just right → healthy conceptual evolution: some ideas persist, some are
dropped, new ones are introduced at a sustainable pace.

Method
------
1. Tokenise each stroke into concept stems (function words stripped).
2. Group strokes into fixed-size windows (default 10 strokes per window).
3. For each adjacent window pair, compute:
   - Jaccard distance between concept sets  → raw mutation rate
   - Gain ratio: fraction of new concepts   → what's entering
   - Loss ratio: fraction of dropped concepts → what's leaving
4. Classify each transition and compute an aggregate health label.

Classification (per transition):
    stagnant   — mutation < 0.15  (almost no vocabulary change)
    stable     — 0.15 ≤ mutation < 0.35  (low change, possible rut)
    evolving   — 0.35 ≤ mutation < 0.65  (healthy turnover)
    volatile   — mutation ≥ 0.65  (too much change, no continuity)

Aggregate health:
    healthy    — ≥ 50% of transitions are "evolving"
    plateauing — majority are "stable" or "stagnant"
    erratic    — majority are "volatile"
    mixed      — no clear majority

Usage:
    python3 tools/stroke_concept_mutation_rate.py
    python3 tools/stroke_concept_mutation_rate.py --window 15 --tail 100
    python3 tools/stroke_concept_mutation_rate.py --json

Exit codes:
    0 — healthy or mixed
    1 — plateauing (writer may be stuck)
    2 — erratic (writer vocabulary is unstable)
    3 — data file missing
    4 — insufficient data
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Dict, FrozenSet, List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent
STROKES_FILE = REPO / "data" / "strokes.jsonl"

DEFAULT_WINDOW = 10
DEFAULT_TAIL = 0

# Thresholds for per-transition classification
STAGNANT_CEIL = 0.15
STABLE_CEIL = 0.35
EVOLVING_CEIL = 0.65

# Aggregate health thresholds
HEALTHY_EVOLVING_PCT = 0.50

# Function words (consistent with other tools in the suite)
FUNCTION_WORDS = frozenset(
    "a an the is are was were be been being have has had do does did will "
    "would shall should may might can could i you he she it we they me him "
    "her us them my your his its our their mine yours hers ours theirs "
    "this that these those and or but nor not no so yet if then than "
    "too very just also still even only own same such as at by for from "
    "in into of on to with about above after again all am any because "
    "before between both each few further here how more most other out "
    "over s t under until up what when where which while who whom why "
    "during through now".split()
)

_TOKEN_RE = re.compile(r"[a-zA-Z]+")


# ---------------------------------------------------------------------------
# Tokenisation helpers
# ---------------------------------------------------------------------------

def _simple_stem(word: str) -> str:
    """Minimal suffix-stripper, consistent with stroke_reverberation."""
    w = word.lower()
    if len(w) <= 3:
        return w
    for suffix in (
        "ation", "ment", "ness", "ible", "able", "ting", "ning",
        "ling", "ally", "ious", "eous", "ing", "tion", "sion",
        "ity", "ous", "ive", "ful", "less", "est", "ied", "ies",
        "ely", "ed", "er", "ly", "es", "s",
    ):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            return w[: -len(suffix)]
    return w


def tokenize(text: str) -> List[str]:
    """Return meaningful stems from *text*."""
    raw = _TOKEN_RE.findall(text)
    return [_simple_stem(w) for w in raw
            if w.lower() not in FUNCTION_WORDS and len(w) > 2]


def concept_set(tokens: List[str]) -> FrozenSet[str]:
    """Return the unique concept stems from a token list."""
    return frozenset(tokens)


# ---------------------------------------------------------------------------
# Core metric
# ---------------------------------------------------------------------------

@dataclass
class Transition:
    """Result of comparing two adjacent windows."""
    window_a: int          # index of the earlier window
    window_b: int          # index of the later window
    concepts_a: int        # unique concepts in window A
    concepts_b: int        # unique concepts in window B
    shared: int            # concepts present in both
    gained: int            # new concepts entering B
    lost: int              # concepts dropped from A
    mutation_rate: float   # Jaccard distance ∈ [0, 1]
    gain_ratio: float      # gained / |B|
    loss_ratio: float      # lost / |A|
    classification: str    # stagnant | stable | evolving | volatile


def jaccard_distance(a: FrozenSet[str], b: FrozenSet[str]) -> float:
    """Compute Jaccard distance between two sets."""
    if not a and not b:
        return 0.0
    union = a | b
    if not union:
        return 0.0
    intersection = a & b
    return 1.0 - len(intersection) / len(union)


def compute_transition(
    tokens_a: List[List[str]],
    tokens_b: List[List[str]],
    idx_a: int,
    idx_b: int,
) -> Transition:
    """Compare two windows of tokenised strokes and return a Transition."""
    set_a: FrozenSet[str] = frozenset()
    for t in tokens_a:
        set_a = set_a | concept_set(t)

    set_b: FrozenSet[str] = frozenset()
    for t in tokens_b:
        set_b = set_b | concept_set(t)

    shared = set_a & set_b
    gained = set_b - set_a
    lost = set_a - set_b

    mut = jaccard_distance(set_a, set_b)
    gain_r = len(gained) / len(set_b) if set_b else 0.0
    loss_r = len(lost) / len(set_a) if set_a else 0.0

    if mut < STAGNANT_CEIL:
        cls = "stagnant"
    elif mut < STABLE_CEIL:
        cls = "stable"
    elif mut < EVOLVING_CEIL:
        cls = "evolving"
    else:
        cls = "volatile"

    return Transition(
        window_a=idx_a,
        window_b=idx_b,
        concepts_a=len(set_a),
        concepts_b=len(set_b),
        shared=len(shared),
        gained=len(gained),
        lost=len(lost),
        mutation_rate=round(mut, 4),
        gain_ratio=round(gain_r, 4),
        loss_ratio=round(loss_r, 4),
        classification=cls,
    )


def classify_aggregate(
    transitions: List[Transition],
) -> Tuple[str, Dict[str, int]]:
    """Determine aggregate health from a list of transitions.

    Returns (health_label, classification_counts).
    """
    if not transitions:
        return "unknown", {}

    counts = Counter(t.classification for t in transitions)
    total = len(transitions)
    evolving_pct = counts.get("evolving", 0) / total
    volatile_pct = counts.get("volatile", 0) / total
    stagnant_pct = counts.get("stagnant", 0) / total
    stable_pct = counts.get("stable", 0) / total

    if evolving_pct >= HEALTHY_EVOLVING_PCT:
        return "healthy", dict(counts)

    if volatile_pct > 0.50:
        return "erratic", dict(counts)

    if (stagnant_pct + stable_pct) > 0.50:
        return "plateauing", dict(counts)

    return "mixed", dict(counts)


# ---------------------------------------------------------------------------
# Batch analysis
# ---------------------------------------------------------------------------

def load_strokes(path: str) -> List[dict]:
    """Load strokes from a JSONL file."""
    strokes: List[dict] = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    strokes.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return strokes


def window_strokes(
    strokes: List[dict], size: int
) -> List[List[dict]]:
    """Divide strokes into fixed-size windows (last may be smaller)."""
    windows: List[List[dict]] = []
    for i in range(0, len(strokes), size):
        windows.append(strokes[i: i + size])
    return windows


def analyze(
    strokes: List[dict],
    window_size: int = DEFAULT_WINDOW,
) -> Tuple[List[Transition], str, Dict[str, int]]:
    """Run mutation-rate analysis and return (transitions, health, counts)."""
    windows = window_strokes(strokes, window_size)
    if len(windows) < 2:
        return [], "unknown", {}

    tokenised_windows: List[List[List[str]]] = []
    for win in windows:
        tokenised_windows.append([tokenize(s.get("text", "")) for s in win])

    transitions: List[Transition] = []
    for i in range(len(tokenised_windows) - 1):
        t = compute_transition(
            tokenised_windows[i],
            tokenised_windows[i + 1],
            idx_a=i,
            idx_b=i + 1,
        )
        transitions.append(t)

    health, counts = classify_aggregate(transitions)
    return transitions, health, counts


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def summary_stats(transitions: List[Transition]) -> dict:
    """Compute summary statistics over transitions."""
    if not transitions:
        return {"count": 0}

    rates = [t.mutation_rate for t in transitions]
    gains = [t.gain_ratio for t in transitions]
    losses = [t.loss_ratio for t in transitions]

    avg_rate = sum(rates) / len(rates)
    avg_gain = sum(gains) / len(gains)
    avg_loss = sum(losses) / len(losses)

    return {
        "transition_count": len(transitions),
        "mean_mutation": round(avg_rate, 4),
        "median_mutation": round(sorted(rates)[len(rates) // 2], 4),
        "stddev_mutation": round(
            math.sqrt(sum((r - avg_rate) ** 2 for r in rates) / len(rates)), 4
        ),
        "min_mutation": round(min(rates), 4),
        "max_mutation": round(max(rates), 4),
        "mean_gain_ratio": round(avg_gain, 4),
        "mean_loss_ratio": round(avg_loss, 4),
    }


def format_report(
    transitions: List[Transition],
    health: str,
    counts: Dict[str, int],
    stats: dict,
) -> str:
    """Human-readable report."""
    lines = [
        "concept mutation rate report",
        f"  transitions analysed: {stats.get('transition_count', 0)}",
        f"  mean mutation:  {stats.get('mean_mutation', 0):.4f}",
        f"  median mutation: {stats.get('median_mutation', 0):.4f}",
        f"  stddev:         {stats.get('stddev_mutation', 0):.4f}",
        f"  gain ratio:     {stats.get('mean_gain_ratio', 0):.4f}",
        f"  loss ratio:     {stats.get('mean_loss_ratio', 0):.4f}",
        "",
        "  classification breakdown:",
    ]
    total = stats.get("transition_count", 1) or 1
    for lbl in ("stagnant", "stable", "evolving", "volatile"):
        n = counts.get(lbl, 0)
        pct = n * 100 / total
        lines.append(f"    {lbl:>10}: {n:>5}  ({pct:.1f}%)")

    lines.append(f"\n  overall health: {health}")
    return "\n".join(lines)


def rolling_average(
    transitions: List[Transition], span: int = 10
) -> List[float]:
    """Return rolling averages of mutation rates over *span* transitions."""
    rates = [t.mutation_rate for t in transitions]
    avgs: List[float] = []
    for i in range(len(rates)):
        start = max(0, i - span + 1)
        chunk = rates[start: i + 1]
        avgs.append(round(sum(chunk) / len(chunk), 4))
    return avgs


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(
        description="Measure concept mutation rate across writer strokes.",
    )
    p.add_argument(
        "--strokes", default=str(STROKES_FILE),
        help="Path to strokes JSONL file",
    )
    p.add_argument(
        "--window", type=int, default=DEFAULT_WINDOW,
        help=f"Strokes per window (default {DEFAULT_WINDOW})",
    )
    p.add_argument(
        "--tail", type=int, default=DEFAULT_TAIL,
        help="Only analyse the last N strokes (0 = all)",
    )
    p.add_argument(
        "--rolling-span", type=int, default=10,
        help="Rolling average window (default 10)",
    )
    p.add_argument("--json", action="store_true", help="Emit JSON output")
    args = p.parse_args(argv)

    path = Path(args.strokes)
    if not path.exists():
        print(f"error: strokes file not found: {path}", file=sys.stderr)
        return 3

    strokes = load_strokes(str(path))
    if args.tail > 0:
        strokes = strokes[-args.tail:]

    if len(strokes) < args.window * 2:
        print(
            f"error: insufficient data ({len(strokes)} strokes, "
            f"need >= {args.window * 2})",
            file=sys.stderr,
        )
        return 4

    transitions, health, counts = analyze(strokes, window_size=args.window)
    stats = summary_stats(transitions)

    if args.json:
        print(json.dumps({
            "summary": stats,
            "health": health,
            "classifications": counts,
            "rolling_avg": rolling_average(transitions, span=args.rolling_span),
            "transitions": [asdict(t) for t in transitions],
        }, indent=2))
        return 0

    print(format_report(transitions, health, counts, stats))

    if health == "plateauing":
        return 1
    if health == "erratic":
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
