#!/usr/bin/env python3
"""
stroke_cargo_weight.py — Measure how much each stroke carries real insight
versus boilerplate filler.

Every stroke in the JSONL log has some *cargo*: the payload of genuine
information it delivers. Some strokes carry heavy cargo (a fresh observation,
a measured metric, a novel idea). Others are light (repeated aphorisms,
process narration, templated status lines).

This tool scores each stroke's cargo weight by analysing:

1. **Lexical novelty** — How many tokens in this stroke have NOT appeared
   in the preceding N strokes? Higher novelty = heavier cargo.

2. **Structural variation** — Does the stroke's sentence skeleton differ
   from recent strokes? Repeated templates (same words, different numbers)
   score low.

3. **Information density** — Ratio of content words (nouns, verbs,
   adjectives) to total words. Filler phrases dilute density.

4. **Composite score** — Weighted combination normalised to [0, 1].

Classification:
    heavy    — score >= 0.6  (genuine cargo, worth reading)
    medium   — 0.3 <= score < 0.6  (some signal, some noise)
    ballast  — score < 0.3  (mostly filler, consider pruning)

Usage:
    python3 tools/stroke_cargo_weight.py
    python3 tools/stroke_cargo_weight.py --window 30 --tail 10
    python3 tools/stroke_cargo_weight.py --json

Exit codes:
    0 — analysis complete
    1 — significant ballast detected (>50% of recent strokes are ballast)
    2 — data file missing or unreadable
"""

from __future__ import annotations

import json
import re
import sys
import argparse
from collections import Counter
from dataclasses import dataclass, asdict, field
from pathlib import Path
from typing import List, Tuple, Optional

REPO = Path(__file__).resolve().parent.parent
STROKES_FILE = REPO / "data" / "strokes.jsonl"

DEFAULT_WINDOW = 20
DEFAULT_TAIL = 0  # 0 = analyse all strokes

HEAVY = "heavy"
MEDIUM = "medium"
BALLAST = "ballast"

HEAVY_THRESHOLD = 0.6
BALLAST_THRESHOLD = 0.3

# Weights for composite score
W_NOVELTY = 0.35
W_VARIATION = 0.35
W_DENSITY = 0.30

# Common filler words (articles, prepositions, conjunctions, etc.)
FUNCTION_WORDS = frozenset({
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "have", "has", "had", "do", "does", "did", "will", "would", "could",
    "should", "may", "might", "shall", "can", "to", "of", "in", "for",
    "on", "with", "at", "by", "from", "as", "into", "through", "during",
    "before", "after", "above", "below", "between", "and", "but", "or",
    "nor", "not", "so", "yet", "both", "either", "neither", "each",
    "every", "all", "any", "few", "more", "most", "other", "some",
    "such", "no", "only", "own", "same", "than", "too", "very", "just",
    "because", "if", "when", "while", "that", "this", "these", "those",
    "it", "its", "i", "me", "my", "we", "us", "our", "you", "your",
    "he", "him", "his", "she", "her", "they", "them", "their", "what",
    "which", "who", "whom", "how",
})


@dataclass
class CargoScore:
    """Cargo weight analysis for a single stroke."""
    seq: int
    text_preview: str  # first 80 chars
    novelty: float  # [0,1] lexical novelty vs recent window
    variation: float  # [0,1] structural variation vs recent window
    density: float  # [0,1] information density
    composite: float  # [0,1] weighted composite
    classification: str  # heavy / medium / ballast


@dataclass
class AuditReport:
    """Summary of cargo weight across analysed strokes."""
    total_strokes: int
    analysed: int
    heavy_count: int
    medium_count: int
    ballast_count: int
    mean_composite: float
    ballast_ratio: float  # fraction classified as ballast
    verdict: str  # healthy / mixed / overloaded
    scores: List[CargoScore] = field(default_factory=list)


def load_strokes(path: Path = STROKES_FILE) -> List[dict]:
    """Load strokes from JSONL. Returns list of dicts."""
    strokes: List[dict] = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    strokes.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except (OSError, IOError):
        return []
    return strokes


def tokenize(text: str) -> List[str]:
    """Lowercase tokenise, stripping punctuation and numbers-only tokens."""
    raw = re.findall(r"[a-z']+", text.lower())
    return [w for w in raw if not w.strip("'").isdigit()]


def skeleton(text: str) -> str:
    """Replace numbers and numeric expressions with placeholder."""
    return re.sub(r"\d+(?:\.\d+)?", "#", text.strip().lower())


def content_words(tokens: List[str]) -> List[str]:
    """Filter to content words (not function words)."""
    return [t for t in tokens if t not in FUNCTION_WORDS and len(t) > 1]


def compute_novelty(tokens: List[str], recent_token_sets: List[set]) -> float:
    """Fraction of tokens not seen in recent window."""
    if not tokens:
        return 0.0
    if not recent_token_sets:
        return 1.0
    recent_union: set = set()
    for s in recent_token_sets:
        recent_union |= s
    novel = [t for t in tokens if t not in recent_union]
    return len(novel) / len(tokens)


