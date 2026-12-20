"""commit_message_evolution — track how commit messages evolve over time.

A long-running automated repository tends to develop repetitive commit
message patterns. This module analyses a sequence of commit messages,
measuring diversity, detecting emerging templates, tracking vocabulary
growth, and classifying the overall evolution trajectory.

Design
------

1. **Template extraction** — Normalise a commit message by replacing
   concrete values (numbers, hex hashes, dates, UUIDs, file paths)
   with placeholder tokens.  The result is a *template* that groups
   structurally identical messages together.

2. **Diversity ratio** — ``unique_templates / total_messages``.
   A ratio near 1.0 means every commit is unique; near 0.0 means
   the same template is repeated endlessly.

3. **Template emergence** — A template is *emerging* when its cumulative
   count reaches a threshold (default 3) within the analysis window.
   The detection records which commit triggered the emergence.

4. **Vocabulary growth** — Split messages into consecutive windows
   and count unique words per window.  Growth rate is the slope of a
   least-squares fit over the window vocabulary sizes.

5. **Evolution classification** —

   ============  ================================================
   label         meaning
   ============  ================================================
   diversifying  diversity ratio increasing across halves
   stable        diversity ratio roughly constant (±0.05)
   converging    diversity ratio decreasing
   formulaic     diversity ratio below 0.15 in the latest half
   ============  ================================================

6. **Full report** — Combines template extraction, diversity metrics,
   emergence events, vocabulary growth rate, evolution classification,
   and summary statistics.

Public API
----------

- ``extract_template(message)`` — normalise a commit message
- ``template_diversity(messages)`` — unique templates / total count
- ``detect_emergence(messages, threshold)`` — find template emergence
- ``vocabulary_growth(messages, window_size)`` — per-window vocab sizes
- ``growth_rate(sizes)`` — least-squares slope of a sequence
- ``classify_evolution(messages, window_size)`` — label the trajectory
- ``evolution_report(messages, window_size)`` — full report dict
"""

from __future__ import annotations

import re
import statistics
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Template extraction
# ---------------------------------------------------------------------------

# Order matters: more specific patterns must come before generic ones.
_NORMALISATIONS: List[Tuple[str, str]] = [
    (r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
     "<UUID>"),                                      # UUIDs (before hashes)
    (r"\b\d+\.\d+\.\d+\b", "<SEMVER>"),          # semver (before integers)
    (r"\b[0-9]{4}-[0-9]{2}-[0-9]{2}\b", "<DATE>"),  # ISO dates
    (r"\b\d+\.\d+\b", "<F>"),                      # decimals (before integers)
    (r"\b[0-9a-f]{7,40}\b", "<HASH>"),          # git hashes
    (r"\b\d+\b", "<N>"),                          # bare integers
    (r"[\w./-]+\.\w{1,5}", "<PATH>"),             # file paths
]


def extract_template(message: str) -> str:
    """Return a normalised template for *message*.

    Concrete values (numbers, hashes, dates, paths) are replaced with
    placeholder tokens so that structurally identical messages collapse
    to the same template.

    Examples
    --------
    >>> extract_template("visit 939: zone_attention_drift with 63 tests")
    'visit <N>: <PATH> with <N> tests'
    >>> extract_template("catch-up: hourly monitor auto-commit")
    'catch-up: hourly monitor auto-commit'
    """
    text = message.strip()
    for pattern, replacement in _NORMALISATIONS:
        text = re.sub(pattern, replacement, text)
    return text


# ---------------------------------------------------------------------------
# Diversity
# ---------------------------------------------------------------------------

def template_diversity(messages: Sequence[str]) -> float:
    """Return the fraction of unique templates in *messages*.

    Returns 1.0 when every message is unique, approaches 0.0 when
    all messages collapse to the same template.  Returns 0.0 for an
    empty sequence.

    Examples
    --------
    >>> template_diversity(["add foo", "add bar", "add baz"])
    1.0
    >>> template_diversity(["add 1", "add 2", "add 3"])
    0.3333333333333333
    >>> template_diversity([])
    0.0
    """
    if not messages:
        return 0.0
    templates = [extract_template(m) for m in messages]
    return len(set(templates)) / len(templates)


# ---------------------------------------------------------------------------
# Emergence detection
# ---------------------------------------------------------------------------

def detect_emergence(
    messages: Sequence[str],
    threshold: int = 3,
) -> List[Dict[str, Any]]:
    """Detect templates that reach *threshold* occurrences.

    Returns a list of dicts ``{"template", "index", "count"}`` sorted
    by the commit index at which emergence occurred.

    Examples
    --------
    >>> msgs = ["add 1", "fix bug", "add 2", "add 3", "fix bug", "fix bug"]
    >>> emerge = detect_emergence(msgs, threshold=3)
    >>> emerge[0]["template"]
    'add <N>'
    >>> emerge[0]["index"]
    3
    """
    counts: Counter = Counter()
    emerged: set = set()
    events: List[Dict[str, Any]] = []

    for idx, msg in enumerate(messages):
        tpl = extract_template(msg)
        counts[tpl] += 1
        if counts[tpl] >= threshold and tpl not in emerged:
            emerged.add(tpl)
            events.append({
                "template": tpl,
                "index": idx,
                "count": counts[tpl],
            })

    return sorted(events, key=lambda e: e["index"])


