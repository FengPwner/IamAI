#!/usr/bin/env python3
"""
stroke_staleness_monitor.py — composite health score for writer output.

A healthy automated writer produces *diverse, novel, balanced* content.
Staleness is the silent failure mode: the liveness check passes
(strokes are flowing at the right cadence), but the *substance* has
decayed — the same aphorisms rephrased with different numbers, the same
stroke kind repeated, the same vocabulary recycled.

This monitor combines four independent signals into one composite score:

1. **Skeleton diversity** (0–100): structural uniqueness of recent strokes.
   Each stroke text is reduced to a *skeleton* (numbers → N, punctuation
   stripped, whitespace normalised). diversity = distinct / total in the
   window. Multiply by 100.

2. **Vocabulary novelty** (0–100): fraction of tokens in the recent
   window that do NOT appear in the older anchor window. A high score
   means the writer is introducing new words; a low score means it is
   recycling the same lexicon.

3. **Kind balance** (0–100): Shannon entropy of stroke-kind distribution
   in the recent window, normalised against the maximum possible entropy
   for 6 kinds. score = (H / H_max) × 100.

4. **Echo density** (0–100): fraction of consecutive stroke *pairs* whose
   skeletons differ by more than a threshold. score = non_echo_pairs /
   total_pairs × 100.

Composite = weighted mean (default weights: 0.30, 0.25, 0.25, 0.20).

Classification:
    ≥ 70  fresh      — healthy, varied output
    50–69 aging      — early signs of repetition, tolerable
    30–49 stale      — needs intervention (restart, prompt rotation)
    < 30  dead       — writer is producing noise, stop and investigate

Usage:
    python3 tools/stroke_staleness_monitor.py
    python3 tools/stroke_staleness_monitor.py --tail 50 --json
    python3 tools/stroke_staleness_monitor.py --weights 0.4 0.2 0.2 0.2
"""

import argparse
import json
import math
import os
import re
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
STROKES_FILE = REPO_ROOT / "data" / "strokes.jsonl"

SKELETON_RE = re.compile(r"\d+")
PUNCT_RE = re.compile(r"[^\w\s]")
WS_RE = re.compile(r"\s+")


def skeleton(text: str) -> str:
    """Reduce stroke text to a structural template.

    Numbers are replaced with 'N', punctuation stripped, whitespace
    normalised. The result captures phrasing without variable data.
    """
    s = SKELETON_RE.sub("N", text)
    s = PUNCT_RE.sub("", s)
    s = WS_RE.sub(" ", s).strip().lower()
    return s


def tokenize(text: str) -> list[str]:
    """Lowercase tokenise, stripping punctuation and short tokens."""
    s = PUNCT_RE.sub("", text.lower())
    return [w for w in s.split() if len(w) > 2]


def shannon_entropy(counts: Counter) -> float:
    """Shannon entropy in bits from a Counter."""
    total = sum(counts.values())
    if total == 0:
        return 0.0
    h = 0.0
    for c in counts.values():
        if c > 0:
            p = c / total
            h -= p * math.log2(p)
    return h


def load_strokes(tail: int = 60) -> list[dict]:
    """Load the last `tail` strokes from strokes.jsonl."""
    if not STROKES_FILE.exists():
        return []
    lines = STROKES_FILE.read_text().strip().splitlines()
    strokes = []
    for line in lines[-tail:]:
        line = line.strip()
        if not line:
            continue
        try:
            strokes.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return strokes


def score_skeleton_diversity(strokes: list[dict]) -> float:
    """Fraction of structurally distinct skeletons in the window."""
    if not strokes:
        return 0.0
    skels = [skeleton(s.get("text", "")) for s in strokes]
    distinct = len(set(skels))
    return (distinct / len(skels)) * 100


