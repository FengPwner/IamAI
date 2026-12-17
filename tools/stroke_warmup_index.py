#!/usr/bin/env python3
"""stroke_warmup_index.py — measure the post-restart warm-up cost.

problem:
  after a restart, the writer eventually produces strokes again, but the
  first few strokes may be slower, shorter, or less diverse than steady
  state.  this "warm-up debt" is invisible if you only look at whether
  the process is alive — it shows up as reduced output quality for the
  first N strokes.

what this tool measures:
  for each restart event, compare the first `window` strokes after the
  restart against the writer's steady-state baseline.  the warm-up index
  is a ratio: 1.0 means the post-restart strokes are at baseline quality;
  <1.0 means the writer was still warming up.

  quality is measured along three axes:
  - **cadence**: mean inter-stroke interval vs baseline cadence
  - **richness**: mean stroke text length vs baseline length
  - **diversity**: unique kind distribution vs baseline distribution

usage:
  python3 tools/stroke_warmup_index.py [--json] [--window N] [--last K]
  --json        machine-readable output
  --window N    number of post-restart strokes to evaluate (default: 10)
  --last K      only report on the most recent K restarts (default: all)

exit codes:
  0 — report generated successfully
  1 — insufficient data
  2 — error
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
DEFAULT_STROKES = REPO / "data" / "strokes.jsonl"
DEFAULT_STATE = REPO / "data" / "writer_state.qwen.json"


@dataclass
class WarmupResult:
    """Warm-up analysis for a single restart event."""

    restart_seq: int
    window_size: int
    cadence_ratio: float      # post/baseline; 1.0 = perfect
    richness_ratio: float     # post/baseline text length
    diversity_score: float    # 0-1; 1.0 = same kind mix as baseline
    composite_index: float    # weighted combination
    classification: str       # warm / warming / cold

    def to_dict(self) -> dict:
        return {
            "restart_seq": self.restart_seq,
            "window_size": self.window_size,
            "cadence_ratio": round(self.cadence_ratio, 3),
            "richness_ratio": round(self.richness_ratio, 3),
            "diversity_score": round(self.diversity_score, 3),
            "composite_index": round(self.composite_index, 3),
            "classification": self.classification,
        }


def load_strokes(path: Path) -> list[dict]:
    """Load strokes from JSONL file."""
    strokes = []
    if not path.exists():
        return strokes
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                strokes.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return strokes


def parse_timestamp(ts: str) -> float | None:
    """Parse ISO timestamp to epoch seconds. Returns None on failure."""
    from datetime import datetime, timezone
    if not ts:
        return None
    for fmt in (
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S.%fZ",
    ):
        try:
            dt = datetime.strptime(ts, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            continue
    # Try replacing Z with +00:00
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return dt.timestamp()
    except (ValueError, AttributeError):
        return None


def find_restart_points(strokes: list[dict]) -> list[int]:
    """Identify restart points by detecting gaps > 2x the median cadence.

    Returns the indices of the first stroke after each restart.
    """
    if len(strokes) < 20:
        return []

    # Compute all intervals
    timestamps = []
    for idx, s in enumerate(strokes):
        ts = parse_timestamp(s.get("at", ""))
        if ts is not None:
            timestamps.append((ts, idx))

    if len(timestamps) < 20:
        return []

    intervals = []
    for i in range(1, len(timestamps)):
        intervals.append(timestamps[i][0] - timestamps[i - 1][0])

    intervals_sorted = sorted(intervals)
    median_interval = intervals_sorted[len(intervals_sorted) // 2]
    threshold = max(median_interval * 2.5, 600)  # at least 10 min

    restarts = []
    for i, interval in enumerate(intervals):
        if interval > threshold:
            # The stroke after the gap is the restart point
            restarts.append(timestamps[i + 1][1])

    return restarts


def compute_baseline(strokes: list[dict], exclude_after: set[int]) -> dict:
    """Compute baseline metrics from steady-state strokes."""
    steady = [s for i, s in enumerate(strokes) if i not in exclude_after]
    if len(steady) < 10:
        return {"cadence": 0, "richness": 0, "kind_dist": {}}

    # Cadence: median inter-stroke interval
    times = []
    for s in steady:
        ts = parse_timestamp(s.get("at", ""))
        if ts is not None:
            times.append(ts)

    intervals = []
    for i in range(1, len(times)):
        gap = times[i] - times[i - 1]
        if 0 < gap < 3600:  # ignore huge gaps
            intervals.append(gap)

    cadence = sorted(intervals)[len(intervals) // 2] if intervals else 0

    # Richness: median text length
    lengths = []
    for s in steady:
        text = s.get("text", "")
        if text:
            lengths.append(len(text))
    richness = sorted(lengths)[len(lengths) // 2] if lengths else 0

    # Kind distribution
    kind_dist: dict[str, int] = {}
    for s in steady:
        kind = s.get("kind", "unknown")
        kind_dist[kind] = kind_dist.get(kind, 0) + 1

    return {"cadence": cadence, "richness": richness, "kind_dist": kind_dist}


def compute_warmup_metrics(
    strokes: list[dict],
    start_idx: int,
    window: int,
    baseline: dict,
) -> WarmupResult:
    """Compute warm-up metrics for strokes[start_idx:start_idx+window]."""
    end_idx = min(start_idx + window, len(strokes))
    actual_window = end_idx - start_idx

    if actual_window < 3:
        return WarmupResult(
            restart_seq=start_idx,
            window_size=actual_window,
            cadence_ratio=0.0,
            richness_ratio=0.0,
            diversity_score=0.0,
            composite_index=0.0,
            classification="cold",
        )

    window_strokes = strokes[start_idx:end_idx]

    # Cadence ratio
    times = []
    for s in window_strokes:
        ts = parse_timestamp(s.get("at", ""))
        if ts is not None:
            times.append(ts)

    if len(times) >= 2 and baseline["cadence"] > 0:
        intervals = [times[i] - times[i - 1] for i in range(1, len(times))]
        post_cadence = sum(intervals) / len(intervals)
        # Ratio: baseline/post; if post is slower, ratio < 1
        cadence_ratio = min(baseline["cadence"] / post_cadence, 2.0) if post_cadence > 0 else 0.0
    else:
        cadence_ratio = 0.0

    # Richness ratio
    lengths = [len(s.get("text", "")) for s in window_strokes if s.get("text")]
    if lengths and baseline["richness"] > 0:
        post_richness = sum(lengths) / len(lengths)
        richness_ratio = min(post_richness / baseline["richness"], 2.0)
    else:
        richness_ratio = 0.0

    # Diversity score (Jaccard-like overlap of kind distributions)
    post_kinds: dict[str, int] = {}
    for s in window_strokes:
        kind = s.get("kind", "unknown")
        post_kinds[kind] = post_kinds.get(kind, 0) + 1

    base_kinds = baseline.get("kind_dist", {})
    if base_kinds and post_kinds:
        base_set = set(base_kinds.keys())
        post_set = set(post_kinds.keys())
        overlap = len(base_set & post_set)
        union = len(base_set | post_set)
        diversity_score = overlap / union if union > 0 else 0.0
    else:
        diversity_score = 0.0

    # Composite: weighted average (cadence 40%, richness 30%, diversity 30%)
    composite = cadence_ratio * 0.4 + richness_ratio * 0.3 + diversity_score * 0.3

    # Classification
    if composite >= 0.8:
        classification = "warm"
    elif composite >= 0.5:
        classification = "warming"
    else:
        classification = "cold"

    return WarmupResult(
        restart_seq=start_idx,
        window_size=actual_window,
        cadence_ratio=cadence_ratio,
        richness_ratio=richness_ratio,
        diversity_score=diversity_score,
        composite_index=composite,
        classification=classification,
    )


def analyze_warmup(
    strokes_path: Path = DEFAULT_STROKES,
    window: int = 10,
    last_k: int | None = None,
) -> list[WarmupResult]:
    """Run warm-up analysis across all restart events."""
    strokes = load_strokes(strokes_path)
    if len(strokes) < 30:
        return []

    restarts = find_restart_points(strokes)
    if not restarts:
        return []

    # Exclude post-restart strokes from baseline calculation
    exclude = set()
    for r in restarts:
        for i in range(r, min(r + window, len(strokes))):
            exclude.add(i)

    baseline = compute_baseline(strokes, exclude)
    if baseline["cadence"] == 0 and baseline["richness"] == 0:
        return []

    results = []
    for restart_idx in restarts:
        result = compute_warmup_metrics(strokes, restart_idx, window, baseline)
        results.append(result)

    if last_k is not None and last_k > 0:
        results = results[-last_k:]

    return results


def format_report(results: list[WarmupResult]) -> str:
    """Format results as human-readable report."""
    if not results:
        return "insufficient data for warm-up analysis"

    lines = [
        f"stroke warm-up index — {len(results)} restart(s) analyzed",
        "",
    ]

    for r in results:
        lines.append(
            f"  restart @{r.restart_seq}: "
            f"index={r.composite_index:.2f} ({r.classification})"
        )
        lines.append(
            f"    cadence={r.cadence_ratio:.2f}  "
            f"richness={r.richness_ratio:.2f}  "
            f"diversity={r.diversity_score:.2f}  "
            f"window={r.window_size}"
        )

    # Summary
    indices = [r.composite_index for r in results]
    warm = sum(1 for r in results if r.classification == "warm")
    warming = sum(1 for r in results if r.classification == "warming")
    cold = sum(1 for r in results if r.classification == "cold")

    lines.append("")
    lines.append(
        f"summary: mean={sum(indices)/len(indices):.2f}  "
        f"warm={warm}  warming={warming}  cold={cold}"
    )

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure post-restart warm-up cost")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--window", type=int, default=10, help="strokes to evaluate post-restart")
    parser.add_argument("--last", type=int, default=None, help="only most recent K restarts")
    parser.add_argument("--strokes", type=str, default=str(DEFAULT_STROKES), help="strokes file")
    args = parser.parse_args()

    results = analyze_warmup(
        strokes_path=Path(args.strokes),
        window=args.window,
        last_k=args.last,
    )

    if not results:
        print("insufficient data for warm-up analysis", file=sys.stderr)
        return 1

    if args.json:
        output = {
            "restarts": [r.to_dict() for r in results],
            "summary": {
                "count": len(results),
                "mean_index": round(
                    sum(r.composite_index for r in results) / len(results), 3
                ),
                "warm": sum(1 for r in results if r.classification == "warm"),
                "warming": sum(1 for r in results if r.classification == "warming"),
                "cold": sum(1 for r in results if r.classification == "cold"),
            },
        }
        print(json.dumps(output, indent=2))
    else:
        print(format_report(results))

    # Exit code based on worst classification
    if any(r.classification == "cold" for r in results):
        return 2
    if any(r.classification == "warming" for r in results):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
