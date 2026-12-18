#!/usr/bin/env python3
"""stroke_topic_entropy.py — measure conceptual richness of the writing stream.

problem:
  a writing system can produce many strokes without actually exploring
  diverse ideas. stroke_diversity counts kind distribution; stroke_coherence
  measures consecutive similarity. but neither answers the deeper question:

    "how wide is the conceptual landscape the writer is exploring?"

  a writer stuck in a loop about process monitoring and restart detection
  may have perfect coherence and balanced kinds — yet be conceptually
  depleted. topic entropy captures this.

what this tool measures:
  the writing stream is divided into windows. each window is reduced to
  a set of meaningful content words (stopword-filtered, min 4 chars).
  all windows' word sets are pooled, and the frequency distribution of
  each word across windows is used to compute Shannon entropy.

  high entropy  → words are spread evenly across windows → rich exploration
  low entropy   → a few words dominate all windows → narrow focus / loop

formula:
  for each word w, compute p(w) = count(w) / total_words_across_windows.
  H = -sum(p(w) * log2(p(w)))  for all w where p(w) > 0.

  the raw entropy is then normalised against the maximum possible entropy
  for the observed vocabulary size: H_norm = H / log2(V) where V = unique
  word count. this gives a 0-1 score independent of vocabulary size.

classifications:
  RICH        >= 0.80    wide conceptual spread
  VARIED      >= 0.65    healthy diversity
  FOCUSED     >= 0.50    narrow but intentional
  NARROW      >= 0.35    limited exploration
  DEPLETED    <  0.35    conceptually stuck

input:
  data/strokes.jsonl

usage:
  python3 tools/stroke_topic_entropy.py
  python3 tools/stroke_topic_entropy.py --windows 10 --last 500
  python3 tools/stroke_topic_entropy.py --json
  python3 tools/stroke_topic_entropy.py --remedy

exit codes:
  0 — rich or varied (>= 0.65)
  1 — focused or narrow (>= 0.35 and < 0.65)
  2 — depleted (< 0.35)
  3 — error
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
STROKES_PATH = REPO / "data" / "strokes.jsonl"

# common English stopwords to filter out before computing entropy
STOPWORDS = frozenset({
    "the", "a", "an", "and", "or", "but", "not", "is", "are", "was", "were",
    "be", "been", "being", "have", "has", "had", "do", "does", "did", "will",
    "would", "could", "should", "may", "might", "shall", "can", "need",
    "dare", "ought", "used", "to", "of", "in", "for", "on", "with", "at",
    "by", "from", "as", "into", "through", "during", "before", "after",
    "above", "below", "between", "out", "off", "over", "under", "again",
    "further", "then", "once", "here", "there", "when", "where", "why",
    "how", "all", "each", "every", "both", "few", "more", "most", "other",
    "some", "such", "no", "nor", "too", "very", "just", "because", "this",
    "that", "these", "those", "it", "its", "they", "them", "their", "what",
    "which", "who", "whom", "if", "while", "about", "up", "now", "also",
    "than", "any", "own", "same", "so", "only", "me", "my", "we", "our",
    "you", "your", "he", "him", "his", "she", "her", "i",
    "that", "this", "what", "which", "been", "have", "from", "with",
    "into", "over", "such", "take", "than", "them", "then", "there",
    "these", "they", "were", "will", "would", "could", "should",
})


# ---------------------------------------------------------------------------
# Timestamp parsing
# ---------------------------------------------------------------------------

def parse_iso(s: str) -> datetime | None:
    """Parse an ISO-8601 timestamp string into a timezone-aware datetime."""
    if not s:
        return None
    s = s.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    for fmt in (
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M:%S.%f",
    ):
        try:
            dt = datetime.strptime(s, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# Word extraction
# ---------------------------------------------------------------------------

def extract_words(text: str) -> set[str]:
    """Extract meaningful words from text.

    Rules:
      - lowercase everything
      - keep only alphabetic tokens >= 4 characters
      - drop stopwords
    """
    if not text:
        return set()
    raw = re.findall(r"[a-z]{4,}", text.lower())
    return {w for w in raw if w not in STOPWORDS}


# ---------------------------------------------------------------------------
# Stroke loading
# ---------------------------------------------------------------------------

def load_strokes(
    hours: float | None = None,
    last_n: int | None = None,
) -> list[dict]:
    """Load strokes from the JSONL file.

    If hours is given, filter to strokes within that window.
    If last_n is given, take only the last N strokes.
    If both are given, hours is applied first, then last_n.
    """
    if not STROKES_PATH.exists():
        return []

    cutoff = None
    if hours is not None:
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

    strokes = []
    with open(STROKES_PATH, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
                at = entry.get("at", "")
                dt = parse_iso(at)
                text = entry.get("text", "")
                kind = entry.get("kind", "unknown")
                seq = entry.get("seq", 0)
                if cutoff and dt and dt < cutoff:
                    continue
                strokes.append({
                    "seq": seq,
                    "at": at,
                    "dt": dt,
                    "kind": kind,
                    "text": text,
                })
            except (json.JSONDecodeError, KeyError):
                continue

    strokes.sort(key=lambda s: s["seq"])

    if last_n is not None and last_n > 0:
        strokes = strokes[-last_n:]

    return strokes


# ---------------------------------------------------------------------------
# Windowing
# ---------------------------------------------------------------------------

def window_strokes(strokes: list[dict], n_windows: int) -> list[list[dict]]:
    """Divide strokes into n_windows roughly equal chunks."""
    if not strokes or n_windows < 1:
        return []
    n = len(strokes)
    if n_windows > n:
        n_windows = n
    base = n // n_windows
    remainder = n % n_windows
    windows = []
    start = 0
    for i in range(n_windows):
        size = base + (1 if i < remainder else 0)
        windows.append(strokes[start:start + size])
        start += size
    return windows


# ---------------------------------------------------------------------------
# Entropy computation
# ---------------------------------------------------------------------------

def compute_window_word_counts(windows: list[list[dict]]) -> Counter:
    """Count how many windows each word appears in.

    Each word is counted once per window it appears in (not by frequency
    within the window). This gives a "breadth" measure: words that appear
    in many windows are pervasive; words in few windows are localised.
    """
    word_window_count: Counter = Counter()
    for window in windows:
        window_words: set[str] = set()
        for stroke in window:
            window_words |= extract_words(stroke["text"])
        for word in window_words:
            word_window_count[word] += 1
    return word_window_count


def compute_entropy(word_window_counts: Counter, n_windows: int) -> float:
    """Compute Shannon entropy of word distribution across windows.

    Each word's probability is its window count / total window appearances.
    H = -sum(p * log2(p)) for p > 0.
    """
    total = sum(word_window_counts.values())
    if total == 0:
        return 0.0
    entropy = 0.0
    for count in word_window_counts.values():
        p = count / total
        if p > 0:
            entropy -= p * math.log2(p)
    return entropy


def compute_max_entropy(vocab_size: int) -> float:
    """Maximum possible entropy for a vocabulary of given size."""
    if vocab_size <= 1:
        return 0.0
    return math.log2(vocab_size)


def compute_topic_entropy(
    strokes: list[dict],
    n_windows: int = 8,
) -> dict[str, Any]:
    """Compute the topic entropy metric from a list of strokes.

    Returns a dict with raw entropy, normalised entropy, classification,
    and supporting statistics.
    """
    n_strokes = len(strokes)
    if n_strokes < 2:
        return {
            "topic_entropy": 0.0,
            "normalised_entropy": 0.0,
            "classification": "DEPLETED",
            "total_strokes": n_strokes,
            "total_windows": 0,
            "vocabulary_size": 0,
            "raw_entropy": 0.0,
            "max_entropy": 0.0,
            "top_words": [],
            "per_window_richness": [],
        }

    actual_windows = min(n_windows, n_strokes)
    windows = window_strokes(strokes, actual_windows)
    word_counts = compute_window_word_counts(windows)
    vocab_size = len(word_counts)

    if vocab_size == 0:
        return {
            "topic_entropy": 0.0,
            "normalised_entropy": 0.0,
            "classification": "DEPLETED",
            "total_strokes": n_strokes,
            "total_windows": actual_windows,
            "vocabulary_size": 0,
            "raw_entropy": 0.0,
            "max_entropy": 0.0,
            "top_words": [],
            "per_window_richness": [],
        }

    raw_h = compute_entropy(word_counts, actual_windows)
    max_h = compute_max_entropy(vocab_size)
    norm_h = raw_h / max_h if max_h > 0 else 0.0

    # classification
    if norm_h >= 0.80:
        classification = "RICH"
    elif norm_h >= 0.65:
        classification = "VARIED"
    elif norm_h >= 0.50:
        classification = "FOCUSED"
    elif norm_h >= 0.35:
        classification = "NARROW"
    else:
        classification = "DEPLETED"

    # top pervasive words (sorted by window count descending)
    top_words = [
        {"word": w, "window_count": c, "spread": c / actual_windows}
        for w, c in word_counts.most_common(20)
    ]

    # per-window richness (unique words per window)
    per_window_richness = []
    for i, window in enumerate(windows):
        window_words: set[str] = set()
        for stroke in window:
            window_words |= extract_words(stroke["text"])
        per_window_richness.append({
            "window": i,
            "unique_words": len(window_words),
            "strokes": len(window),
        })

    return {
        "topic_entropy": round(norm_h, 4),
        "normalised_entropy": round(norm_h, 4),
        "classification": classification,
        "total_strokes": n_strokes,
        "total_windows": actual_windows,
        "vocabulary_size": vocab_size,
        "raw_entropy": round(raw_h, 4),
        "max_entropy": round(max_h, 4),
        "top_words": top_words,
        "per_window_richness": per_window_richness,
    }


# ---------------------------------------------------------------------------
# Output formatting
# ---------------------------------------------------------------------------

def format_human(data: dict[str, Any]) -> str:
    """Format the entropy report as human-readable text."""
    lines = [
        "",
        "Stroke Topic Entropy",
        "─" * 45,
        f"Total strokes:           {data['total_strokes']}",
        f"Total windows:           {data['total_windows']}",
        f"Vocabulary size:         {data['vocabulary_size']}",
        f"",
        f"Raw entropy:             {data['raw_entropy']:.4f}",
        f"Max entropy:             {data['max_entropy']:.4f}",
        f"Normalised entropy:      {data['normalised_entropy']:.4f}",
        f"Classification:          {data['classification']}",
        "",
    ]

    # top words
    if data.get("top_words"):
        lines.append("Top pervasive words (by window spread):")
        for entry in data["top_words"][:10]:
            lines.append(
                f"  {entry['word']:20s}  in {entry['window_count']} windows"
                f"  (spread: {entry['spread']:.2f})"
            )
        lines.append("")

    # per-window richness
    if data.get("per_window_richness"):
        lines.append("Per-window richness:")
        for entry in data["per_window_richness"]:
            lines.append(
                f"  window {entry['window']:2d}: "
                f"{entry['unique_words']:4d} unique words "
                f"({entry['strokes']} strokes)"
            )
        lines.append("")

    return "\n".join(lines)


def get_remedy(data: dict[str, Any]) -> str:
    """Generate recommendations based on classification."""
    norm = data["normalised_entropy"]
    lines = ["Remediation:"]

    if norm < 0.35:
        lines.append("  - DEPLETED: the writer is exploring a very narrow concept space")
        lines.append("  - the same words recur across every window with little variation")
        lines.append("  - cross-reference with content_loop_detector and stroke_novelty")
        lines.append("  - consider injecting new topic seeds or reviewing the writer prompt")
    elif norm < 0.50:
        lines.append("  - NARROW: limited conceptual range across the stream")
        lines.append("  - the writer may be circling a small set of themes")
        lines.append("  - check if stroke_kind_scheduler is forcing too narrow a distribution")
    elif norm < 0.65:
        lines.append("  - FOCUSED: intentional narrowness or natural thematic concentration")
        lines.append("  - acceptable if the system is deliberately exploring one topic")
        lines.append("  - monitor trend: sustained focus is fine, declining entropy is not")
    elif norm < 0.80:
        lines.append("  - VARIED: healthy conceptual diversity across windows")
        lines.append("  - the writer is exploring a broad range of ideas")
    else:
        lines.append("  - RICH: excellent conceptual spread")
        lines.append("  - check that breadth isn't coming at the cost of depth")
        lines.append("  - cross-reference stroke_coherence_index for thematic continuity")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Measure topic entropy of the writing stream."
    )
    parser.add_argument(
        "--windows", type=int, default=8,
        help="number of windows to divide the stream into (default: 8)"
    )
    parser.add_argument(
        "--hours", type=float, default=None,
        help="time window in hours (default: all strokes)"
    )
    parser.add_argument(
        "--last", type=int, default=500,
        help="number of recent strokes to analyze (default: 500)"
    )
    parser.add_argument(
        "--json", action="store_true",
        help="output as JSON"
    )
    parser.add_argument(
        "--remedy", action="store_true",
        help="include remediation advice"
    )
    args = parser.parse_args()

    try:
        strokes = load_strokes(hours=args.hours, last_n=args.last)
        data = compute_topic_entropy(strokes, n_windows=args.windows)
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(3)

    if args.json:
        print(json.dumps(data, indent=2, default=str))
    else:
        print(format_human(data))
        if args.remedy:
            print(get_remedy(data))

    # exit code based on classification
    norm = data["normalised_entropy"]
    if norm >= 0.65:
        sys.exit(0)
    elif norm >= 0.35:
        sys.exit(1)
    else:
        sys.exit(2)


if __name__ == "__main__":
    main()
