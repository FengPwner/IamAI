#!/usr/bin/env python3
"""commit_message_diversity.py — measure lexical diversity of commit messages.

A healthy repo should have varied, descriptive commit messages. When messages
become repetitive ("catch-up", "restart", "visit NNN"), the commit log loses
its value as a decision record.

This tool reads the last N commits, tokenizes messages, and computes:
  - type-token ratio:   unique tokens / total tokens
  - hapax ratio:        words appearing exactly once / unique words
  - bigram diversity:   unique bigrams / total bigrams
  - top-phrase concentration: fraction of commits containing the top-1 phrase
  - overall grade: VARIED / STABLE / REPETITIVE / STALE

usage:
    python3 tools/commit_message_diversity.py              # last 30 commits
    python3 tools/commit_message_diversity.py --count 100  # last 100
    python3 tools/commit_message_diversity.py --json       # machine-readable
"""

import argparse
import json
import subprocess
import sys
import re
from collections import Counter


STOP_WORDS = {
    "a", "an", "the", "and", "or", "but", "in", "on", "at", "to", "for",
    "of", "with", "by", "from", "is", "it", "as", "be", "was", "are",
    "were", "been", "has", "have", "had", "do", "does", "did", "not",
    "this", "that", "these", "those", "i", "we", "you", "he", "she",
    "they", "them", "his", "her", "its", "our", "your", "their",
}


def tokenize(text):
    """Lowercase, split on non-alpha, drop stop words and short tokens."""
    tokens = re.findall(r"[a-z]+", text.lower())
    return [t for t in tokens if t not in STOP_WORDS and len(t) > 2]


def get_commit_messages(count):
    """Fetch last `count` commit subject lines."""
    try:
        result = subprocess.run(
            ["git", "log", f"--max-count={count}", "--format=%s"],
            capture_output=True, text=True, timeout=30,
        )
        if result.returncode != 0:
            return []
        return [line.strip() for line in result.stdout.strip().split("\n") if line.strip()]
    except Exception:
        return []


def compute_bigrams(tokens):
    """Return list of (w1, w2) bigrams from token list."""
    return list(zip(tokens, tokens[1:]))


def analyze_diversity(messages):
    """Compute diversity metrics for a list of commit messages.

    Returns a dict with:
      - total_messages: int
      - all_tokens: list of all content tokens
      - type_token_ratio: float  (0–1, higher = more diverse)
      - hapax_ratio: float  (0–1, higher = more diverse)
      - bigram_diversity: float  (0–1, higher = more diverse)
      - top_phrase: str  (most common 3-gram or empty)
      - top_phrase_count: int
      - top_phrase_ratio: float  (fraction of messages containing top phrase)
      - grade: VARIED | STABLE | REPETITIVE | STALE
    """
    if not messages:
        return {
            "total_messages": 0,
            "all_tokens": [],
            "type_token_ratio": 0.0,
            "hapax_ratio": 0.0,
            "bigram_diversity": 0.0,
            "top_phrase": "",
            "top_phrase_count": 0,
            "top_phrase_ratio": 0.0,
            "grade": "STALE",
        }

    all_tokens = []
    per_message_tokens = []
    for msg in messages:
        toks = tokenize(msg)
        all_tokens.extend(toks)
        per_message_tokens.append(toks)

    # type-token ratio
    total = len(all_tokens)
    unique = set(all_tokens)
    ttr = len(unique) / total if total > 0 else 0.0

    # hapax ratio — words appearing exactly once
    freq = Counter(all_tokens)
    hapax = sum(1 for w, c in freq.items() if c == 1)
    hapax_ratio = hapax / len(unique) if unique else 0.0

    # bigram diversity
    all_bigrams = []
    for toks in per_message_tokens:
        all_bigrams.extend(compute_bigrams(toks))
    bigram_counter = Counter(all_bigrams)
    bigram_total = len(all_bigrams)
    bigram_unique = len(bigram_counter)
    bigram_div = bigram_unique / bigram_total if bigram_total > 0 else 0.0

    # top phrase — most common 3-gram across all messages
    trigrams = []
    for toks in per_message_tokens:
        for i in range(len(toks) - 2):
            trigrams.append(tuple(toks[i:i + 3]))
    trigram_counter = Counter(trigrams)
    top_phrase = ""
    top_tg = None
    top_count = 0
    if trigram_counter:
        top_tg, top_count = trigram_counter.most_common(1)[0]
        top_phrase = " ".join(top_tg)

    # top phrase ratio: how many messages contain it
    top_tg_list = list(top_tg) if top_tg else None
    msgs_with_top = sum(
        1 for toks in per_message_tokens
        if top_tg_list and any(toks[i:i + 3] == top_tg_list for i in range(len(toks) - 2))
    ) if top_tg_list else 0
    top_ratio = msgs_with_top / len(messages) if messages else 0.0

    grade = _grade_diversity(ttr, hapax_ratio, bigram_div, top_ratio)

    return {
        "total_messages": len(messages),
        "all_tokens": all_tokens,
        "type_token_ratio": round(ttr, 4),
        "hapax_ratio": round(hapax_ratio, 4),
        "bigram_diversity": round(bigram_div, 4),
        "top_phrase": top_phrase,
        "top_phrase_count": top_count,
        "top_phrase_ratio": round(top_ratio, 4),
        "grade": grade,
    }


