#!/usr/bin/env python3
"""stroke_coherence_index.py — measure how thematically focused the writing stream is.

a writing system that produces meaningful content should exhibit some degree
of thematic continuity: consecutive strokes should relate to each other, even
as topics shift gradually. a stream that jumps wildly between unrelated topics
is either exploring broadly (healthy) or has lost the thread (unhealthy).

the stroke coherence index answers one question:

    "how thematically connected are consecutive strokes,
     and is the stream focused, flowing, scattered, or fragmented?"

formula:
    for each pair of consecutive strokes, compute the Jaccard similarity
    of their meaningful word sets (lowercased, stopword-filtered, min 3 chars).
    coherence = mean of pairwise similarities over the window.

    SCI = mean(Jaccard(stroke_i, stroke_{i+1})) for i in [0, n-2]

values:
    1.0  — perfectly coherent. every stroke shares vocabulary with the next.
    0.7  — focused. strong thematic continuity.
    0.4  — flowing. moderate overlap, natural topic drift.
    0.2  — scattered. weak connections between strokes.
    0.0  — fragmented. no vocabulary overlap at all.

classifications:
    FOCUSED      >= 0.6
    FLOWING      >= 0.4 and < 0.6
    SCATTERED    >= 0.2 and < 0.4
    FRAGMENTED   >= 0.1 and < 0.2
    INCOHERENT   <  0.1

input:
    data/strokes.jsonl     (stroke text content and timestamps)

usage:
    python3 tools/stroke_coherence_index.py
    python3 tools/stroke_coherence_index.py --hours 24
    python3 tools/stroke_coherence_index.py --last 100
    python3 tools/stroke_coherence_index.py --json
    python3 tools/stroke_coherence_index.py --remedy

exit codes:
    0 — focused or flowing (>= 0.4)
    1 — scattered (>= 0.2 and < 0.4)
    2 — fragmented or incoherent (< 0.2)
    3 — error
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any


REPO = Path(__file__).resolve().parent.parent
STROKES_PATH = REPO / "data" / "strokes.jsonl"

# common English stopwords to filter out before computing similarity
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
      - strip non-alpha characters from word boundaries
      - drop words shorter than 3 characters
      - drop stopwords
    """
    if not text:
        return set()
    raw = re.findall(r"[a-z]{3,}", text.lower())
    return {w for w in raw if w not in STOPWORDS}


def jaccard_similarity(a: set[str], b: set[str]) -> float:
    """Compute Jaccard similarity between two sets.

    Returns 0.0 if both sets are empty (no meaningful comparison possible).
    Returns 1.0 if both are empty (vacuously identical) — but we treat
    double-empty as 0.0 because it means neither stroke had content.
    """
    if not a and not b:
        return 0.0
    union = a | b
    if not union:
        return 0.0
    intersection = a & b
    return len(intersection) / len(union)


# ---------------------------------------------------------------------------
# Stroke loading
# ---------------------------------------------------------------------------

def load_strokes(hours: float | None = None, last_n: int | None = None) -> list[dict]:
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
                    "words": extract_words(text),
                })
            except (json.JSONDecodeError, KeyError):
                continue

    # sort by sequence number (should already be sorted, but be safe)
    strokes.sort(key=lambda s: s["seq"])

    if last_n is not None and last_n > 0:
        strokes = strokes[-last_n:]

    return strokes


# ---------------------------------------------------------------------------
# Coherence computation
# ---------------------------------------------------------------------------

def compute_pairwise_similarities(strokes: list[dict]) -> list[float]:
    """Compute Jaccard similarity between each pair of consecutive strokes."""
    if len(strokes) < 2:
        return []
    sims = []
    for i in range(1, len(strokes)):
        sim = jaccard_similarity(strokes[i - 1]["words"], strokes[i]["words"])
        sims.append(sim)
    return sims


def compute_coherence_index(strokes: list[dict]) -> dict[str, Any]:
    """Compute the stroke coherence index from a list of strokes."""
    n = len(strokes)
    if n < 2:
        return {
            "stroke_coherence_index": 0.0,
            "classification": "INCOHERENT",
            "total_strokes": n,
            "total_pairs": 0,
            "mean_similarity": 0.0,
            "median_similarity": 0.0,
            "min_similarity": 0.0,
            "max_similarity": 0.0,
            "std_similarity": 0.0,
            "trend": "insufficient_data",
            "kind_breakdown": _kind_breakdown(strokes),
            "per_kind_coherence": {},
        }

    sims = compute_pairwise_similarities(strokes)
    mean_sim = sum(sims) / len(sims)
    sorted_sims = sorted(sims)
    mid = len(sorted_sims) // 2
    median_sim = sorted_sims[mid] if len(sorted_sims) % 2 == 1 else (
        (sorted_sims[mid - 1] + sorted_sims[mid]) / 2
    )
    min_sim = min(sims)
    max_sim = max(sims)
    variance = sum((s - mean_sim) ** 2 for s in sims) / len(sims)
    std_sim = variance ** 0.5

    # classify
    if mean_sim >= 0.6:
        classification = "FOCUSED"
    elif mean_sim >= 0.4:
        classification = "FLOWING"
    elif mean_sim >= 0.2:
        classification = "SCATTERED"
    elif mean_sim >= 0.1:
        classification = "FRAGMENTED"
    else:
        classification = "INCOHERENT"

    # trend: compare first half vs second half
    half = len(sims) // 2
    if half >= 5:
        first_half_mean = sum(sims[:half]) / half
        second_half_mean = sum(sims[half:]) / (len(sims) - half)
        delta = second_half_mean - first_half_mean
        if delta > 0.03:
            trend = "improving"
        elif delta < -0.03:
            trend = "degrading"
        else:
            trend = "stable"
    else:
        trend = "insufficient_data"

    # per-kind coherence
    per_kind = _per_kind_coherence(strokes)

    return {
        "stroke_coherence_index": round(mean_sim, 4),
        "classification": classification,
        "total_strokes": n,
        "total_pairs": len(sims),
        "mean_similarity": round(mean_sim, 4),
        "median_similarity": round(median_sim, 4),
        "min_similarity": round(min_sim, 4),
        "max_similarity": round(max_sim, 4),
        "std_similarity": round(std_sim, 4),
        "trend": trend,
        "kind_breakdown": _kind_breakdown(strokes),
        "per_kind_coherence": per_kind,
    }


