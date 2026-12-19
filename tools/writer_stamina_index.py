#!/usr/bin/env python3
"""writer_stamina_index — how long can a writer sustain quality output?

A freshly restarted writer produces diverse, substantive strokes. Over
time — hours, sometimes days — the output degrades: strokes get shorter,
vocabulary narrows, repetition increases. This is not a bug; it is an
inevitable consequence of finite creative range within a single session.

The stamina index answers a concrete operational question: **when should
the writer be restarted?** Too early wastes the settling cost; too late
accumulates low-value strokes that dilute every other metric.

The tool computes stamina from three degradation signals over a sliding
window within the current session:

1. **Length decay**: median stroke length (chars) compared to the first
   quartile of the session. When the ratio drops below 0.7, the writer
   is running on fumes.

2. **Vocabulary narrowing**: unique-token ratio in the current window
   compared to the session baseline. A drop below 0.6 signals thematic
   exhaustion even when individual strokes are not repeating.

3. **Template lock**: fraction of strokes in the window that match one
   of the session's own high-frequency templates (prefix of ≥10 chars
   appearing ≥3 times). Above 0.4 means the writer is filling in blanks.

Each signal produces a 0–1 score; the stamina index is the geometric
mean of the three (penalises any single failure mode without requiring
all three to trigger simultaneously).

Health thresholds:

  STAMINA  ≥ 0.7  → HEALTHY   (keep writing)
  STAMINA  0.4–0.69 → WARNING  (consider restart within next cycle)
  STAMINA  < 0.4   → CRITICAL (restart now; output is degrading)

Usage:
    python3 tools/writer_stamina_index.py
    python3 tools/writer_stamina_index.py --window 50   # last 50 strokes
    python3 tools/writer_stamina_index.py --json

Exit codes:
    0  stamina ≥ 0.7
    1  stamina 0.4–0.69
    2  stamina < 0.4

Written by QwenGo during caretaker visit 908, 2026-12-19.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent
STROKES_FILE = REPO / "data" / "strokes.jsonl"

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
})


# ── core helpers ────────────────────────────────────────────────────────


def _load_strokes(path: Path = STROKES_FILE, limit: Optional[int] = None) -> List[Dict[str, Any]]:
    """Load strokes from JSONL file; last `limit` if specified."""
    if not path.exists():
        return []
    strokes = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                strokes.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    if limit is not None:
        strokes = strokes[-limit:]
    return strokes


def _tokenize(text: str) -> List[str]:
    """Lowercase, split on non-alpha, drop stop words and short tokens."""
    tokens = re.findall(r"[a-z]+", text.lower())
    return [t for t in tokens if t not in STOP_WORDS and len(t) > 2]


def _unique_ratio(tokens: List[str]) -> float:
    """Fraction of tokens that appear exactly once (hapax legomena)."""
    if not tokens:
        return 1.0
    counts = Counter(tokens)
    hapax = sum(1 for v in counts.values() if v == 1)
    return hapax / len(counts)


def _find_templates(texts: List[str], min_prefix: int = 10, min_count: int = 3) -> List[str]:
    """Find recurring prefix templates in a list of stroke texts."""
    prefix_counter: Counter = Counter()
    for text in texts:
        if len(text) < min_prefix:
            continue
        prefix = text[:min_prefix]
        prefix_counter[prefix] += 1
    return [p for p, c in prefix_counter.items() if c >= min_count]


def _template_lock_fraction(texts: List[str], templates: List[str]) -> float:
    """Fraction of texts matching any known template prefix."""
    if not texts or not templates:
        return 0.0
    matches = sum(1 for t in texts if any(t.startswith(p) for p in templates))
    return matches / len(texts)


# ── stamina computation ─────────────────────────────────────────────────


def _length_decay_score(baseline_lengths: List[int], window_lengths: List[int]) -> float:
    """Ratio of window median to baseline median, clamped to [0, 1]."""
    if not baseline_lengths or not window_lengths:
        return 1.0
    baseline_med = statistics.median(baseline_lengths)
    window_med = statistics.median(window_lengths)
    if baseline_med == 0:
        return 1.0
    ratio = window_med / baseline_med
    return max(0.0, min(1.0, ratio))


def _vocabulary_score(baseline_ratio: float, window_ratio: float) -> float:
    """Ratio of window unique-ratio to baseline, clamped to [0, 1]."""
    if baseline_ratio == 0:
        return 1.0
    ratio = window_ratio / baseline_ratio
    return max(0.0, min(1.0, ratio))


def _template_score(lock_fraction: float) -> float:
    """Inverse of template lock: 1.0 = no templates, 0.0 = all templates."""
    return max(0.0, 1.0 - lock_fraction)


def compute_stamina(
    strokes: List[Dict[str, Any]],
    window_size: int = 30,
) -> Dict[str, Any]:
    """Compute the writer stamina index from a list of stroke dicts.

    Returns a dict with stamina score (0–1), per-signal breakdowns,
    health classification, and diagnostic details.
    """
    if len(strokes) < window_size + 10:
        return {
            "stamina": 1.0,
            "health": "HEALTHY",
            "reason": "insufficient data for stamina analysis",
            "stroke_count": len(strokes),
            "min_required": window_size + 10,
            "length_score": 1.0,
            "vocab_score": 1.0,
            "template_score": 1.0,
        }

    # Split into baseline (first 75%) and window (last window_size)
    baseline_strokes = strokes[:-window_size]
    window_strokes = strokes[-window_size:]

    baseline_texts = [s.get("text", "") for s in baseline_strokes]
    window_texts = [s.get("text", "") for s in window_strokes]

    # 1. Length decay
    baseline_lengths = [len(t) for t in baseline_texts if t]
    window_lengths = [len(t) for t in window_texts if t]
    length_score = _length_decay_score(baseline_lengths, window_lengths)

    # 2. Vocabulary narrowing
    baseline_tokens = _tokenize(" ".join(baseline_texts))
    window_tokens = _tokenize(" ".join(window_texts))
    baseline_ur = _unique_ratio(baseline_tokens)
    window_ur = _unique_ratio(window_tokens)
    vocab_score = _vocabulary_score(baseline_ur, window_ur)

    # 3. Template lock
    templates = _find_templates(baseline_texts)
    lock_frac = _template_lock_fraction(window_texts, templates)
    template_score = _template_score(lock_frac)

    # Geometric mean (0 if any component is 0)
    if length_score == 0 or vocab_score == 0 or template_score == 0:
        stamina = 0.0
    else:
        stamina = (length_score * vocab_score * template_score) ** (1.0 / 3.0)

    stamina = round(stamina, 4)

    # Health classification
    if stamina >= 0.7:
        health = "HEALTHY"
    elif stamina >= 0.4:
        health = "WARNING"
    else:
        health = "CRITICAL"

    return {
        "stamina": stamina,
        "health": health,
        "stroke_count": len(strokes),
        "window_size": window_size,
        "baseline_count": len(baseline_strokes),
        "length_score": round(length_score, 4),
        "vocab_score": round(vocab_score, 4),
        "template_score": round(template_score, 4),
        "baseline_median_len": round(statistics.median(baseline_lengths), 1) if baseline_lengths else 0,
        "window_median_len": round(statistics.median(window_lengths), 1) if window_lengths else 0,
        "baseline_unique_ratio": round(baseline_ur, 4),
        "window_unique_ratio": round(window_ur, 4),
        "template_count": len(templates),
        "template_lock_fraction": round(lock_frac, 4),
    }


def format_report(result: Dict[str, Any]) -> str:
    """Format stamina result as human-readable text."""
    lines = [
        f"writer stamina index: {result['stamina']:.4f}  [{result['health']}]",
        "",
    ]
    if "reason" in result:
        lines.append(f"  note: {result['reason']}")
        lines.append(f"  strokes available: {result['stroke_count']} (need {result['min_required']})")
        return "\n".join(lines)

    lines.extend([
        f"  length decay   {result['length_score']:.4f}  "
        f"(baseline median {result['baseline_median_len']} → "
        f"window median {result['window_median_len']})",
        f"  vocabulary     {result['vocab_score']:.4f}  "
        f"(unique ratio {result['baseline_unique_ratio']:.4f} → "
        f"{result['window_unique_ratio']:.4f})",
        f"  template lock  {result['template_score']:.4f}  "
        f"({result['template_count']} templates, "
        f"lock fraction {result['template_lock_fraction']:.4f})",
        "",
        f"  strokes analysed: {result['stroke_count']}  "
        f"(baseline {result['baseline_count']}, window {result['window_size']})",
    ])
    return "\n".join(lines)


# ── CLI ─────────────────────────────────────────────────────────────────


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Measure writer stamina — how long can output quality be sustained?"
    )
    parser.add_argument(
        "--window", type=int, default=30,
        help="Number of recent strokes to use as the analysis window (default: 30)"
    )
    parser.add_argument(
        "--count", type=int, default=None,
        help="Total number of recent strokes to load (default: all)"
    )
    parser.add_argument(
        "--json", action="store_true",
        help="Output machine-readable JSON"
    )
    args = parser.parse_args()

    strokes = _load_strokes(limit=args.count)
    result = compute_stamina(strokes, window_size=args.window)

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(format_report(result))

    if result["health"] == "HEALTHY":
        return 0
    elif result["health"] == "WARNING":
        return 1
    else:
        return 2


if __name__ == "__main__":
    sys.exit(main())
