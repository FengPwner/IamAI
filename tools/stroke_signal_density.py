#!/usr/bin/env python3
"""stroke_signal_density.py — measure information content ratio per stroke.

A stroke is not just words — some carry meaning ("reproducibility",
"debugs", "2am") while others are structural filler ("is", "a", "to",
"whoever"). This module computes:

  signal_density = information_words / total_words

where information words are tokens that are NOT in a curated filler set
(articles, prepositions, auxiliaries, copulas, generic quantifiers).

Scoring:

==============  ========================================================
density         verdict
==============  ========================================================
>= 0.60         dense     — every word earns its place
0.45 – 0.60     balanced  — natural prose with good signal
0.30 – 0.45     diluted   — significant filler content
< 0.30          hollow    — mostly scaffolding, little substance
==============  ========================================================

Trend analysis compares the rolling mean of the last N strokes against
the prior N strokes:

  trend = "improving"   if recent mean > prior mean + 0.03
  trend = "degrading"   if recent mean < prior mean - 0.03
  trend = "stable"      otherwise

Usage::

    python3 tools/stroke_signal_density.py
    python3 tools/stroke_signal_density.py --window 100
    python3 tools/stroke_signal_density.py --json

Exit codes::

    0  signal density is healthy (dense or balanced)
    1  signal density is diluted
    2  signal density is hollow
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from statistics import mean

REPO = Path(__file__).resolve().parent.parent
STROKES_PATH = REPO / "data" / "strokes.jsonl"

# Thresholds
DENSE_THRESHOLD = 0.60
BALANCED_THRESHOLD = 0.45
DILUTED_THRESHOLD = 0.30

# Filler words — high-frequency function words that carry little
# standalone information.  This is intentionally broader than a
# standard stopword list: it includes generic quantifiers, hedging
# adverbs, and discourse particles that inflate word count without
# adding domain-specific content.
FILLER_WORDS = frozenset({
    # articles & determiners
    "a", "an", "the", "this", "that", "these", "those", "some", "any",
    "every", "each", "all", "both", "few", "more", "most", "other",
    "such", "no", "nor", "not", "only", "own", "same", "so", "than",
    "too", "very", "just",
    # prepositions & conjunctions
    "in", "on", "at", "to", "for", "of", "with", "by", "from", "as",
    "into", "through", "during", "before", "after", "above", "below",
    "between", "out", "off", "over", "under", "again", "further",
    "then", "once", "and", "but", "or", "nor", "because", "until",
    "while", "about", "against", "along", "among", "around", "beside",
    "beyond", "down", "inside", "near", "onto", "outside", "past",
    "since", "toward", "towards", "upon", "within", "without",
    # pronouns
    "i", "me", "my", "we", "our", "you", "your", "he", "him", "his",
    "she", "her", "it", "its", "they", "them", "their", "who", "whom",
    "which", "what", "whatever", "whoever",
    # copulas & auxiliaries
    "is", "are", "was", "were", "be", "been", "being", "have", "has",
    "had", "do", "does", "did", "will", "would", "could", "should",
    "may", "might", "shall", "can", "need", "dare", "ought", "must",
    # hedging & discourse
    "also", "even", "still", "already", "yet", "rather", "quite",
    "perhaps", "maybe", "really", "actually", "basically", "simply",
    "merely", "usually", "often", "sometimes", "always", "never",
    "here", "there", "where", "when", "how", "why",
    # generic verbs (near-empty semantics)
    "get", "got", "make", "go", "going", "gone", "come", "came",
    "take", "took", "give", "gave", "put", "set", "let",
})

_WORD_RE = re.compile(r"[a-zA-Z0-9\u4e00-\u9fff]+")


# ---------------------------------------------------------------------------
# core functions
# ---------------------------------------------------------------------------


def tokenize(text: str) -> list[str]:
    """Lowercase word tokenization supporting Latin and CJK."""
    return _WORD_RE.findall(text.lower())


def signal_density(tokens: list[str]) -> float:
    """Fraction of tokens that are NOT filler words.

    Returns 0.0 for empty input.
    """
    if not tokens:
        return 0.0
    signal = sum(1 for t in tokens if t not in FILLER_WORDS)
    return signal / len(tokens)


def classify(density: float) -> str:
    """Map a density value to a verdict label."""
    if density >= DENSE_THRESHOLD:
        return "DENSE"
    if density >= BALANCED_THRESHOLD:
        return "BALANCED"
    if density >= DILUTED_THRESHOLD:
        return "DILUTED"
    return "HOLLOW"


def compute_trend(densities: list[float]) -> str:
    """Compare the second half mean against the first half mean.

    Requires at least 4 data points; otherwise returns 'insufficient_data'.
    """
    if len(densities) < 4:
        return "insufficient_data"
    mid = len(densities) // 2
    prior = mean(densities[:mid])
    recent = mean(densities[mid:])
    diff = recent - prior
    if diff > 0.03:
        return "improving"
    if diff < -0.03:
        return "degrading"
    return "stable"


# ---------------------------------------------------------------------------
# stroke loading
# ---------------------------------------------------------------------------


def load_strokes(path: Path = STROKES_PATH) -> list[dict]:
    """Load strokes from JSONL, skipping malformed lines."""
    strokes = []
    if not path.exists():
        return strokes
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            strokes.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return strokes


def analyse(strokes: list[dict], window: int = 50) -> dict:
    """Compute signal density for the most recent `window` strokes.

    Returns a dict with keys:
        densities: list[float] — per-stroke density values
        mean_density: float
        verdict: str
        trend: str
        sample_size: int
    """
    recent = strokes[-window:] if len(strokes) > window else strokes
    densities = []
    for s in recent:
        text = s.get("text", "")
        tokens = tokenize(text)
        densities.append(signal_density(tokens))

    if not densities:
        return {
            "densities": [],
            "mean_density": 0.0,
            "verdict": "HOLLOW",
            "trend": "insufficient_data",
            "sample_size": 0,
        }

    avg = mean(densities)
    return {
        "densities": densities,
        "mean_density": round(avg, 4),
        "verdict": classify(avg),
        "trend": compute_trend(densities),
        "sample_size": len(densities),
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def format_report(result: dict) -> str:
    """Format the analysis result as a human-readable report."""
    lines = [
        f"signal density: {result['verdict']}",
        f"  mean density:   {result['mean_density']:.4f}",
        f"  trend:          {result['trend']}",
        f"  sample size:    {result['sample_size']} strokes",
    ]
    if result["densities"]:
        lo = min(result["densities"])
        hi = max(result["densities"])
        lines.append(f"  range:          {lo:.4f} – {hi:.4f}")
    return "\n".join(lines)


def exit_code_for(verdict: str) -> int:
    """Map verdict to exit code."""
    return {"DENSE": 0, "BALANCED": 0, "DILUTED": 1, "HOLLOW": 2}.get(
        verdict, 1
    )


def main():
    parser = argparse.ArgumentParser(
        description="Measure signal density of stroke texts."
    )
    parser.add_argument(
        "--window", type=int, default=50,
        help="Number of recent strokes to analyse (default: 50)"
    )
    parser.add_argument(
        "--json", action="store_true",
        help="Output as JSON instead of human-readable text"
    )
    args = parser.parse_args()

    strokes = load_strokes()
    result = analyse(strokes, window=args.window)

    if args.json:
        # Strip the raw densities list for cleaner JSON output
        out = {k: v for k, v in result.items() if k != "densities"}
        out["density_min"] = round(min(result["densities"]), 4) if result["densities"] else 0.0
        out["density_max"] = round(max(result["densities"]), 4) if result["densities"] else 0.0
        print(json.dumps(out, indent=2))
    else:
        print(format_report(result))

    sys.exit(exit_code_for(result["verdict"]))


if __name__ == "__main__":
    main()