def _kind_breakdown(strokes: list[dict]) -> dict[str, int]:
    """Count strokes by kind."""
    counts: dict[str, int] = {}
    for s in strokes:
        kind = s.get("kind", "unknown")
        counts[kind] = counts.get(kind, 0) + 1
    return counts


def _per_kind_coherence(strokes: list[dict]) -> dict[str, float]:
    """Compute mean coherence for consecutive strokes of the same kind.

    Only includes pairs where both strokes share the same kind.
    """
    kind_sims: dict[str, list[float]] = {}
    for i in range(1, len(strokes)):
        if strokes[i]["kind"] == strokes[i - 1]["kind"]:
            kind = strokes[i]["kind"]
            sim = jaccard_similarity(strokes[i - 1]["words"], strokes[i]["words"])
            kind_sims.setdefault(kind, []).append(sim)

    result = {}
    for kind, sims in kind_sims.items():
        if sims:
            result[kind] = round(sum(sims) / len(sims), 4)
    return result


# ---------------------------------------------------------------------------
# Output formatting
# ---------------------------------------------------------------------------

def format_human(data: dict[str, Any]) -> str:
    """Format the index as human-readable text."""
    lines = [
        "",
        "Stroke Coherence Index",
        "─" * 45,
        f"Total strokes:           {data['total_strokes']}",
        f"Total pairs:             {data['total_pairs']}",
        f"",
        f"Mean similarity:         {data['mean_similarity']:.4f}",
        f"Median similarity:       {data['median_similarity']:.4f}",
        f"Min similarity:          {data['min_similarity']:.4f}",
        f"Max similarity:          {data['max_similarity']:.4f}",
        f"Std deviation:           {data['std_similarity']:.4f}",
        f"",
        f"Coherence index:         {data['stroke_coherence_index']:.4f}",
        f"Classification:          {data['classification']}",
        f"Trend:                   {data['trend']}",
        "",
    ]

    # kind breakdown
    if data.get("kind_breakdown"):
        lines.append("Stroke kind breakdown:")
        for kind, count in sorted(data["kind_breakdown"].items()):
            lines.append(f"  {kind:12s}  {count}")
        lines.append("")

    # per-kind coherence
    if data.get("per_kind_coherence"):
        lines.append("Per-kind coherence (same-kind pairs):")
        for kind, coh in sorted(data["per_kind_coherence"].items()):
            lines.append(f"  {kind:12s}  {coh:.4f}")
        lines.append("")

    return "\n".join(lines)


def get_remedy(data: dict[str, Any]) -> str:
    """Generate recommendations based on classification."""
    sci = data["stroke_coherence_index"]
    lines = ["Remediation:"]

    if sci < 0.1:
        lines.append("  - INCOHERENT: consecutive strokes share almost no vocabulary")
        lines.append("  - the writer may be cycling through templates without real content")
        lines.append("  - check stroke_novelty_decay and content_loop_detector")
        lines.append("  - consider reviewing writer_loop.py for degenerate output patterns")
    elif sci < 0.2:
        lines.append("  - FRAGMENTED: very weak thematic continuity between strokes")
        lines.append("  - the writer jumps topics without connecting them")
        lines.append("  - check if stroke_kind_scheduler is balancing kinds too aggressively")
    elif sci < 0.4:
        lines.append("  - SCATTERED: moderate topic drift between strokes")
        lines.append("  - some diversity is healthy; watch for sustained low coherence")
        lines.append("  - compare with stroke_diversity for the balance signal")
    elif sci < 0.6:
        lines.append("  - FLOWING: healthy topic drift with thematic connections")
        lines.append("  - this is the target range for a productive writing system")
    else:
        lines.append("  - FOCUSED: strong thematic continuity")
        lines.append("  - check that this isn't repetition disguised as coherence")
        lines.append("  - cross-reference stroke_echo_detector for duplicate content")

    if data["trend"] == "degrading":
        lines.append("  - TREND ALERT: coherence is declining over the window")
        lines.append("  - the writer may be losing its thread")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Measure stroke coherence of the writing system."
    )
    parser.add_argument(
        "--hours", type=float, default=None,
        help="time window in hours (default: all strokes)"
    )
    parser.add_argument(
        "--last", type=int, default=200,
        help="number of recent strokes to analyze (default: 200)"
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
        data = compute_coherence_index(strokes)
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(3)

    if args.json:
        print(json.dumps(data, indent=2))
    else:
        print(format_human(data))
        if args.remedy:
            print(get_remedy(data))

    # exit code based on classification
    sci = data["stroke_coherence_index"]
    if sci >= 0.4:
        sys.exit(0)
    elif sci >= 0.2:
        sys.exit(1)
    else:
        sys.exit(2)


if __name__ == "__main__":
    main()