def score_vocabulary_novelty(recent: list[dict], anchor: list[dict]) -> float:
    """Fraction of recent tokens not seen in the anchor window."""
    if not recent:
        return 0.0  # no recent data means nothing to score
    if not anchor:
        return 50.0  # neutral when no anchor to compare against
    anchor_tokens = set()
    for s in anchor:
        anchor_tokens.update(tokenize(s.get("text", "")))
    recent_tokens = []
    for s in recent:
        recent_tokens.extend(tokenize(s.get("text", "")))
    if not recent_tokens:
        return 0.0
    novel = sum(1 for t in recent_tokens if t not in anchor_tokens)
    return (novel / len(recent_tokens)) * 100


def score_kind_balance(strokes: list[dict]) -> float:
    """Normalised Shannon entropy of stroke kind distribution."""
    if not strokes:
        return 0.0
    kinds = Counter(s.get("kind", "unknown") for s in strokes)
    h = shannon_entropy(kinds)
    # max entropy for 6 equally-likely kinds
    h_max = math.log2(6) if len(kinds) > 1 else 1.0
    if h_max == 0:
        return 0.0
    return min((h / h_max) * 100, 100.0)


def score_echo_density(strokes: list[dict]) -> float:
    """Fraction of consecutive pairs that are NOT near-duplicates."""
    if len(strokes) < 2:
        return 100.0
    skels = [skeleton(s.get("text", "")) for s in strokes]
    total_pairs = len(skels) - 1
    non_echo = sum(1 for i in range(total_pairs) if skels[i] != skels[i + 1])
    return (non_echo / total_pairs) * 100


def compute_composite(
    strokes: list[dict],
    weights: tuple[float, float, float, float] = (0.30, 0.25, 0.25, 0.20),
) -> dict:
    """Compute the composite staleness score and per-signal breakdown."""
    if not strokes:
        return {
            "composite": 0.0,
            "classification": "dead",
            "signals": {
                "skeleton_diversity": 0.0,
                "vocabulary_novelty": 0.0,
                "kind_balance": 0.0,
                "echo_density": 0.0,
            },
            "stroke_count": 0,
        }

    # split into anchor (older 40%) and recent (newer 60%)
    split = max(1, int(len(strokes) * 0.4))
    anchor = strokes[:split]
    recent = strokes[split:]

    sd = score_skeleton_diversity(recent)
    vn = score_vocabulary_novelty(recent, anchor)
    kb = score_kind_balance(recent)
    ed = score_echo_density(recent)

    composite = (
        weights[0] * sd + weights[1] * vn + weights[2] * kb + weights[3] * ed
    )

    if composite >= 70:
        classification = "fresh"
    elif composite >= 50:
        classification = "aging"
    elif composite >= 30:
        classification = "stale"
    else:
        classification = "dead"

    return {
        "composite": round(composite, 1),
        "classification": classification,
        "signals": {
            "skeleton_diversity": round(sd, 1),
            "vocabulary_novelty": round(vn, 1),
            "kind_balance": round(kb, 1),
            "echo_density": round(ed, 1),
        },
        "stroke_count": len(strokes),
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Composite staleness monitor for automated writer output."
    )
    parser.add_argument(
        "--tail", type=int, default=60,
        help="Number of recent strokes to analyse (default: 60)",
    )
    parser.add_argument(
        "--weights", nargs=4, type=float,
        default=[0.30, 0.25, 0.25, 0.20],
        metavar=("W_SKEL", "W_VOCAB", "W_KIND", "W_ECHO"),
        help="Weights for the four signals (default: 0.30 0.25 0.25 0.20)",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="Output machine-readable JSON instead of human text",
    )
    args = parser.parse_args()

    strokes = load_strokes(tail=args.tail)
    result = compute_composite(strokes, weights=tuple(args.weights))

    if args.json:
        print(json.dumps(result, indent=2))
        return

    sig = result["signals"]
    print(f"Staleness Monitor — {result['stroke_count']} strokes analysed")
    print(f"  Composite: {result['composite']}/100  ({result['classification']})")
    print(f"  Skeleton diversity: {sig['skeleton_diversity']}/100")
    print(f"  Vocabulary novelty: {sig['vocabulary_novelty']}/100")
    print(f"  Kind balance:       {sig['kind_balance']}/100")
    print(f"  Echo density:       {sig['echo_density']}/100")


if __name__ == "__main__":
    main()