# ---------------------------------------------------------------------------
# Vocabulary growth
# ---------------------------------------------------------------------------

def _tokenise(text: str) -> List[str]:
    """Lowercase split on non-alphanumeric characters."""
    return [t for t in re.split(r"[^a-zA-Z0-9]+", text.lower()) if t]


def vocabulary_growth(
    messages: Sequence[str],
    window_size: int = 5,
) -> List[int]:
    """Return unique-word counts per window of *window_size* messages.

    Examples
    --------
    >>> vocabulary_growth(["hello world", "hello earth", "goodbye world"],
    ...                   window_size=2)
    [3, 4]
    """
    if window_size < 1:
        raise ValueError("window_size must be >= 1")
    sizes: List[int] = []
    for start in range(0, len(messages), window_size):
        chunk = messages[start : start + window_size]
        words: set = set()
        for msg in chunk:
            words.update(_tokenise(msg))
        sizes.append(len(words))
    return sizes


def growth_rate(sizes: Sequence[int]) -> float:
    """Return the least-squares slope of *sizes* indexed from 0.

    Returns 0.0 for sequences shorter than 2 elements.

    Examples
    --------
    >>> growth_rate([10, 12, 14, 16])
    2.0
    >>> growth_rate([5])
    0.0
    """
    n = len(sizes)
    if n < 2:
        return 0.0
    xs = list(range(n))
    mean_x = statistics.mean(xs)
    mean_y = statistics.mean(sizes)
    numerator = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, sizes))
    denominator = sum((x - mean_x) ** 2 for x in xs)
    if denominator == 0:
        return 0.0
    return numerator / denominator


# ---------------------------------------------------------------------------
# Evolution classification
# ---------------------------------------------------------------------------

def classify_evolution(
    messages: Sequence[str],
    window_size: int = 5,
) -> str:
    """Classify the overall commit-message evolution pattern.

    Returns one of: ``"diversifying"``, ``"stable"``, ``"converging"``,
    or ``"formulaic"``.

    The classification compares diversity ratios of the first and
    second halves of the message sequence:

    - **diversifying** — second-half diversity exceeds first by > 0.05
    - **stable** — halves differ by ≤ 0.05
    - **converging** — first-half diversity exceeds second by > 0.05
    - **formulaic** — second-half diversity is below 0.15
      (overrides the above when applicable)

    Examples
    --------
    >>> classify_evolution(["a", "b", "c", "d", "a", "b", "c", "d"])
    'stable'
    """
    if len(messages) < 4:
        return "stable"

    mid = len(messages) // 2
    first_half = messages[:mid]
    second_half = messages[mid:]

    d1 = template_diversity(first_half)
    d2 = template_diversity(second_half)

    if d2 < 0.15:
        return "formulaic"

    diff = d2 - d1
    if diff > 0.05:
        return "diversifying"
    if diff < -0.05:
        return "converging"
    return "stable"


# ---------------------------------------------------------------------------
# Full report
# ---------------------------------------------------------------------------

def evolution_report(
    messages: Sequence[str],
    window_size: int = 5,
    emergence_threshold: int = 3,
) -> Dict[str, Any]:
    """Build a comprehensive commit-message evolution report.

    The report dict contains:

    - ``total`` — number of messages analysed
    - ``unique_templates`` — count of distinct templates
    - ``diversity`` — overall diversity ratio
    - ``top_templates`` — 5 most frequent (template, count) pairs
    - ``emergence`` — list of emergence events
    - ``vocab_sizes`` — per-window vocabulary sizes
    - ``growth_rate`` — vocabulary growth slope
    - ``evolution`` — classification label
    - ``summary`` — human-readable one-liner

    Examples
    --------
    >>> msgs = [f"commit {i}" for i in range(20)]
    >>> rpt = evolution_report(msgs)
    >>> rpt["evolution"]
    'formulaic'
    >>> rpt["total"]
    20
    """
    templates = [extract_template(m) for m in messages]
    tpl_counts = Counter(templates)

    diversity = template_diversity(messages)
    emergence = detect_emergence(messages, threshold=emergence_threshold)
    vocab_sizes = vocabulary_growth(messages, window_size=window_size)
    gr = growth_rate(vocab_sizes)
    evo = classify_evolution(messages, window_size=window_size)

    top = tpl_counts.most_common(5)

    summary = (
        f"{len(messages)} messages, {len(tpl_counts)} templates, "
        f"diversity {diversity:.2f}, vocab growth {gr:+.2f} — {evo}"
    )

    return {
        "total": len(messages),
        "unique_templates": len(tpl_counts),
        "diversity": diversity,
        "top_templates": top,
        "emergence": emergence,
        "vocab_sizes": vocab_sizes,
        "growth_rate": gr,
        "evolution": evo,
        "summary": summary,
    }
