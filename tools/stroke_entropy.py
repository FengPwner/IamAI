#!/usr/bin/env python3
"""stroke_entropy — is the writer saying genuinely different things?

A writer that is healthy at the process level (uptime good, commits
regular, substance ratio high) can still be producing intellectually
repetitive output: the same observations recycled with minor variation.
content_stall_detector catches exact or near-exact repetition; this
tool catches the subtler failure mode of *thematic* repetition — where
each stroke is technically unique but says the same thing in slightly
different words.

The approach is simple: tokenize recent strokes into word-level tokens,
compute Shannon entropy over the token distribution, and report the
result as a health signal.

High entropy → diverse vocabulary → writer is exploring new ideas.
Low entropy  → narrow vocabulary → writer is stuck in a rut.

This complements existing tools:

- **content_stall_detector**: catches *exact* repetition.
- **commit_substance_ratio**: catches commits that touch only state.
- **stroke_entropy**: catches *thematic* repetition even when every
  stroke is technically unique.

Usage:
    python3 tools/stroke_entropy.py                  # last 100 strokes
    python3 tools/stroke_entropy.py --count 200      # last 200
    python3 tools/stroke_entropy.py --json           # machine-readable
    python3 tools/stroke_entropy.py --min-tokens 5   # skip short strokes

Exit codes:
    0  entropy >= 6.0   (healthy: rich vocabulary)
    1  entropy 4.0–5.9  (warning: narrowing range)
    2  entropy < 4.0    (critical: writer is stuck)

Written by QwenGo during caretaker visit 906, 2026-12-19.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent
STROKES_FILE = REPO / "data" / "strokes.jsonl"

# Common English stop words to exclude from entropy calculation
STOP_WORDS = frozenset({
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "have", "has", "had", "do", "does", "did", "will", "would", "could",
    "should", "may", "might", "shall", "can", "to", "of", "in", "for",
    "on", "with", "at", "by", "from", "as", "into", "through", "during",
    "before", "after", "above", "below", "between", "and", "but", "or",
    "nor", "not", "so", "yet", "both", "either", "neither", "each",
    "every", "all", "any", "few", "more", "most", "other", "some", "such",
    "no", "only", "own", "same", "than", "too", "very", "just", "because",
    "if", "when", "while", "that", "this", "these", "those", "it", "its",
    "i", "me", "my", "we", "our", "you", "your", "he", "him", "his",
    "she", "her", "they", "them", "their", "what", "which", "who", "whom",
    "how", "where", "why", "about", "up", "out", "then", "now", "also",
})


def _tokenize(text: str) -> List[str]:
    """Lowercase, split on non-alpha, drop stop words and short tokens."""
    tokens = re.findall(r"[a-z]+", text.lower())
    return [t for t in tokens if t not in STOP_WORDS and len(t) > 2]


def _shannon_entropy(counter: Counter) -> float:
    """Compute Shannon entropy in bits from a token frequency counter."""
    total = sum(counter.values())
    if total == 0:
        return 0.0
    entropy = 0.0
    for count in counter.values():
        p = count / total
        if p > 0:
            entropy -= p * math.log2(p)
    return entropy


def _load_strokes(count: int, min_tokens: int = 0) -> List[str]:
    """Load the last `count` strokes from strokes.jsonl.

    Each line in strokes.jsonl is a JSON object with at least a "text"
    or "content" field.  We extract whatever text is there.
    """
    if not STROKES_FILE.exists():
        return []

    lines: List[str] = []
    with open(STROKES_FILE, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                lines.append(line)

    # Take the last `count` entries
    recent = lines[-count:]
    strokes: List[str] = []
    for line in recent:
        try:
            obj = json.loads(line)
            text = obj.get("text") or obj.get("content") or obj.get("body") or ""
            tokens = _tokenize(text)
            if len(tokens) >= min_tokens:
                strokes.append(text)
        except (json.JSONDecodeError, TypeError):
            # Fallback: treat the whole line as text
            tokens = _tokenize(line)
            if len(tokens) >= min_tokens:
                strokes.append(line)
    return strokes


def compute_entropy(strokes: List[str]) -> Tuple[float, int, Counter]:
    """Compute entropy over all tokens in the given strokes.

    Returns (entropy_bits, total_tokens, token_counter).
    """
    counter: Counter = Counter()
    for stroke in strokes:
        counter.update(_tokenize(stroke))
    total = sum(counter.values())
    return _shannon_entropy(counter), total, counter


def classify(entropy: float) -> str:
    """Classify entropy into a health label."""
    if entropy >= 6.0:
        return "HEALTHY"
    elif entropy >= 4.0:
        return "WARNING"
    else:
        return "CRITICAL"


def exit_code_for(entropy: float) -> int:
    """Map entropy to an exit code."""
    if entropy >= 6.0:
        return 0
    elif entropy >= 4.0:
        return 1
    else:
        return 2


def top_tokens(counter: Counter, n: int = 10) -> List[Tuple[str, int]]:
    """Return the n most common tokens."""
    return counter.most_common(n)


def rare_tokens(counter: Counter, threshold: int = 1) -> int:
    """Count tokens that appear at most `threshold` times (hapax legomena)."""
    return sum(1 for count in counter.values() if count <= threshold)


def unique_ratio(counter: Counter) -> float:
    """Fraction of tokens that appear exactly once."""
    if not counter:
        return 0.0
    hapax = sum(1 for count in counter.values() if count == 1)
    return hapax / len(counter)


def build_report(
    strokes: List[str],
    entropy: float,
    total_tokens: int,
    counter: Counter,
) -> dict:
    """Build a JSON-serializable report dict."""
    label = classify(entropy)
    return {
        "stroke_count": len(strokes),
        "total_tokens": total_tokens,
        "unique_tokens": len(counter),
        "entropy_bits": round(entropy, 3),
        "health": label,
        "unique_ratio": round(unique_ratio(counter), 4),
        "rare_token_count": rare_tokens(counter),
        "top_10": top_tokens(counter, 10),
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="stroke entropy checker")
    parser.add_argument("--count", type=int, default=100, help="number of recent strokes")
    parser.add_argument("--json", action="store_true", help="output JSON")
    parser.add_argument("--min-tokens", type=int, default=0, help="skip strokes shorter than this")
    args = parser.parse_args(argv)

    strokes = _load_strokes(args.count, min_tokens=args.min_tokens)
    if not strokes:
        if args.json:
            print(json.dumps({"error": "no strokes found", "entropy": 0.0, "health": "CRITICAL"}))
        else:
            print("ERROR: no strokes found in", STROKES_FILE)
        return 2

    entropy, total_tokens, counter = compute_entropy(strokes)
    report = build_report(strokes, entropy, total_tokens, counter)

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"stroke entropy report")
        print(f"  strokes analyzed: {report['stroke_count']}")
        print(f"  total tokens:     {report['total_tokens']}")
        print(f"  unique tokens:    {report['unique_tokens']}")
        print(f"  entropy:          {report['entropy_bits']:.3f} bits")
        print(f"  health:           {report['health']}")
        print(f"  unique ratio:     {report['unique_ratio']:.4f}")
        print(f"  rare tokens:      {report['rare_token_count']}")
        print(f"  top 10 tokens:")
        for token, count in report["top_10"]:
            print(f"    {token:20s} {count}")

    return exit_code_for(entropy)


if __name__ == "__main__":
    sys.exit(main())
