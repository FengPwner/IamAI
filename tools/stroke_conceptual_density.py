#!/usr/bin/env python3
"""
stroke_conceptual_density.py — Measure how many distinct ideas each stroke
carries relative to its length.

Where stroke_cargo_weight asks "is this stroke boilerplate or insight?",
conceptual density asks a sharper question: **how densely packed are the
ideas?**  A 200-word stroke with one idea is low density; a 20-word stroke
with three distinct observations is high density.

Method:
    1. Tokenise the stroke text into words.
    2. Strip function words (articles, prepositions, conjunctions).
    3. Identify *concept tokens* — unique content-word stems.
    4. Compute density = unique_concepts / total_content_words.
    5. Apply a repetition penalty: if the same concept-word appears
       more than twice, the excess occurrences reduce density.

Classification (score in [0, 1]):
    rich     — score >= 0.55  (dense, idea-rich prose)
    moderate — 0.30 <= score < 0.55  (balanced)
    thin     — score < 0.30  (verbose, idea-sparse — padding)

Usage:
    python3 tools/stroke_conceptual_density.py
    python3 tools/stroke_conceptual_density.py --window 30 --tail 20
    python3 tools/stroke_conceptual_density.py --json

Exit codes:
    0 — overall density is rich or moderate
    1 — overall density is thin (majority of recent strokes are thin)
    2 — data file missing or unreadable
    3 — insufficient data (< 3 strokes)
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

DEFAULT_WINDOW = 20   # context window for baseline comparison
DEFAULT_TAIL = 0      # 0 = analyse all strokes

RICH = "rich"
MODERATE = "moderate"
THIN = "thin"

RICH_THRESHOLD = 0.55
THIN_THRESHOLD = 0.30

# Weights for composite score
W_RAW_DENSITY = 0.50
W_REPETITION_PENALTY = 0.30
W_BREVITY_BONUS = 0.20

# ── function words (same set as cargo_weight for consistency) ───────────────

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
    "it", "its", "i", "me", "my", "we", "our", "you", "your", "he",
    "him", "his", "she", "her", "they", "them", "their", "what", "which",
    "who", "whom", "how", "where", "there", "here", "then", "now",
    "also", "about", "up", "out", "over", "under", "again", "once",
    "still", "even", "much", "many", "well", "back", "like", "make",
    "made", "get", "got", "go", "went", "gone", "come", "came",
    "take", "took", "give", "gave", "know", "knew", "think", "thought",
    "say", "said", "tell", "told", "see", "saw", "look", "use",
    "find", "want", "need", "thing", "things",
})


# ── data structures ─────────────────────────────────────────────────────────

@dataclass
class StrokeDensity:
    """Per-stroke conceptual density result."""
    seq: int
    text_preview: str
    total_words: int
    content_words: int
    unique_concepts: int
    raw_density: float
    repetition_penalty: float
    brevity_bonus: float
    composite_score: float
    classification: str


@dataclass
class DensityReport:
    """Aggregate report over a set of strokes."""
    strokes_analysed: int
    mean_density: float
    median_density: float
    rich_count: int
    moderate_count: int
    thin_count: int
    rich_pct: float
    moderate_pct: float
    thin_pct: float
    overall: str
    stroke_details: List[StrokeDensity] = field(default_factory=list)


# ── core logic ──────────────────────────────────────────────────────────────

def tokenise(text: str) -> List[str]:
    """Lowercase tokenise, stripping punctuation and digits-only tokens."""
    text = text.lower()
    tokens = re.findall(r"[a-z'\u2019]+", text)
    return [t.strip("'") for t in tokens if t.strip("'") and not t.strip("'").isdigit()]


def content_words(tokens: List[str]) -> List[str]:
    """Filter out function words, return only content-bearing tokens."""
    return [t for t in tokens if t not in FUNCTION_WORDS and len(t) > 1]


def stem_simple(word: str) -> str:
    """Minimal suffix-stripping stemmer (good enough for density scoring)."""
    if len(word) <= 3:
        return word
    # strip common English suffixes
    for suffix in ("ing", "tion", "ness", "ment", "able", "ible",
                   "ful", "less", "ous", "ive", "ly", "ed", "er", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[:-len(suffix)]
    return word


def compute_raw_density(cw: List[str]) -> float:
    """Ratio of unique concept stems to total content words."""
    if not cw:
        return 0.0
    stems = [stem_simple(w) for w in cw]
    unique = len(set(stems))
    return unique / len(stems)


def compute_repetition_penalty(cw: List[str]) -> float:
    """Penalise over-repeated concepts. Returns a value in [0, 1].

    1.0 = no repetition problem (no stem appears more than twice).
    0.0 = extreme repetition (every stem appears many times).
    """
    if not cw:
        return 1.0
    stems = [stem_simple(w) for w in cw]
    counts = Counter(stems)
    total_excess = sum(max(0, c - 2) for c in counts.values())
    max_possible_excess = len(stems) - 2 if len(stems) > 2 else 0
    if max_possible_excess <= 0:
        return 1.0
    penalty_ratio = total_excess / max_possible_excess
    return max(0.0, 1.0 - penalty_ratio)


def compute_brevity_bonus(cw: List[str]) -> float:
    """Reward concise strokes.

    Shorter strokes with the same number of unique concepts score higher.
    Score: 1.0 for <= 10 content words, decaying to ~0.3 at 100+ words.
    """
    n = len(cw)
    if n == 0:
        return 0.0
    if n <= 10:
        return 1.0
    # logarithmic decay
    import math
    return max(0.2, 1.0 - 0.3 * math.log10(n / 10))


def score_stroke(text: str, seq: int = 0) -> StrokeDensity:
    """Score a single stroke's conceptual density."""
    tokens = tokenise(text)
    cw = content_words(tokens)
    raw = compute_raw_density(cw)
    rep = compute_repetition_penalty(cw)
    brev = compute_brevity_bonus(cw)

    composite = (
        W_RAW_DENSITY * raw
        + W_REPETITION_PENALTY * rep
        + W_BREVITY_BONUS * brev
    )
    composite = round(min(1.0, max(0.0, composite)), 4)

    if composite >= RICH_THRESHOLD:
        classification = RICH
    elif composite >= THIN_THRESHOLD:
        classification = MODERATE
    else:
        classification = THIN

    preview = text[:60].replace("\n", " ")
    if len(text) > 60:
        preview += "..."

    return StrokeDensity(
        seq=seq,
        text_preview=preview,
        total_words=len(tokens),
        content_words=len(cw),
        unique_concepts=len(set(stem_simple(w) for w in cw)) if cw else 0,
        raw_density=round(raw, 4),
        repetition_penalty=round(rep, 4),
        brevity_bonus=round(brev, 4),
        composite_score=composite,
        classification=classification,
    )


