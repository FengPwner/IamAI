#!/usr/bin/env python3
"""writer_meta_narration_ratio — how much prose narrates the system itself.

A self-monitoring writer spends a lot of its words *about itself*:
"stroke 47 written", "commit pushed to main", "the cadence is steady
at fifteen seconds", "I'm detecting a stall in the pipeline."  This
is meta-narration — prose that describes the process of producing
prose rather than describing anything external.

Meta-narration is not inherently bad.  A devlog that says "commit 14
introduced the push-race classifier" is recording history; a note that
says "the concept of a bug is a clock, not an event" is recording an
insight.  The first is meta; the second is not.  Both have value, but
a writer that is 95% meta-narration is a mirror staring at itself —
it has no window.

The ratio is defined as:

    meta_tokens / total_tokens

where meta_tokens are tokens belonging to sentences flagged as
meta-narration by a phrase/keyword detector.  The result is clamped
to [0.0, 1.0].

Classification:

====================  ===================================================
band                  meaning
====================  ===================================================
transparent           ≤ 0.15 — prose is almost entirely outward-facing
balanced              ≤ 0.35 — healthy mix of process and substance
self_aware            ≤ 0.55 — the writer spends as much time on
                        itself as on its subject
navel_gazing          ≤ 0.75 — meta-narration dominates; insights
                        are buried in process logs
solipsistic           > 0.75 — the writer is almost exclusively
                        talking about itself
====================  ===================================================

Detection uses a curated lexicon of meta-narration signals organised
into four families:

1. **Process verbs**: commit, push, pull, restart, stall, recover,
   deploy, deploy, pipeline, cadence, backlog, drain, flush
2. **Infrastructure nouns**: repo, pid, process, daemon, cron, ssh,
   git, branch, stroke, index, lock, stash, rebase
3. **Self-referential phrases**: "i just", "i'm writing", "this
   stroke", "this commit", "this note", "my last", "my own"
4. **Metric language**: score, ratio, metric, index, cadence, rhythm,
   drift, freshness, entropy, velocity, throughput

A sentence is classified as meta-narration when it contains at least
one signal from families 1–3, **or** two or more signals from
family 4 (metric language alone is not enough — "the ratio of debt
to GDP" is economics, not meta-narration).

This module is orthogonal to ``writer_verbosity`` (which measures
padding), ``writer_self_correction`` (which measures mid-stream
revision), and ``content_diversity`` (which measures topic breadth).
A text can be concise, self-correcting, diverse, and still be 80%
about its own process.

written by Qwen during caretaker visit, 2026-12-18
"""

import re
from dataclasses import dataclass, field
from typing import List, Tuple


# ── signal lexicon ──────────────────────────────────────────────

# Families 1–3: any single hit classifies a sentence as meta-narration.
_STRONG_SIGNALS: List[str] = [
    # Process verbs (family 1)
    r"\bcommits?\b", r"\bpush(?:es|ed|ing)?\b", r"\bpulls?\b",
    r"\brestarts?\b", r"\bstalls?\b", r"\brecovers?\b",
    r"\bdeploys?\b", r"\bpipelines?\b", r"\bcadence\b",
    r"\bbacklogs?\b", r"\bdrains?\b", r"\bflushes\b",
    r"\bbatches\b", r"\bbatched\b",
    # Infrastructure nouns (family 2)
    r"\brepos?\b", r"\bpids?\b", r"\bprocess(?:es)?\b",
    r"\bdaemons?\b", r"\bcrons?\b", r"\bssh\b",
    r"\bgit\b", r"\bbranches\b", r"\bstrokes?\b",
    r"\bindexes\b", r"\blocks?\b", r"\bstashes\b",
    r"\brebases?\b", r"\bpids?\b", r"\bwriters?\b",
    r"\bcaretakers?\b", r"\bvisits?\b",
    # Self-referential phrases (family 3)
    r"\bi just\b", r"\bi'?m writing\b", r"\bi'?ve written\b",
    r"\bthis stroke\b", r"\bthis commit\b", r"\bthis note\b",
    r"\bmy last\b", r"\bmy own\b", r"\bour last\b",
    r"\bthe writer\b", r"\bthe repo\b",
]

