#!/usr/bin/env python3
"""stroke_topic_drift.py — measure how much a writer's topic drifts within
a session.

A healthy automated writer stays *on-mission*: each stroke contributes
to the same project, references the same vocabulary, and builds on
prior context.  Over long sessions, however, context-window pressure
and prompt drift can cause the writer to wander — producing coherent
sentences that are nonetheless about something *else*.

Topic drift is the silent failure mode: the liveness check passes
(strokes are flowing), the quality metrics pass (vocabulary is rich,
sentences are varied), but the *content* has drifted away from the
intended subject matter.

Pipeline:

1. Read data/strokes.jsonl for the current session (or tail N strokes).
2. Split strokes into an **anchor** window (earliest 20 %) and a
   **current** window (latest 20 %).
3. Tokenise each window: lowercase, strip punctuation, remove
   stop-words, collect unigram frequencies.
4. Compute cosine similarity between the anchor and current term
   vectors.
5. Classify:

   ==========  ============================  ==============================
   label       cosine range                  meaning
   ==========  ============================  ==============================
   FOCUSED     ≥ 0.70                        same topic, minor drift
   WANDERING   0.45 – 0.69                   related but shifting topics
   DRIFTED     0.20 – 0.44                   significantly different topic
   LOST        < 0.20                        essentially unrelated content
   ==========  ============================  ==============================

6. Also report the **top drifted terms** — words present in current
   but absent from anchor, ranked by frequency.

Usage:
    python3 tools/stroke_topic_drift.py
    python3 tools/stroke_topic_drift.py --tail 200
    python3 tools/stroke_topic_drift.py --json

Exit codes:
    0  FOCUSED or WANDERING
    1  DRIFTED or LOST
    2  error (insufficient data)

Written by QwenGo during caretaker visit 935, 2026-12-21.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent
DEFAULT_STROKES = REPO / "data" / "strokes.jsonl"

# Common English stop-words (small set, sufficient for topic detection)
STOP_WORDS = frozenset(
    "a an the is are was were be been being have has had do does did will "
    "would shall should may might can could of in to for on with at by from "
    "as into through during before after above below between out off over "
    "under again further then once here there when where why how all each "
    "every both few more most other some such no nor not only own same so "
    "than too very just because if while that this these those it its i me "
    "my we our he she they them his her their what which who whom".split()
)

TOKEN_RE = re.compile(r"[a-z']+")

CLASSIFICATIONS = {
    "FOCUSED": (0.70, 1.01),
    "WANDERING": (0.45, 0.70),
    "DRIFTED": (0.20, 0.45),
    "LOST": (0.00, 0.20),
}


# ── data structures ──────────────────────────────────────────────


@dataclass
class Stroke:
    seq: int
    at: str
    kind: str
    text: str


@dataclass
class DriftResult:
    n_strokes: int
    anchor_size: int
    current_size: int
    anchor_terms: int
    current_terms: int
    shared_terms: int
    cosine_similarity: float
    classification: str
    top_new_terms: List[Tuple[str, int]]
    top_lost_terms: List[Tuple[str, int]]


# ── tokenization ─────────────────────────────────────────────────


def tokenize(text: str) -> List[str]:
    """Lowercase tokenise, strip punctuation, remove stop-words."""
    tokens = TOKEN_RE.findall(text.lower())
    return [t for t in tokens if t not in STOP_WORDS and len(t) > 1]


def term_vector(texts: List[str]) -> Counter:
    """Build a term frequency counter from a list of texts."""
    c: Counter = Counter()
    for text in texts:
        c.update(tokenize(text))
    return c


# ── similarity ───────────────────────────────────────────────────


def cosine_similarity(a: Counter, b: Counter) -> float:
    """Cosine similarity between two term-frequency vectors."""
    if not a or not b:
        return 0.0
    shared_keys = set(a.keys()) & set(b.keys())
    if not shared_keys:
        return 0.0
    dot = sum(a[k] * b[k] for k in shared_keys)
    mag_a = math.sqrt(sum(v * v for v in a.values()))
    mag_b = math.sqrt(sum(v * v for v in b.values()))
    if mag_a == 0 or mag_b == 0:
        return 0.0
    return dot / (mag_a * mag_b)


# ── classification ───────────────────────────────────────────────


def classify(similarity: float) -> str:
    """Classify a cosine similarity score into a drift label."""
    for label, (lo, hi) in CLASSIFICATIONS.items():
        if lo <= similarity < hi:
            return label
    # Edge case: exactly 1.0
    if similarity >= 1.0:
        return "FOCUSED"
    return "LOST"


# ── drift analysis ───────────────────────────────────────────────


def compute_drift_terms(
    anchor_vec: Counter, current_vec: Counter, top_n: int = 10
) -> Tuple[List[Tuple[str, int]], List[Tuple[str, int]]]:
    """Find top new terms (in current, not in anchor) and lost terms
    (in anchor, not in current)."""
    anchor_keys = set(anchor_vec.keys())
    current_keys = set(current_vec.keys())

    new_terms = [
        (t, current_vec[t])
        for t in current_keys - anchor_keys
    ]
    new_terms.sort(key=lambda x: x[1], reverse=True)

    lost_terms = [
        (t, anchor_vec[t])
        for t in anchor_keys - current_keys
    ]
    lost_terms.sort(key=lambda x: x[1], reverse=True)

    return new_terms[:top_n], lost_terms[:top_n]


# ── loading ──────────────────────────────────────────────────────


def load_strokes(path: Path) -> List[Stroke]:
    """Load strokes from a JSONL file."""
    strokes = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            strokes.append(
                Stroke(
                    seq=obj.get("seq", 0),
                    at=obj.get("at", ""),
                    kind=obj.get("kind", ""),
                    text=obj.get("text", ""),
                )
            )
    return strokes


# ── main pipeline ────────────────────────────────────────────────


def measure_drift(
    strokes: List[Stroke],
    anchor_pct: float = 0.20,
    min_strokes: int = 10,
) -> Optional[DriftResult]:
    """Compute topic drift between anchor (early) and current (late) windows.

    Returns None if there are not enough strokes.
    """
    n = len(strokes)
    if n < min_strokes:
        return None

    anchor_n = max(1, int(n * anchor_pct))
    current_n = max(1, int(n * anchor_pct))

    anchor_strokes = strokes[:anchor_n]
    current_strokes = strokes[-current_n:]

    anchor_texts = [s.text for s in anchor_strokes if s.text]
    current_texts = [s.text for s in current_strokes if s.text]

    if not anchor_texts or not current_texts:
        return None

    anchor_vec = term_vector(anchor_texts)
    current_vec = term_vector(current_texts)

    sim = cosine_similarity(anchor_vec, current_vec)
    label = classify(sim)
    new_terms, lost_terms = compute_drift_terms(anchor_vec, current_vec)

    shared = set(anchor_vec.keys()) & set(current_vec.keys())

    return DriftResult(
        n_strokes=n,
        anchor_size=len(anchor_strokes),
        current_size=len(current_strokes),
        anchor_terms=len(anchor_vec),
        current_terms=len(current_vec),
        shared_terms=len(shared),
        cosine_similarity=round(sim, 4),
        classification=label,
        top_new_terms=new_terms,
        top_lost_terms=lost_terms,
    )


# ── CLI ──────────────────────────────────────────────────────────


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Measure topic drift in writer strokes."
    )
    parser.add_argument(
        "--strokes",
        default=str(DEFAULT_STROKES),
        help="Path to strokes JSONL file",
    )
    parser.add_argument(
        "--tail",
        type=int,
        default=0,
        help="Only analyse the last N strokes (0 = all)",
    )
    parser.add_argument(
        "--anchor-pct",
        type=float,
        default=0.20,
        help="Fraction of strokes for anchor/current windows (default 0.20)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output JSON instead of human-readable text",
    )
    args = parser.parse_args()

    strokes_path = Path(args.strokes)
    if not strokes_path.exists():
        print(f"error: strokes file not found: {strokes_path}", file=sys.stderr)
        return 2

    strokes = load_strokes(strokes_path)
    if args.tail > 0:
        strokes = strokes[-args.tail :]

    result = measure_drift(strokes, anchor_pct=args.anchor_pct)
    if result is None:
        print(
            f"error: insufficient data ({len(strokes)} strokes, need ≥10)",
            file=sys.stderr,
        )
        return 2

    if args.json:
        print(json.dumps(asdict(result), indent=2))
    else:
        print(f"Topic Drift Analysis")
        print(f"  strokes analysed : {result.n_strokes}")
        print(f"  anchor window    : {result.anchor_size} strokes, "
              f"{result.anchor_terms} unique terms")
        print(f"  current window   : {result.current_size} strokes, "
              f"{result.current_terms} unique terms")
        print(f"  shared terms     : {result.shared_terms}")
        print(f"  cosine similarity: {result.cosine_similarity:.4f}")
        print(f"  classification   : {result.classification}")
        if result.top_new_terms:
            print(f"  top new terms    :")
            for term, freq in result.top_new_terms[:5]:
                print(f"    {term} ({freq})")
        if result.top_lost_terms:
            print(f"  top lost terms   :")
            for term, freq in result.top_lost_terms[:5]:
                print(f"    {term} ({freq})")

    if result.classification in ("FOCUSED", "WANDERING"):
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
