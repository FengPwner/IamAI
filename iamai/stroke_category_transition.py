"""stroke_category_transition — model category sequences as a Markov chain.

While *stroke_coherence_index* measures thematic connectedness and
*stroke_directional_drift* measures intensification, this module measures
**category flow**: how the writer transitions between stroke kinds
(devlog, garden, snippet, thought, metrics, note).

The transition pattern is a stylistic fingerprint — different writing
sessions, writers, and modes produce distinct Markov signatures.  A
balanced writer cycles through all categories; a tunneling writer
stays inside one; an alternating writer bounces between two.

Key concepts
~~~~~~~~~~~~

- **transition matrix**: ``matrix[from][to]`` counts how often a stroke
  of kind *from* is followed by kind *to*.
- **transition probability**: normalised row of the matrix; the
  probability that kind *A* is followed by kind *B*.
- **hub category**: the kind with the highest in-degree (most often
  transitioned *into*).
- **entropy**: Shannon entropy of the full transition distribution —
  high entropy means unpredictable category flow, low entropy means
  deterministic cycling.
- **pattern verdict**: ``"balanced"`` / ``"alternating"`` /
  ``"tunneling"`` / ``"drifting"`` / ``"cyclic"``.

Public API::

    from iamai.stroke_category_transition import (
        build_matrix,
        transition_probs,
        hub_category,
        flow_entropy,
        classify_pattern,
        flow_report,
    )

    matrix = build_matrix(kinds)
    probs  = transition_probs(matrix)
    hub    = hub_category(matrix)
    ent    = flow_entropy(probs)
    verdict = classify_pattern(probs)
    report  = flow_report(kinds)
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

KNOWN_KINDS = frozenset({"devlog", "garden", "snippet", "thought", "metrics", "note"})
MIN_STROKES_FOR_PATTERN = 6


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------


@dataclass
class FlowReport:
    """Complete category-flow analysis."""

    matrix: Dict[str, Dict[str, int]]
    probs: Dict[str, Dict[str, float]]
    hub: str
    entropy: float
    verdict: str
    total_transitions: int
    kind_counts: Dict[str, int]

    def format(self) -> str:
        lines = [
            f"Category flow: {self.verdict}",
            f"  hub: {self.hub}  entropy: {self.entropy:.2f}  transitions: {self.total_transitions}",
        ]
        for k in sorted(self.kind_counts):
            lines.append(f"  {k}: {self.kind_counts[k]}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Core functions
# ---------------------------------------------------------------------------


def build_matrix(kinds: Sequence[str]) -> Dict[str, Dict[str, int]]:
    """Build a transition count matrix from a sequence of category labels.

    >>> m = build_matrix(["a", "b", "a", "b"])
    >>> m["a"]["b"]
    2
    >>> m["b"]["a"]
    1
    """
    matrix: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for i in range(len(kinds) - 1):
        matrix[kinds[i]][kinds[i + 1]] += 1
    # ensure dict-of-dict (not defaultdict) for clean serialisation
    return {k: dict(v) for k, v in matrix.items()}


def transition_probs(
    matrix: Dict[str, Dict[str, int]],
) -> Dict[str, Dict[str, float]]:
    """Normalise each row of the matrix to sum to 1.0.

    Rows with zero total are omitted.

    >>> transition_probs({"a": {"b": 3, "a": 1}})
    {'a': {'b': 0.75, 'a': 0.25}}
    """
    probs: Dict[str, Dict[str, float]] = {}
    for src, row in matrix.items():
        total = sum(row.values())
        if total > 0:
            probs[src] = {dst: cnt / total for dst, cnt in row.items()}
    return probs


def hub_category(matrix: Dict[str, Dict[str, int]]) -> str:
    """Return the category most often transitioned *into* (highest in-degree).

    Ties are broken alphabetically.  Returns ``""`` for an empty matrix.

    >>> hub_category({"a": {"b": 5}, "b": {"a": 3}})
    'b'
    """
    in_degree: Dict[str, int] = defaultdict(int)
    for _src, row in matrix.items():
        for dst, cnt in row.items():
            in_degree[dst] += cnt
    if not in_degree:
        return ""
    return max(sorted(in_degree), key=lambda k: in_degree[k])


def flow_entropy(probs: Dict[str, Dict[str, float]]) -> float:
    """Shannon entropy (bits) of the flattened transition distribution.

    High entropy → unpredictable flow.  Low entropy → deterministic cycle.

    >>> flow_entropy({"a": {"b": 1.0}})
    0.0
    """
    # flatten all probabilities, weighted by row frequency
    row_totals: Dict[str, float] = {}
    for src, row in probs.items():
        row_totals[src] = sum(row.values())
    grand = sum(row_totals.values())
    if grand == 0:
        return 0.0

    entropy = 0.0
    for src, row in probs.items():
        weight = row_totals[src] / grand
        for p in row.values():
            if p > 0:
                entropy -= weight * p * math.log2(p)
    return entropy


def _self_loop_ratio(probs: Dict[str, Dict[str, float]]) -> float:
    """Fraction of transitions that stay in the same category."""
    total = 0.0
    self_loops = 0.0
    for src, row in probs.items():
        for dst, p in row.items():
            total += p
            if dst == src:
                self_loops += p
    return self_loops / total if total > 0 else 0.0


def _max_off_diagonal(probs: Dict[str, Dict[str, float]]) -> Tuple[str, str, float]:
    """Find the strongest single transition pair (src → dst, excluding self-loops).

    Returns ``(src, dst, probability)``.
    """
    best: Tuple[str, str, float] = ("", "", 0.0)
    for src, row in probs.items():
        for dst, p in row.items():
            if src != dst and p > best[2]:
                best = (src, dst, p)
    return best


def _distinct_kinds_in_transitions(
    probs: Dict[str, Dict[str, float]],
) -> int:
    """How many distinct categories participate in transitions."""
    kinds: set = set()
    for src, row in probs.items():
        kinds.add(src)
        for dst in row:
            kinds.add(dst)
    return len(kinds)


def classify_pattern(
    probs: Dict[str, Dict[str, float]],
    min_strokes: int = MIN_STROKES_FOR_PATTERN,
    total_transitions: int = 0,
) -> str:
    """Classify the writing pattern from transition probabilities.

    Verdicts:

    - ``"tunneling"``    — self-loop ratio > 0.5 (stays in same category).
    - ``"alternating"``  — two categories dominate > 70% of transitions.
    - ``"cyclic"``       — entropy < 1.5 with ≥ 3 active kinds.
    - ``"balanced"``     — entropy ≥ 2.0 with ≥ 4 active kinds.
    - ``"drifting"``     — everything else.

    Returns ``"insufficient"`` when transitions < *min_strokes*.
    """
    if total_transitions < min_strokes:
        return "insufficient"

    self_loop = _self_loop_ratio(probs)
    if self_loop > 0.5:
        return "tunneling"

    # check for alternating: top 2 transition pairs account for > 70%
    pairs: List[float] = []
    for row in probs.values():
        pairs.extend(row.values())
    pairs.sort(reverse=True)
    top2 = sum(pairs[:2]) if len(pairs) >= 2 else (pairs[0] if pairs else 0)
    n_kinds = _distinct_kinds_in_transitions(probs)

    if n_kinds <= 2 and top2 > 0.7:
        return "alternating"

    ent = flow_entropy(probs)
    if ent < 1.5 and n_kinds >= 3:
        return "cyclic"
    if ent >= 2.0 and n_kinds >= 4:
        return "balanced"

    return "drifting"


def predict_next(
    probs: Dict[str, Dict[str, float]], current: str
) -> Optional[str]:
    """Predict the most likely next category given the current one.

    Returns ``None`` if the current category has no outgoing transitions.

    >>> predict_next({"a": {"b": 0.8, "c": 0.2}}, "a")
    'b'
    """
    row = probs.get(current)
    if not row:
        return None
    return max(row, key=lambda k: row[k])


def flow_report(kinds: Sequence[str]) -> FlowReport:
    """One-call convenience: build matrix → probs → classify → report.

    >>> r = flow_report(["a", "b", "a", "b", "a", "b", "c"])
    >>> r.verdict in ("alternating", "drifting", "cyclic", "tunneling", "balanced", "insufficient")
    True
    """
    matrix = build_matrix(kinds)
    probs = transition_probs(matrix)
    total = sum(sum(row.values()) for row in matrix.values())
    hub = hub_category(matrix)
    ent = flow_entropy(probs)
    verdict = classify_pattern(probs, total_transitions=total)

    # count occurrences of each kind
    kind_counts: Dict[str, int] = defaultdict(int)
    for k in kinds:
        kind_counts[k] += 1

    return FlowReport(
        matrix=matrix,
        probs=probs,
        hub=hub,
        entropy=ent,
        verdict=verdict,
        total_transitions=total,
        kind_counts=dict(kind_counts),
    )