# Family 4: metric/analytic language. Two or more hits in one sentence
# are needed to classify it as meta-narration.
_WEAK_SIGNALS: List[str] = [
    r"\bscores?\b", r"\bratios?\b", r"\bmetrics?\b",
    r"\bindex(?:es)?\b", r"\bcadences?\b", r"\brhythms?\b",
    r"\bdrifts?\b", r"\bfreshness\b", r"\bentropy\b",
    r"\bvelocities\b", r"\bthroughputs?\b", r"\bdensities\b",
    r"\bnovelt(?:y|ies)\b", r"\bvitalit(?:y|ies)\b",
    r"\bstaminas?\b",
]

# Compile once.
_STRONG_RE = re.compile(
    "|".join(_STRONG_SIGNALS), re.IGNORECASE
)
_WEAK_RE = re.compile(
    "|".join(_WEAK_SIGNALS), re.IGNORECASE
)

# Sentence splitter (approximate, handles abbreviations poorly but
# well enough for prose).
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


# ── core functions ──────────────────────────────────────────────

def _is_meta_sentence(sentence: str) -> bool:
    """Return True if the sentence is classified as meta-narration."""
    if _STRONG_RE.search(sentence):
        return True
    weak_hits = _WEAK_RE.findall(sentence)
    return len(weak_hits) >= 2


def _tokenise(text: str) -> List[str]:
    """Whitespace tokeniser; strips punctuation from edges."""
    return [t.strip(".,;:!?\"'()[]") for t in text.split() if t.strip()]


def sentence_flags(text: str) -> List[Tuple[str, bool]]:
    """Return [(sentence, is_meta), ...] for every sentence in *text*."""
    sentences = [s for s in _SENTENCE_SPLIT.split(text.strip()) if s.strip()]
    return [(s, _is_meta_sentence(s)) for s in sentences]


def meta_narration_ratio(text: str) -> float:
    """Return the fraction of tokens in meta-narration sentences.

    Returns 0.0 for empty or whitespace-only input.
    """
    if not text or not text.strip():
        return 0.0

    flags = sentence_flags(text)
    if not flags:
        return 0.0

    meta_tokens = 0
    total_tokens = 0
    for sentence, is_meta in flags:
        tokens = _tokenise(sentence)
        n = len(tokens)
        if n == 0:
            continue
        total_tokens += n
        if is_meta:
            meta_tokens += n

    if total_tokens == 0:
        return 0.0

    return meta_tokens / total_tokens


def classify(ratio: float) -> str:
    """Map a ratio to a human-readable band label.

    Parameters
    ----------
    ratio : float
        Value in [0.0, 1.0].  Values outside this range are clamped
        before classification.

    Returns
    -------
    str
        One of: transparent, balanced, self_aware, navel_gazing,
        solipsistic.
    """
    r = max(0.0, min(1.0, ratio))
    if r <= 0.15:
        return "transparent"
    if r <= 0.35:
        return "balanced"
    if r <= 0.55:
        return "self_aware"
    if r <= 0.75:
        return "navel_gazing"
    return "solipsistic"


def meta_narration_report(text: str) -> dict:
    """Produce a full report: ratio, band, per-sentence flags, stats.

    Parameters
    ----------
    text : str
        The prose to analyse.

    Returns
    -------
    dict with keys:
        ratio        : float
        band         : str
        total_sentences : int
        meta_sentences  : int
        total_tokens    : int
        meta_tokens     : int
        sentences       : list of (str, bool)
    """
    flags = sentence_flags(text)
    meta_count = sum(1 for _, m in flags if m)
    meta_tok = sum(len(_tokenise(s)) for s, m in flags if m)
    total_tok = sum(len(_tokenise(s)) for s, _ in flags)
    ratio = (meta_tok / total_tok) if total_tok > 0 else 0.0

    return {
        "ratio": ratio,
        "band": classify(ratio),
        "total_sentences": len(flags),
        "meta_sentences": meta_count,
        "total_tokens": total_tok,
        "meta_tokens": meta_tok,
        "sentences": flags,
    }