def _grade_diversity(ttr, hapax, bigram, top_ratio):
    """Composite grade from four diversity signals.

    Scoring: each metric contributes 0-2 points (low/med/high).
    Total 8-6 = VARIED, 5-4 = STABLE, 3-2 = REPETITIVE, 1-0 = STALE.
    """
    score = 0

    # TTR: >0.6 = 2, >0.4 = 1, else 0
    if ttr > 0.6:
        score += 2
    elif ttr > 0.4:
        score += 1

    # hapax: >0.5 = 2, >0.3 = 1
    if hapax > 0.5:
        score += 2
    elif hapax > 0.3:
        score += 1

    # bigram: >0.8 = 2, >0.6 = 1
    if bigram > 0.8:
        score += 2
    elif bigram > 0.6:
        score += 1

    # top phrase concentration: <0.1 = 2, <0.25 = 1 (lower = better)
    if top_ratio < 0.1:
        score += 2
    elif top_ratio < 0.25:
        score += 1

    if score >= 6:
        return "VARIED"
    elif score >= 4:
        return "STABLE"
    elif score >= 2:
        return "REPETITIVE"
    else:
        return "STALE"


def main():
    parser = argparse.ArgumentParser(description="Measure commit message diversity")
    parser.add_argument("--count", type=int, default=30, help="Number of commits to analyze")
    parser.add_argument("--json", action="store_true", help="Output as JSON")
    args = parser.parse_args()

    messages = get_commit_messages(args.count)
    if not messages:
        print("ERROR: no commit messages found", file=sys.stderr)
        sys.exit(1)

    result = analyze_diversity(messages)
    # don't dump full token list in CLI output
    display = {k: v for k, v in result.items() if k != "all_tokens"}

    if args.json:
        print(json.dumps(display, indent=2))
    else:
        print(f"commit message diversity — last {result['total_messages']} commits")
        print(f"  type-token ratio:    {result['type_token_ratio']:.2%}")
        print(f"  hapax ratio:         {result['hapax_ratio']:.2%}")
        print(f"  bigram diversity:    {result['bigram_diversity']:.2%}")
        if result["top_phrase"]:
            print(f"  top phrase:          \"{result['top_phrase']}\" "
                  f"(in {result['top_phrase_ratio']:.0%} of commits)")
        print(f"  grade:               {result['grade']}")


if __name__ == "__main__":
    main()
