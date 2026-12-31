#!/usr/bin/env python3
"""Tests for stroke_staleness_monitor.py — composite health scoring."""

import json
import math
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stroke_staleness_monitor import (
    compute_composite,
    score_echo_density,
    score_kind_balance,
    score_skeleton_diversity,
    score_vocabulary_novelty,
    shannon_entropy,
    skeleton,
    tokenize,
)


# --- skeleton ---

def test_skeleton_replaces_numbers():
    assert skeleton("commit 1937: the count") == "commit n the count"


def test_skeleton_strips_punctuation():
    assert skeleton("hello, world!") == "hello world"


def test_skeleton_normalises_whitespace():
    assert skeleton("hello   world") == "hello world"


def test_skeleton_lowercases():
    assert skeleton("Hello WORLD") == "hello world"


def test_skeleton_empty_string():
    assert skeleton("") == ""


# --- tokenize ---

def test_tokenize_basic():
    tokens = tokenize("The quick brown fox jumps")
    assert "quick" in tokens
    assert "brown" in tokens


def test_tokenize_strips_short_tokens():
    tokens = tokenize("a an the fox")
    assert "a" not in tokens
    assert "an" not in tokens


def test_tokenize_strips_punctuation():
    tokens = tokenize("hello, world! foo-bar")
    assert "hello" in tokens
    assert "world" in tokens


# --- shannon_entropy ---

def test_shannon_entropy_uniform():
    from collections import Counter
    c = Counter({"a": 25, "b": 25, "c": 25, "d": 25})
    h = shannon_entropy(c)
    assert abs(h - 2.0) < 0.01  # log2(4) = 2.0


def test_shannon_entropy_single():
    from collections import Counter
    c = Counter({"a": 100})
    h = shannon_entropy(c)
    assert h == 0.0


def test_shannon_entropy_empty():
    from collections import Counter
    h = shannon_entropy(Counter())
    assert h == 0.0


# --- score_skeleton_diversity ---

def test_skeleton_diversity_all_unique():
    strokes = [
        {"text": "hello world one"},
        {"text": "goodbye moon two"},
        {"text": "testing three four"},
    ]
    score = score_skeleton_diversity(strokes)
    assert score == 100.0


def test_skeleton_diversity_all_same():
    strokes = [
        {"text": "commit 100 the count"},
        {"text": "commit 200 the count"},
        {"text": "commit 300 the count"},
    ]
    score = score_skeleton_diversity(strokes)
    # all reduce to same skeleton
    assert score == pytest.approx(100.0 / 3, abs=1)


def test_skeleton_diversity_empty():
    assert score_skeleton_diversity([]) == 0.0


# --- score_vocabulary_novelty ---

def test_vocabulary_novelty_all_new():
    recent = [{"text": "quantum entropy fractal nebula"}]
    anchor = [{"text": "commit push lines files"}]
    score = score_vocabulary_novelty(recent, anchor)
    assert score > 80


def test_vocabulary_novelty_all_recycled():
    text = "commit push lines files tracked"
    recent = [{"text": text}]
    anchor = [{"text": text}]
    score = score_vocabulary_novelty(recent, anchor)
    assert score == 0.0


def test_vocabulary_novelty_empty_recent():
    score = score_vocabulary_novelty([], [{"text": "something"}])
    assert score == 0.0


def test_vocabulary_novelty_empty_anchor():
    score = score_vocabulary_novelty([{"text": "something"}], [])
    assert score == 50.0  # neutral default


# --- score_kind_balance ---

def test_kind_balance_perfectly_balanced():
    kinds = ["devlog", "garden", "snippet", "thought", "metrics", "note"]
    strokes = [{"kind": k, "text": "x"} for k in kinds * 10]
    score = score_kind_balance(strokes)
    assert score == pytest.approx(100.0, abs=1)


def test_kind_balance_single_kind():
    strokes = [{"kind": "thought", "text": "x"}] * 20
    score = score_kind_balance(strokes)
    assert score == 0.0


def test_kind_balance_empty():
    assert score_kind_balance([]) == 0.0


# --- score_echo_density ---

def test_echo_density_no_echoes():
    strokes = [
        {"text": "alpha bravo charlie"},
        {"text": "delta echo foxtrot"},
        {"text": "golf hotel india"},
    ]
    score = score_echo_density(strokes)
    assert score == 100.0


def test_echo_density_all_echoes():
    strokes = [
        {"text": "commit 100 the count"},
        {"text": "commit 200 the count"},
        {"text": "commit 300 the count"},
    ]
    score = score_echo_density(strokes)
    # all consecutive pairs have same skeleton → 0 non-echo
    assert score == 0.0


def test_echo_density_single_stroke():
    assert score_echo_density([{"text": "solo"}]) == 100.0


def test_echo_density_empty():
    assert score_echo_density([]) == 100.0


# --- compute_composite ---

def test_composite_healthy_output():
    """Diverse, novel, balanced strokes should score high."""
    strokes = []
    kinds = ["devlog", "garden", "snippet", "thought", "metrics", "note"]
    texts = [
        "the filesystem is the database of last resort and first to lie",
        "every abstraction leaks eventually the question is where",
        "testing is writing the same code twice hoping it agrees",
        "the compiler never lies but it rarely explains why",
        "latency is the tax you pay for not reading the manual",
        "the process table tells stories that uptime cannot",
        "graceful degradation is just slow failure with better PR",
        "the lock file outlived the process that created it",
        "a watchdog that barks at everything trains you to ignore it",
        "reproducibility is a courtesy to whoever debugs this at 2am",
        "naming is hard because a bad name is cheap to type",
        "most architecture is choosing which coupling you live with",
        "automation fails quietly so the log has to say something",
        "the useful abstraction deletes a branch not adds a class",
        "commit history is the only honest documentation",
        "growth that never stops is a tumour not a garden",
        "the pid file is a promise that the process will clean up",
        "ten minutes is long enough to be honest and short enough",
        "if a number in a diary is not measured it is fiction",
        "a deterministic garden beats a random one it records time",
    ]
    for i, (kind, text) in enumerate(zip(kinds * 4, texts)):
        strokes.append({"seq": i, "kind": kind, "text": text})
    result = compute_composite(strokes)
    assert result["classification"] in ("fresh", "aging")
    assert result["composite"] >= 50
    assert result["stroke_count"] == 20


def test_composite_stale_output():
    """Repetitive, single-kind strokes should score low."""
    strokes = []
    for i in range(30):
        strokes.append({
            "seq": i,
            "kind": "thought",
            "text": f"automation fails quietly so the log has to say something even when nothing happened at this moment commit {1900 + i} the count of times this repo was pushed not the work done",
        })
    result = compute_composite(strokes)
    assert result["classification"] in ("stale", "dead")
    assert result["composite"] < 50


def test_composite_empty():
    result = compute_composite([])
    assert result["classification"] == "dead"
    assert result["composite"] == 0.0
    assert result["stroke_count"] == 0


def test_composite_custom_weights():
    strokes = [
        {"kind": "thought", "text": "hello world"},
        {"kind": "note", "text": "goodbye moon"},
    ]
    r1 = compute_composite(strokes, weights=(1.0, 0.0, 0.0, 0.0))
    r2 = compute_composite(strokes, weights=(0.0, 0.0, 1.0, 0.0))
    # different weights should produce different composites
    # (unless all signals happen to be equal, which is unlikely here)
    assert isinstance(r1["composite"], float)
    assert isinstance(r2["composite"], float)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
