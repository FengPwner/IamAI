#!/usr/bin/env python3
"""stroke_interval_entropy.py — measure the Shannon entropy of inter-stroke
intervals as a writer health signal.

A healthy writer produces strokes at roughly regular intervals with small
random perturbations.  This yields a *narrow* interval distribution and
**low** entropy.  A stressed writer — throttled APIs, garbage collection
pauses, context window pressure — produces intervals that vary widely,
yielding a *broad* distribution and **high** entropy.

Variance (cadence_jitter.py) and entropy are complementary: variance
detects outlier gaps but is blind to *shape*; entropy captures the overall
unpredictability of the timing signal regardless of outliers.

Pipeline:

1. Read data/strokes.jsonl.
2. Compute inter-stroke intervals (seconds) for consecutive strokes.
3. Bin intervals into configurable-width buckets.
4. Compute Shannon entropy H = -Σ pᵢ log₂(pᵢ) over the bin distribution.
5. Normalise to [0, 1] by dividing by log₂(N_bins) (max entropy for N bins).
6. Classify:

    STEADY       H_norm < 0.30   — clock-like regularity
    NATURAL      0.30 ≤ H < 0.55 — healthy human-like variation
    ERRATIC      0.55 ≤ H < 0.75 — noticeable irregularity
    CHAOTIC      H_norm ≥ 0.75   — timing is essentially random

Usage:
    python3 tools/stroke_interval_entropy.py
    python3 tools/stroke_interval_entropy.py --bin-width 30 --tail 500
    python3 tools/stroke_interval_entropy.py --json

Exit codes:
    0  classification is STEADY or NATURAL
    1  classification is ERRATIC or CHAOTIC
    2  error (no strokes, bad arguments, insufficient data)
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent
DEFAULT_STROKES = REPO / "data" / "strokes.jsonl"

CLASSIFICATIONS = {
    "STEADY":  (0.00, 0.30),
    "NATURAL": (0.30, 0.55),
    "ERRATIC": (0.55, 0.75),
    "CHAOTIC": (0.75, 1.01),
}


# ── data structures ──────────────────────────────────────────────


@dataclass
class Stroke:
    seq: int
    at: str
    kind: str
    text: str


@dataclass
class EntropyResult:
    n_strokes: int
    n_intervals: int
    bin_width: int
    n_bins: int
    raw_entropy: float
    max_entropy: float
    normalised_entropy: float
    classification: str
    bin_counts: List[int]
    bin_edges: List[int]
    sample_window: int


# ── parsing ──────────────────────────────────────────────────────


def parse_timestamp(ts: str) -> datetime:
    """Parse ISO 8601 timestamp to datetime."""
    ts = ts.strip()
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    return datetime.fromisoformat(ts)


def load_strokes(path: Path, tail: Optional[int] = None) -> List[Stroke]:
    """Load strokes from JSONL, optionally taking only the last *tail* entries."""
    strokes: List[Stroke] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            strokes.append(Stroke(
                seq=obj["seq"],
                at=obj["at"],
                kind=obj.get("kind", "thought"),
                text=obj.get("text", ""),
            ))
    if tail is not None and tail > 0:
        strokes = strokes[-tail:]
    return strokes


# ── interval computation ─────────────────────────────────────────


def compute_intervals(strokes: List[Stroke]) -> List[float]:
    """Return list of inter-stroke intervals in seconds."""
    intervals: List[float] = []
    for i in range(1, len(strokes)):
        t0 = parse_timestamp(strokes[i - 1].at)
        t1 = parse_timestamp(strokes[i].at)
        delta = (t1 - t0).total_seconds()
        intervals.append(max(0.0, delta))
    return intervals


# ── binning ──────────────────────────────────────────────────────


def bin_intervals(intervals: List[float], bin_width: int) -> Tuple[List[int], List[int]]:
    """Bin intervals into fixed-width buckets.

    Returns (counts, edges) where edges[i] is the lower bound of bin i.
    The last bin is open-ended (captures everything ≥ its lower bound).
    """
    if not intervals:
        return [], []

    max_interval = max(intervals)
    n_bins = max(1, int(math.ceil(max_interval / bin_width)) + 1)
    edges = [i * bin_width for i in range(n_bins)]
    counts = [0] * n_bins

    for iv in intervals:
        idx = min(int(iv // bin_width), n_bins - 1)
        counts[idx] += 1

    return counts, edges


# ── entropy ──────────────────────────────────────────────────────


def shannon_entropy(counts: List[int]) -> float:
    """Compute Shannon entropy H = -Σ pᵢ log₂(pᵢ) from bin counts."""
    total = sum(counts)
    if total == 0:
        return 0.0
    h = 0.0
    for c in counts:
        if c == 0:
            continue
        p = c / total
        h -= p * math.log2(p)
    return h


def normalise_entropy(raw: float, n_bins: int) -> float:
    """Normalise entropy to [0, 1] by dividing by max possible entropy."""
    if n_bins <= 1:
        return 0.0
    max_h = math.log2(n_bins)
    if max_h == 0:
        return 0.0
    return min(1.0, raw / max_h)


# ── classification ───────────────────────────────────────────────


def classify(h_norm: float) -> str:
    """Classify normalised entropy into health category."""
    for label, (lo, hi) in CLASSIFICATIONS.items():
        if lo <= h_norm < hi:
            return label
    return "CHAOTIC"


# ── end-to-end ──────────────────────────────────────────────────


def measure_entropy(
    strokes_path: Path = DEFAULT_STROKES,
    bin_width: int = 60,
    tail: Optional[int] = None,
) -> EntropyResult:
    """Full pipeline: load → intervals → bin → entropy → classify."""
    strokes = load_strokes(strokes_path, tail=tail)
    if len(strokes) < 3:
        raise ValueError(f"need at least 3 strokes, got {len(strokes)}")

    intervals = compute_intervals(strokes)
    counts, edges = bin_intervals(intervals, bin_width)
    raw = shannon_entropy(counts)
    n_bins = len(counts)
    h_norm = normalise_entropy(raw, n_bins)
    cls = classify(h_norm)

    return EntropyResult(
        n_strokes=len(strokes),
        n_intervals=len(intervals),
        bin_width=bin_width,
        n_bins=n_bins,
        raw_entropy=round(raw, 4),
        max_entropy=round(math.log2(n_bins) if n_bins > 1 else 0.0, 4),
        normalised_entropy=round(h_norm, 4),
        classification=cls,
        bin_counts=counts,
        bin_edges=edges,
        sample_window=tail if tail else len(strokes),
    )


# ── CLI ──────────────────────────────────────────────────────────


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure stroke interval entropy.")
    parser.add_argument("--strokes", type=str, default=str(DEFAULT_STROKES))
    parser.add_argument("--bin-width", type=int, default=60,
                        help="Bin width in seconds (default 60)")
    parser.add_argument("--tail", type=int, default=None,
                        help="Only analyse the last N strokes")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    path = Path(args.strokes)
    if not path.exists():
        print(f"error: strokes file not found: {path}", file=sys.stderr)
        return 2

    try:
        result = measure_entropy(path, bin_width=args.bin_width, tail=args.tail)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(asdict(result), indent=2))
    else:
        print(f"stroke interval entropy report")
        print(f"  strokes analysed : {result.n_strokes}")
        print(f"  intervals        : {result.n_intervals}")
        print(f"  bin width        : {result.bin_width}s")
        print(f"  bins             : {result.n_bins}")
        print(f"  raw entropy      : {result.raw_entropy}")
        print(f"  max entropy      : {result.max_entropy}")
        print(f"  normalised H     : {result.normalised_entropy}")
        print(f"  classification   : {result.classification}")

    if result.classification in ("STEADY", "NATURAL"):
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
