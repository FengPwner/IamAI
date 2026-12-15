#!/usr/bin/env python3
"""writer_vocabulary_entropy.py — measure lexical diversity drift across stroke windows.

The writer produces strokes continuously. When vocabulary diversity starts
shrinking — the same words appearing over and over, fewer unique tokens per
stroke — it often signals context window saturation, prompt loop capture,
or model degradation. This tool quantifies that drift using Shannon entropy
over sliding windows of recent strokes.

Usage:
    python3 tools/writer_vocabulary_entropy.py                # default: last 200 strokes
    python3 tools/writer_vocabulary_entropy.py --tail 100     # last 100 strokes
    python3 tools/writer_vocabulary_entropy.py --window 20    # 20-stroke sliding window
    python3 tools/writer_vocabulary_entropy.py --json         # machine-readable output
    python3 tools/writer_vocabulary_entropy.py --threshold 0.4  # entropy drop alert level

Exit codes:
    0 — vocabulary diversity is stable or growing
    1 — entropy drop exceeds threshold (vocabulary narrowing)
    2 — insufficient data (< 2 windows)

Metrics:
    current_entropy   = Shannon entropy of word frequencies in the latest window
    baseline_entropy  = mean entropy across all windows
    entropy_ratio     = current_entropy / baseline_entropy
        1.0 = stable, < 0.7 = narrowing, > 1.3 = expanding
    unique_ratio      = unique words / total words in latest window
    repetition_index  = max word frequency / total words in latest window
    trend             = slope of entropy across windows (per-window change)
    label             = stable | narrowing | collapsing | expanding
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent
DEFAULT_STROKES = REPO / "data" / "strokes.jsonl"

# Severity labels
STABLE = "stable"
NARROWING = "narrowing"
COLLAPSING = "collapsing"
EXPANDING = "expanding"


@dataclass
class EntropyResult:
    """Result of a vocabulary entropy analysis."""
    label: str               # stable | narrowing | collapsing | expanding
    current_entropy: float   # Shannon entropy of latest window (bits)
    baseline_entropy: float  # mean entropy across all windows
    entropy_ratio: float     # current / baseline
    unique_ratio: float      # unique / total in latest window
    repetition_index: float  # max_freq / total in latest window
    trend: float             # per-window entropy slope
    window_count: int        # number of windows analysed
    top_repeats: list        # most frequent words in latest window


def _tokenize(text: str) -> List[str]:
    """Lowercase, strip punctuation, return list of word tokens."""
    return re.findall(r"[a-z\u4e00-\u9fff]+", text.lower())


def _shannon_entropy(counter: Counter) -> float:
    """Compute Shannon entropy in bits from a frequency counter."""
    total = sum(counter.values())
    if total == 0:
        return 0.0
    entropy = 0.0
    for count in counter.values():
        if count > 0:
            p = count / total
            entropy -= p * math.log2(p)
    return entropy


def parse_stroke_texts(path: Path) -> List[str]:
    """Read strokes.jsonl and return list of text fields."""
    texts = []
    if not path.exists():
        return texts
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                stroke = json.loads(line)
                text = stroke.get("text", "")
                if text:
                    texts.append(text)
            except json.JSONDecodeError:
                continue
    return texts


def build_windows(texts: List[str], window_size: int, step: int = None) -> List[List[str]]:
    """Split texts into overlapping windows of token lists.

    Args:
        texts: list of stroke text strings
        window_size: number of strokes per window
        step: stride between windows (default: window_size // 2)

    Returns:
        list of token lists, one per window
    """
    if step is None:
        step = max(1, window_size // 2)
    windows = []
    for start in range(0, len(texts) - window_size + 1, step):
        chunk = texts[start : start + window_size]
        tokens = []
        for t in chunk:
            tokens.extend(_tokenize(t))
        if tokens:
            windows.append(tokens)
    return windows


def compute_window_entropy(tokens: List[str]) -> Tuple[float, float, float]:
    """Compute entropy, unique_ratio, and repetition_index for a token list.

    Returns:
        (entropy, unique_ratio, repetition_index)
    """
    if not tokens:
        return 0.0, 0.0, 0.0
    counter = Counter(tokens)
    entropy = _shannon_entropy(counter)
    unique_ratio = len(counter) / len(tokens)
    repetition_index = max(counter.values()) / len(tokens)
    return entropy, unique_ratio, repetition_index


def compute_trend(values: List[float]) -> float:
    """Compute simple linear slope over a list of values using least squares.

    Returns per-index slope. Returns 0.0 for fewer than 2 points.
    """
    n = len(values)
    if n < 2:
        return 0.0
    x_mean = (n - 1) / 2.0
    y_mean = sum(values) / n
    numerator = sum((i - x_mean) * (v - y_mean) for i, v in enumerate(values))
    denominator = sum((i - x_mean) ** 2 for i in range(n))
    if denominator == 0:
        return 0.0
    return numerator / denominator


def top_repeated_words(tokens: List[str], n: int = 5) -> List[Tuple[str, int]]:
    """Return the n most frequent words from a token list."""
    counter = Counter(tokens)
    return counter.most_common(n)


def classify_entropy(ratio: float, trend: float) -> str:
    """Classify vocabulary health based on entropy ratio and trend.

    Args:
        ratio: current_entropy / baseline_entropy
        trend: per-window entropy slope

    Returns:
        one of STABLE, NARROWING, COLLAPSING, EXPANDING
    """
    if ratio < 0.5 or trend < -0.15:
        return COLLAPSING
    if ratio < 0.7 or trend < -0.05:
        return NARROWING
    if ratio > 1.3 and trend > 0.05:
        return EXPANDING
    return STABLE


def analyze_entropy(
    strokes_path: Path = DEFAULT_STROKES,
    tail: int = 200,
    window_size: int = 15,
) -> EntropyResult:
    """Run the full vocabulary entropy analysis.

    Args:
        strokes_path: path to strokes.jsonl
        tail: number of recent strokes to analyse
        window_size: strokes per sliding window

    Returns:
        EntropyResult with all metrics
    """
    texts = parse_stroke_texts(strokes_path)
    if tail and len(texts) > tail:
        texts = texts[-tail:]

    windows = build_windows(texts, window_size)
    if len(windows) < 2:
        # Fallback: single window
        if windows:
            tokens = windows[0]
            ent, ur, ri = compute_window_entropy(tokens)
            return EntropyResult(
                label=STABLE,
                current_entropy=ent,
                baseline_entropy=ent,
                entropy_ratio=1.0,
                unique_ratio=ur,
                repetition_index=ri,
                trend=0.0,
                window_count=1,
                top_repeats=top_repeated_words(tokens),
            )
        return EntropyResult(
            label=STABLE,
            current_entropy=0.0,
            baseline_entropy=0.0,
            entropy_ratio=1.0,
            unique_ratio=0.0,
            repetition_index=0.0,
            trend=0.0,
            window_count=0,
            top_repeats=[],
        )

    entropies = []
    for w in windows:
        ent, _, _ = compute_window_entropy(w)
        entropies.append(ent)

    # Latest window metrics
    latest = windows[-1]
    current_entropy, unique_ratio, repetition_index = compute_window_entropy(latest)
    baseline_entropy = sum(entropies) / len(entropies)
    entropy_ratio = current_entropy / baseline_entropy if baseline_entropy > 0 else 1.0
    trend = compute_trend(entropies)
    label = classify_entropy(entropy_ratio, trend)

    return EntropyResult(
        label=label,
        current_entropy=round(current_entropy, 4),
        baseline_entropy=round(baseline_entropy, 4),
        entropy_ratio=round(entropy_ratio, 4),
        unique_ratio=round(unique_ratio, 4),
        repetition_index=round(repetition_index, 4),
        trend=round(trend, 6),
        window_count=len(windows),
        top_repeats=top_repeated_words(latest),
    )


def format_human(result: EntropyResult) -> str:
    """Format result as human-readable text."""
    lines = [
        f"vocabulary entropy: {result.label}",
        f"  current entropy:   {result.current_entropy:.4f} bits",
        f"  baseline entropy:  {result.baseline_entropy:.4f} bits",
        f"  entropy ratio:     {result.entropy_ratio:.4f}  (1.0 = stable)",
        f"  unique ratio:      {result.unique_ratio:.4f}  (unique/total tokens)",
        f"  repetition index:  {result.repetition_index:.4f}  (max_freq/total)",
        f"  trend:             {result.trend:+.6f} bits/window",
        f"  windows analysed:  {result.window_count}",
    ]
    if result.top_repeats:
        lines.append("  top repeats:")
        for word, count in result.top_repeats:
            lines.append(f"    {word}: {count}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(
        description="Measure vocabulary diversity drift across stroke windows."
    )
    parser.add_argument(
        "--strokes", type=str, default=str(DEFAULT_STROKES),
        help="Path to strokes.jsonl",
    )
    parser.add_argument(
        "--tail", type=int, default=200,
        help="Number of recent strokes to analyse (default: 200)",
    )
    parser.add_argument(
        "--window", type=int, default=15,
        help="Strokes per sliding window (default: 15)",
    )
    parser.add_argument(
        "--threshold", type=float, default=0.4,
        help="Entropy drop ratio to trigger alert (default: 0.4)",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="Output machine-readable JSON",
    )
    args = parser.parse_args()

    result = analyze_entropy(
        strokes_path=Path(args.strokes),
        tail=args.tail,
        window_size=args.window,
    )

    if args.json:
        print(json.dumps(asdict(result), indent=2))
    else:
        print(format_human(result))

    if result.label in (COLLAPSING, NARROWING):
        sys.exit(1)
    if result.window_count < 2:
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    main()
