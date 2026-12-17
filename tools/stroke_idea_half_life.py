#!/usr/bin/env python3
"""stroke_idea_half_life.py — measure how quickly ideas decay in the writing stream.

each stroke introduces some set of words (ideas, concepts, vocabulary).
over time, those words either:

  - get reused by later strokes (the idea persists)
  - never appear again (the idea died)

the idea half-life answers one question:

    "how many strokes does it take for half of a stroke's unique
     vocabulary to stop appearing in subsequent writing?"

this is different from novelty or vocabulary entropy. those measure
the present moment. idea half-life measures *persistence* — whether
the system builds on what it wrote, or abandons every thought immediately.

formula:
    for each stroke at position i:
        unique_words_i  = set of content words in stroke i
                            (excluding stop words, digits, punctuation)
        for each subsequent stroke j > i:
            survival_ratio(j) = |unique_words_i ∩ words_in_window(i+1..j)|
                                / |unique_words_i|
        half_life_i = number of strokes until survival_ratio drops below 0.5

    aggregate half_life = median of all half_life_i values

classifications:
    enduring     >= 40 strokes  (ideas persist for a long time)
    sustained    >= 20 and < 40 (solid conceptual continuity)
    transient    >= 10 and < 20 (ideas fade fairly quickly)
    ephemeral    >= 5  and < 10 (barely any conceptual stickiness)
    vanishing    <  5           (every stroke is a fresh start)

input:
    data/strokes.jsonl     (stroke texts for vocabulary analysis)

usage:
    python3 tools/stroke_idea_half_life.py
    python3 tools/stroke_idea_half_life.py --tail 200
    python3 tools/stroke_idea_half_life.py --json
    python3 tools/stroke_idea_half_life.py --window 50

exit codes:
    0 — enduring or sustained (>= 20)
    1 — transient (>= 10 and < 20)
    2 — ephemeral or vanishing (< 10)
    3 — error (insufficient data)
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_STROKES = REPO / "data" / "strokes.jsonl"

# ---------------------------------------------------------------------------
# Stop words — common English words that don't carry ideas
# ---------------------------------------------------------------------------

STOP_WORDS = frozenset("""
a an the and or but not no nor so yet is are was were be been being
am do does did done have has had having will would shall should can
could may might must that this these those it its i me my we our
you your he him his she her they them their what which who whom
whose how when where why if then than too very just also only
about above after again all any at because before below between
both during each few for from further here into itself more most
other out over own same some such until while with within without
of on to up down off as by for in of on at to
""".split())


def tokenize(text: str) -> list[str]:
    """Extract content words from text, lowercased, excluding stop words."""
    words = re.findall(r'[a-zA-Z]{2,}', text.lower())
    return [w for w in words if w not in STOP_WORDS]


def compute_half_life_for_stroke(
    unique_words: set[str],
    subsequent_token_lists: list[list[str]],
) -> int | None:
    """Return the number of strokes until half the unique words stop appearing.

    Args:
        unique_words: set of content words from the source stroke
        subsequent_token_lists: list of token lists for each subsequent stroke

    Returns:
        Number of strokes until survival_ratio < 0.5, or None if it never drops.
    """
    if not unique_words:
        return None

    total = len(unique_words)
    threshold = total * 0.5

    for idx, tokens in enumerate(subsequent_token_lists):
        window_words = set(tokens)
        surviving = len(unique_words & window_words)
        if surviving < threshold:
            return idx + 1

    # Ideas never dropped below 50% within the observed window
    return None


def compute_idea_half_lives(
    strokes: list[dict],
    window: int | None = None,
) -> dict:
    """Compute idea half-life for each stroke and aggregate.

    Args:
        strokes: list of stroke dicts with 'text' field
        window: optional max lookahead window (None = full)

    Returns:
        dict with per-stroke half-lives, aggregate stats, and classification.
    """
    if len(strokes) < 3:
        return {
            "error": "insufficient data",
            "count": len(strokes),
            "half_lives": [],
            "median": None,
            "mean": None,
            "classification": "vanishing",
        }

    # Pre-tokenize all strokes
    all_tokens = [tokenize(s.get("text", "")) for s in strokes]

    half_lives = []
    per_stroke = []

    for i, tokens in enumerate(all_tokens):
        unique = set(tokens)
        if not unique:
            continue

        # Determine lookahead range
        end = len(all_tokens)
        if window is not None:
            end = min(end, i + 1 + window)

        subsequent = all_tokens[i + 1:end]
        if not subsequent:
            continue

        hl = compute_half_life_for_stroke(unique, subsequent)

        if hl is not None:
            half_lives.append(hl)
            per_stroke.append({
                "seq": strokes[i].get("seq", i + 1),
                "unique_words": len(unique),
                "half_life": hl,
            })
        else:
            # Ideas survived the entire lookahead window
            capped = len(subsequent)
            half_lives.append(capped)
            per_stroke.append({
                "seq": strokes[i].get("seq", i + 1),
                "unique_words": len(unique),
                "half_life": capped,
                "capped": True,
            })

    if not half_lives:
        return {
            "error": "no computable half-lives",
            "count": len(strokes),
            "half_lives": [],
            "median": None,
            "mean": None,
            "classification": "vanishing",
        }

    sorted_hl = sorted(half_lives)
    n = len(sorted_hl)
    median = sorted_hl[n // 2] if n % 2 == 1 else (sorted_hl[n // 2 - 1] + sorted_hl[n // 2]) / 2.0
    mean = sum(half_lives) / n

    # Classification
    if median >= 40:
        classification = "enduring"
    elif median >= 20:
        classification = "sustained"
    elif median >= 10:
        classification = "transient"
    elif median >= 5:
        classification = "ephemeral"
    else:
        classification = "vanishing"

    # Trend detection: compare first half vs second half
    mid = n // 2
    if mid >= 3:
        first_half = sum(half_lives[:mid]) / mid
        second_half = sum(half_lives[mid:]) / (n - mid)
        if second_half > first_half * 1.2:
            trend = "improving"
        elif second_half < first_half * 0.8:
            trend = "degrading"
        else:
            trend = "stable"
    else:
        trend = "insufficient_data"

    return {
        "count": len(strokes),
        "computable": n,
        "median": round(median, 1),
        "mean": round(mean, 1),
        "min": min(half_lives),
        "max": max(half_lives),
        "classification": classification,
        "trend": trend,
        "per_stroke": per_stroke,
    }


def load_strokes(path: Path, tail: int | None = None) -> list[dict]:
    """Load strokes from JSONL file."""
    if not path.exists():
        return []

    strokes = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    strokes.append(json.loads(line))
                except json.JSONDecodeError:
                    continue

    if tail is not None and tail > 0:
        strokes = strokes[-tail:]

    return strokes


def format_text_report(result: dict) -> str:
    """Format result as human-readable text."""
    if "error" in result:
        return f"error: {result['error']} (count: {result.get('count', 0)})"

    lines = [
        f"idea half-life: {result['median']} strokes ({result['classification']})",
        f"  mean: {result['mean']}  min: {result['min']}  max: {result['max']}",
        f"  computed from {result['computable']}/{result['count']} strokes",
        f"  trend: {result['trend']}",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Measure how quickly ideas decay in the writing stream."
    )
    parser.add_argument(
        "--strokes",
        type=Path,
        default=DEFAULT_STROKES,
        help="Path to strokes JSONL file",
    )
    parser.add_argument(
        "--tail",
        type=int,
        default=None,
        help="Only analyze the last N strokes",
    )
    parser.add_argument(
        "--window",
        type=int,
        default=None,
        help="Maximum lookahead window per stroke",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output JSON instead of text",
    )
    args = parser.parse_args()

    strokes = load_strokes(args.strokes, tail=args.tail)

    if len(strokes) < 3:
        if args.json:
            print(json.dumps({"error": "insufficient data", "count": len(strokes)}))
        else:
            print(f"error: insufficient data ({len(strokes)} strokes, need at least 3)")
        return 3

    result = compute_idea_half_lives(strokes, window=args.window)

    if args.json:
        # Remove per_stroke detail for cleaner JSON output unless small
        output = {k: v for k, v in result.items() if k != "per_stroke"}
        if result.get("computable", 0) <= 50:
            output["per_stroke"] = result.get("per_stroke", [])
        print(json.dumps(output, indent=2))
    else:
        print(format_text_report(result))

    # Exit code based on classification
    classification = result.get("classification", "vanishing")
    if classification in ("enduring", "sustained"):
        return 0
    elif classification == "transient":
        return 1
    else:
        return 2


if __name__ == "__main__":
    sys.exit(main())