def classify_overall(rich_pct: float, thin_pct: float) -> str:
    """Classify the overall set of strokes."""
    if thin_pct > 0.50:
        return THIN
    if rich_pct >= 0.40:
        return RICH
    return MODERATE


def analyse_strokes(strokes: List[dict]) -> DensityReport:
    """Analyse a list of stroke dicts and return a DensityReport."""
    details = []
    for s in strokes:
        text = s.get("text", "")
        seq = s.get("seq", 0)
        if not text.strip():
            continue
        details.append(score_stroke(text, seq))

    if not details:
        return DensityReport(
            strokes_analysed=0, mean_density=0.0, median_density=0.0,
            rich_count=0, moderate_count=0, thin_count=0,
            rich_pct=0.0, moderate_pct=0.0, thin_pct=0.0,
            overall=THIN, stroke_details=[],
        )

    scores = [d.composite_score for d in details]
    n = len(scores)
    mean_d = sum(scores) / n
    sorted_scores = sorted(scores)
    if n % 2 == 0:
        median_d = (sorted_scores[n // 2 - 1] + sorted_scores[n // 2]) / 2
    else:
        median_d = sorted_scores[n // 2]

    rich_c = sum(1 for d in details if d.classification == RICH)
    moderate_c = sum(1 for d in details if d.classification == MODERATE)
    thin_c = sum(1 for d in details if d.classification == THIN)

    return DensityReport(
        strokes_analysed=n,
        mean_density=round(mean_d, 4),
        median_density=round(median_d, 4),
        rich_count=rich_c,
        moderate_count=moderate_c,
        thin_count=thin_c,
        rich_pct=round(rich_c / n, 4),
        moderate_pct=round(moderate_c / n, 4),
        thin_pct=round(thin_c / n, 4),
        overall=classify_overall(rich_c / n, thin_c / n),
        stroke_details=details,
    )


# ── I/O helpers ─────────────────────────────────────────────────────────────

def load_strokes(path: Path, tail: int = 0) -> List[dict]:
    """Load strokes from JSONL file."""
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
    if tail > 0:
        strokes = strokes[-tail:]
    return strokes


def format_report(report: DensityReport) -> str:
    """Human-readable report."""
    lines = [
        f"conceptual density report",
        f"  strokes analysed: {report.strokes_analysed}",
        f"  mean density:     {report.mean_density:.3f}",
        f"  median density:   {report.median_density:.3f}",
        f"  rich:     {report.rich_count:>4}  ({report.rich_pct:.0%})",
        f"  moderate: {report.moderate_count:>4}  ({report.moderate_pct:.0%})",
        f"  thin:     {report.thin_count:>4}  ({report.thin_pct:.0%})",
        f"  overall:  {report.overall}",
    ]
    return "\n".join(lines)


# ── CLI ─────────────────────────────────────────────────────────────────────

def main() -> int:
    parser = argparse.ArgumentParser(
        description="Measure conceptual density of writer strokes.",
    )
    parser.add_argument("--strokes", type=str, default=str(STROKES_FILE),
                        help="Path to strokes JSONL file")
    parser.add_argument("--tail", type=int, default=DEFAULT_TAIL,
                        help="Analyse only the last N strokes (0=all)")
    parser.add_argument("--json", action="store_true",
                        help="Output JSON instead of human-readable text")
    args = parser.parse_args()

    path = Path(args.strokes)
    if not path.exists():
        print(f"error: strokes file not found: {path}", file=sys.stderr)
        return 2

    strokes = load_strokes(path, tail=args.tail)
    if len(strokes) < 3:
        print(f"error: insufficient data ({len(strokes)} strokes, need >= 3)",
              file=sys.stderr)
        return 3

    report = analyse_strokes(strokes)

    if args.json:
        data = asdict(report)
        # remove verbose details in JSON mode unless small
        if len(data.get("stroke_details", [])) > 50:
            data["stroke_details"] = data["stroke_details"][-50:]
        print(json.dumps(data, indent=2))
    else:
        print(format_report(report))

    if report.overall == THIN:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
