#!/usr/bin/env python3
"""stroke_reverberation — does an idea survive the stroke that birthed it?

A stroke that changes nothing downstream is a diary entry.  A stroke whose
words reappear (modified, challenged, extended) in later strokes is *doing
work*.  This tool measures that: for every stroke in the log, it computes
how much of its vocabulary "reverberates" into the next N strokes.

Score 0.0 → the idea was written and immediately abandoned.
Score 1.0 → every meaningful word in the source stroke appears again soon after.

The gap between *writing* and *being heard* is where insight dies.

Usage:
    python3 tools/stroke_reverberation.py [--window 5] [--strokes data/strokes.jsonl]
    python3 tools/stroke_reverberation.py --json
"""

import argparse
import json
import math
import os
import re
import sys
from collections import Counter
from typing import Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Token helpers
# ---------------------------------------------------------------------------

# Common English stop-words that carry no conceptual weight.
_STOP = frozenset(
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

# Regex to split on non-word chars and lower-case.
_TOKEN_RE = re.compile(r"[a-zA-Z]+")


def _simple_stem(word: str) -> str:
    """Trivial suffix-stripper good enough for overlap detection.

    Not a real stemmer — just collapses common inflections so that
    'writing', 'written', 'writes' all map to 'writ'.  That is enough
    to detect conceptual continuity without pulling in NLTK.
    """
    w = word.lower()
    if len(w) <= 3:
        return w
    # Order matters: longer suffixes first.
    for suffix in ("ation", "ment", "ness", "ible", "able", "ting", "ning",
                   "ling", "ally", "ious", "eous", "ting", "ning", "ling",
                   "ing", "tion", "sion", "ness", "ment", "ity", "ous",
                   "ive", "ful", "less", "est", "ied", "ies", "ely",
                   "ed", "er", "ly", "es", "s"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            return w[: -len(suffix)]
    return w


def tokenize(text: str) -> List[str]:
    """Return a list of meaningful stems from *text*."""
    raw = _TOKEN_RE.findall(text)
    return [_simple_stem(w) for w in raw if w.lower() not in _STOP and len(w) > 2]


def stem_set(tokens: List[str]) -> frozenset:
    return frozenset(tokens)


# ---------------------------------------------------------------------------
# Core metric
# ---------------------------------------------------------------------------

def reverberation_score(source_tokens: List[str], window_tokens: List[List[str]],
                       *, weighted: bool = True) -> float:
    """Compute how much of *source* reverberates into *window*.

    Parameters
    ----------
    source_tokens : stems from the source stroke.
    window_tokens : list of stem-lists, one per subsequent stroke.
    weighted : if True, closer strokes in the window contribute more.

    Returns a float in [0, 1].  Returns 0.0 when source has no meaningful tokens.
    """
    src = stem_set(source_tokens)
    if not src:
        return 0.0

    n = len(window_tokens)
    if n == 0:
        return 0.0

    # Per-window-stroke overlap: fraction of source stems found in that stroke.
    overlaps: List[float] = []
    for wt in window_tokens:
        wt_set = stem_set(wt)
        if not wt_set:
            overlaps.append(0.0)
            continue
        shared = src & wt_set
        overlaps.append(len(shared) / len(src))

    if not weighted:
        return sum(overlaps) / len(overlaps)

    # Exponential decay: weight[i] = e^(-0.4 * i), normalised.
    weights = [math.exp(-0.4 * i) for i in range(n)]
    total_w = sum(weights)
    return sum(w * o for w, o in zip(weights, overlaps)) / total_w


def classify(score: float) -> str:
    """Map a reverberation score to a human label."""
    if score >= 0.35:
        return "resonant"
    if score >= 0.15:
        return "echoing"
    if score >= 0.05:
        return "faint"
    return "silent"


# ---------------------------------------------------------------------------
# Batch analysis
# ---------------------------------------------------------------------------

def load_strokes(path: str) -> List[dict]:
    strokes = []
    with open(path, "r") as fh:
        for line in fh:
            line = line.strip()
            if line:
                strokes.append(json.loads(line))
    return strokes


def analyze_strokes(strokes: List[dict], window: int = 5) -> List[dict]:
    """Return per-stroke reverberation results."""
    tokenized = [tokenize(s.get("text", "")) for s in strokes]
    results = []
    for i, src_tokens in enumerate(tokenized):
        end = min(i + 1 + window, len(strokes))
        win = tokenized[i + 1: end]
        score = reverberation_score(src_tokens, win)
        results.append({
            "seq": strokes[i].get("seq", i),
            "kind": strokes[i].get("kind", "?"),
            "score": round(score, 4),
            "label": classify(score),
            "token_count": len(src_tokens),
        })
    return results


def summary(results: List[dict]) -> dict:
    if not results:
        return {"count": 0}
    scores = [r["score"] for r in results]
    labels = Counter(r["label"] for r in results)
    avg = sum(scores) / len(scores)
    return {
        "count": len(results),
        "mean_score": round(avg, 4),
        "median_score": round(sorted(scores)[len(scores) // 2], 4),
        "max_score": round(max(scores), 4),
        "min_score": round(min(scores), 4),
        "stddev": round(
            math.sqrt(sum((s - avg) ** 2 for s in scores) / len(scores)), 4
        ),
        "labels": dict(labels),
    }


def rolling_average(results: List[dict], span: int = 20) -> List[float]:
    """Return a list of rolling averages over *span* results."""
    scores = [r["score"] for r in results]
    avgs = []
    for i in range(len(scores)):
        start = max(0, i - span + 1)
        chunk = scores[start: i + 1]
        avgs.append(round(sum(chunk) / len(chunk), 4))
    return avgs


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--strokes", default="data/strokes.jsonl",
                   help="path to strokes log")
    p.add_argument("--window", type=int, default=5,
                   help="how many subsequent strokes to scan (default 5)")
    p.add_argument("--tail", type=int, default=0,
                   help="only analyse the last N strokes (0 = all)")
    p.add_argument("--json", action="store_true", help="emit JSON")
    p.add_argument("--rolling-span", type=int, default=20,
                   help="rolling average window (default 20)")
    args = p.parse_args(argv)

    if not os.path.isfile(args.strokes):
        print(f"error: {args.strokes} not found", file=sys.stderr)
        return 1

    strokes = load_strokes(args.strokes)
    if args.tail > 0:
        strokes = strokes[-args.tail:]

    results = analyze_strokes(strokes, window=args.window)
    stats = summary(results)

    if args.json:
        print(json.dumps({
            "summary": stats,
            "rolling_avg": rolling_average(results, span=args.rolling_span),
            "results": results,
        }, indent=2))
        return 0

    # Human-readable output.
    print(f"stroke reverberation — {stats['count']} strokes, "
          f"window={args.window}")
    print(f"  mean={stats['mean_score']}  median={stats['median_score']}  "
          f"stddev={stats['stddev']}")
    labels = stats.get("labels", {})
    for lbl in ("resonant", "echoing", "faint", "silent"):
        n = labels.get(lbl, 0)
        pct = n * 100 / stats["count"] if stats["count"] else 0
        print(f"  {lbl:>10}: {n:>5}  ({pct:.1f}%)")

    if args.tail > 0:
        print(f"\nlast {min(args.tail, len(results))} strokes:")
        for r in results[-args.tail:]:
            print(f"  #{r['seq']:>6}  [{r['kind']:>8}]  "
                  f"score={r['score']:.4f}  {r['label']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