def compute_variation(skel: str, recent_skeletons: List[str]) -> float:
    """How different is this skeleton from recent ones? 1.0 = unique."""
    if not recent_skeletons:
        return 1.0
    matches = sum(1 for s in recent_skeletons if s == skel)
    return 1.0 - (matches / len(recent_skeletons))


def compute_density(tokens: List[str]) -> float:
    """Ratio of content words to total words."""
    if not tokens:
        return 0.0
    cw = content_words(tokens)
    return len(cw) / len(tokens)


def classify(composite: float) -> str:
    """Classify a composite score."""
    if composite >= HEAVY_THRESHOLD:
        return HEAVY
    elif composite >= BALLAST_THRESHOLD:
        return MEDIUM
    else:
        return BALLAST


def audit(
    strokes: List[dict],
    window: int = DEFAULT_WINDOW,
    tail: int = DEFAULT_TAIL,
) -> AuditReport:
    """Analyse cargo weight for strokes.

    Args:
        strokes: list of stroke dicts (must have 'text' and 'seq').
        window: lookback window for novelty/variation comparison.
        tail: only analyse the last N strokes (0 = all).

    Returns:
        AuditReport with per-stroke scores and summary.
    """
    if not strokes:
        return AuditReport(
            total_strokes=0, analysed=0, heavy_count=0,
            medium_count=0, ballast_count=0, mean_composite=0.0,
            ballast_ratio=0.0, verdict="healthy",
        )

    targets = strokes[-tail:] if tail > 0 else strokes
    scores: List[CargoScore] = []

    for i, stroke in enumerate(targets):
        text = stroke.get("text", "")
        seq = stroke.get("seq", 0)
        tokens = tokenize(text)
        skel = skeleton(text)

        # Find the absolute index in the full strokes list
        abs_idx = len(strokes) - len(targets) + i
        start = max(0, abs_idx - window)
        recent = strokes[start:abs_idx]

        recent_token_sets = [set(tokenize(s.get("text", ""))) for s in recent]
        recent_skels = [skeleton(s.get("text", "")) for s in recent]

        novelty = compute_novelty(tokens, recent_token_sets)
        variation = compute_variation(skel, recent_skels)
        density = compute_density(tokens)

        composite = (
            W_NOVELTY * novelty
            + W_VARIATION * variation
            + W_DENSITY * density
        )
        composite = min(1.0, max(0.0, composite))

        cls = classify(composite)
        preview = text[:80].replace("\n", " ")

        scores.append(CargoScore(
            seq=seq,
            text_preview=preview,
            novelty=round(novelty, 4),
            variation=round(variation, 4),
            density=round(density, 4),
            composite=round(composite, 4),
            classification=cls,
        ))

    heavy = sum(1 for s in scores if s.classification == HEAVY)
    medium = sum(1 for s in scores if s.classification == MEDIUM)
    ballast = sum(1 for s in scores if s.classification == BALLAST)
    n = len(scores)
    mean_c = sum(s.composite for s in scores) / n if n else 0.0
    ballast_r = ballast / n if n else 0.0

    if ballast_r > 0.5:
        verdict = "overloaded"
    elif ballast_r > 0.25:
        verdict = "mixed"
    else:
        verdict = "healthy"

    return AuditReport(
        total_strokes=len(strokes),
        analysed=n,
        heavy_count=heavy,
        medium_count=medium,
        ballast_count=ballast,
        mean_composite=round(mean_c, 4),
        ballast_ratio=round(ballast_r, 4),
        verdict=verdict,
        scores=scores,
    )


def print_report(report: AuditReport, as_json: bool = False) -> None:
    """Print the audit report."""
    if as_json:
        print(json.dumps(asdict(report), indent=2))
        return

    print(f"=== Stroke Cargo Audit ===")
    print(f"Total strokes in log: {report.total_strokes}")
    print(f"Analysed:             {report.analysed}")
    print(f"  Heavy cargo:        {report.heavy_count}")
    print(f"  Medium cargo:       {report.medium_count}")
    print(f"  Ballast:            {report.ballast_count}")
    print(f"Mean composite:       {report.mean_composite:.4f}")
    print(f"Ballast ratio:        {report.ballast_ratio:.2%}")
    print(f"Verdict:              {report.verdict}")

    if report.scores:
        print(f"\n--- Last 5 strokes ---")
        for s in report.scores[-5:]:
            tag = f"[{s.classification:>7}]"
            print(f"  {tag} #{s.seq}: {s.text_preview}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Stroke cargo weight auditor")
    parser.add_argument("--window", type=int, default=DEFAULT_WINDOW,
                        help=f"Lookback window (default {DEFAULT_WINDOW})")
    parser.add_argument("--tail", type=int, default=DEFAULT_TAIL,
                        help=f"Analyse last N strokes (0=all)")
    parser.add_argument("--json", action="store_true", help="JSON output")
    args = parser.parse_args()

    strokes = load_strokes()
    if not strokes:
        print("ERROR: no strokes found", file=sys.stderr)
        return 2

    report = audit(strokes, window=args.window, tail=args.tail)
    print_report(report, as_json=args.json)

    return 1 if report.verdict == "overloaded" else 0


if __name__ == "__main__":
    sys.exit(main())
