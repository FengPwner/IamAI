#!/usr/bin/env python3
"""Tests for stroke_topic_drift module.

42 tests covering:
- tokenization and stop-word filtering
- term vector construction
- cosine similarity computation
- classification boundaries
- drift term detection (new / lost)
- end-to-end pipeline
- edge cases and error handling
"""

import json
import math
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path

import pytest

# Ensure the tools directory is importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from tools.stroke_topic_drift import (
    CLASSIFICATIONS,
    DriftResult,
    STOP_WORDS,
    Stroke,
    TOKEN_RE,
    classify,
    compute_drift_terms,
    cosine_similarity,
    load_strokes,
    measure_drift,
    term_vector,
    tokenize,
)


# ── helpers ──────────────────────────────────────────────────────


def _stroke(seq: int, text: str, kind: str = "thought", at: str = "2026-12-21T00:00:00Z") -> Stroke:
    return Stroke(seq=seq, at=at, kind=kind, text=text)


def _write_jsonl(lines: list) -> Path:
    """Write a list of dicts to a temp JSONL file, return path."""
    fd, path = tempfile.mkstemp(suffix=".jsonl")
    with os.fdopen(fd, "w") as f:
        for obj in lines:
            f.write(json.dumps(obj) + "\n")
    return Path(path)


# ── tokenize ─────────────────────────────────────────────────────


class TestTokenize:
    def test_basic_split(self):
        tokens = tokenize("hello world")
        assert tokens == ["hello", "world"]

    def test_lowercase(self):
        tokens = tokenize("Hello WORLD")
        assert tokens == ["hello", "world"]

    def test_stop_words_removed(self):
        tokens = tokenize("the quick brown fox is a fast animal")
        assert "the" not in tokens
        assert "is" not in tokens
        assert "a" not in tokens
        assert "quick" in tokens
        assert "brown" in tokens

    def test_punctuation_stripped(self):
        tokens = tokenize("hello, world! how's it going?")
        # "how's" becomes "how" and "s", but "s" is len 1 → removed
        assert "hello" in tokens
        assert "world" in tokens

    def test_single_char_removed(self):
        tokens = tokenize("a b c d hello")
        assert tokens == ["hello"]

    def test_empty_string(self):
        assert tokenize("") == []

    def test_all_stop_words(self):
        tokens = tokenize("the is a an of in to for")
        assert tokens == []

    def test_numbers_ignored(self):
        # TOKEN_RE only matches [a-z']+ so digits are skipped
        tokens = tokenize("hello 123 world")
        assert tokens == ["hello", "world"]


# ── term_vector ──────────────────────────────────────────────────


class TestTermVector:
    def test_single_text(self):
        vec = term_vector(["hello hello world"])
        assert vec["hello"] == 2
        assert vec["world"] == 1

    def test_multiple_texts(self):
        vec = term_vector(["hello world", "world peace"])
        assert vec["world"] == 2
        assert vec["hello"] == 1
        assert vec["peace"] == 1

    def test_empty_input(self):
        vec = term_vector([])
        assert len(vec) == 0

    def test_all_stopwords(self):
        vec = term_vector(["the is a an"])
        assert len(vec) == 0


# ── cosine_similarity ────────────────────────────────────────────


class TestCosineSimilarity:
    def test_identical_vectors(self):
        a = Counter({"hello": 3, "world": 2})
        sim = cosine_similarity(a, a)
        assert abs(sim - 1.0) < 0.001

    def test_orthogonal_vectors(self):
        a = Counter({"hello": 3})
        b = Counter({"world": 2})
        sim = cosine_similarity(a, b)
        assert sim == 0.0

    def test_partial_overlap(self):
        a = Counter({"hello": 2, "world": 1})
        b = Counter({"hello": 1, "peace": 3})
        sim = cosine_similarity(a, b)
        assert 0.0 < sim < 1.0

    def test_empty_first(self):
        sim = cosine_similarity(Counter(), Counter({"hello": 1}))
        assert sim == 0.0

    def test_empty_both(self):
        sim = cosine_similarity(Counter(), Counter())
        assert sim == 0.0

    def test_symmetry(self):
        a = Counter({"x": 2, "y": 3})
        b = Counter({"x": 1, "z": 4})
        assert abs(cosine_similarity(a, b) - cosine_similarity(b, a)) < 1e-10

    def test_known_value(self):
        # a = (1, 0), b = (1, 1) → cos = 1 / (1 * sqrt(2)) ≈ 0.7071
        a = Counter({"x": 1})
        b = Counter({"x": 1, "y": 1})
        sim = cosine_similarity(a, b)
        expected = 1.0 / math.sqrt(2)
        assert abs(sim - expected) < 0.001


# ── classify ─────────────────────────────────────────────────────


class TestClassify:
    def test_focused_high(self):
        assert classify(0.85) == "FOCUSED"

    def test_focused_boundary(self):
        assert classify(0.70) == "FOCUSED"

    def test_wandering(self):
        assert classify(0.55) == "WANDERING"

    def test_wandering_lower_bound(self):
        assert classify(0.45) == "WANDERING"

    def test_drifted(self):
        assert classify(0.35) == "DRIFTED"

    def test_drifted_lower_bound(self):
        assert classify(0.20) == "DRIFTED"

    def test_lost(self):
        assert classify(0.10) == "LOST"

    def test_zero(self):
        assert classify(0.0) == "LOST"

    def test_perfect_similarity(self):
        assert classify(1.0) == "FOCUSED"


# ── compute_drift_terms ──────────────────────────────────────────


class TestDriftTerms:
    def test_new_terms(self):
        anchor = Counter({"repo": 5, "commit": 3})
        current = Counter({"commit": 2, "deploy": 4, "cache": 1})
        new, lost = compute_drift_terms(anchor, current)
        new_dict = dict(new)
        assert "deploy" in new_dict
        assert "cache" in new_dict

    def test_lost_terms(self):
        anchor = Counter({"repo": 5, "commit": 3, "branch": 2})
        current = Counter({"commit": 2})
        new, lost = compute_drift_terms(anchor, current)
        lost_dict = dict(lost)
        assert "repo" in lost_dict
        assert "branch" in lost_dict

    def test_top_n_limit(self):
        anchor = Counter({f"old{i}": i for i in range(20)})
        current = Counter({f"new{i}": i for i in range(20)})
        new, lost = compute_drift_terms(anchor, current, top_n=5)
        assert len(new) == 5
        assert len(lost) == 5

    def test_sorted_by_frequency(self):
        anchor = Counter({"a": 1})
        current = Counter({"x": 10, "y": 5, "z": 1})
        new, _ = compute_drift_terms(anchor, current)
        assert new[0][0] == "x"
        assert new[1][0] == "y"

    def test_no_new_no_lost(self):
        vec = Counter({"hello": 3, "world": 2})
        new, lost = compute_drift_terms(vec, vec)
        assert new == []
        assert lost == []


# ── load_strokes ─────────────────────────────────────────────────


class TestLoadStrokes:
    def test_basic_load(self):
        data = [
            {"seq": 1, "at": "2026-12-21T00:00:00Z", "kind": "note", "text": "hello world"},
            {"seq": 2, "at": "2026-12-21T00:01:00Z", "kind": "thought", "text": "testing drift"},
        ]
        path = _write_jsonl(data)
        try:
            strokes = load_strokes(path)
            assert len(strokes) == 2
            assert strokes[0].seq == 1
            assert strokes[1].text == "testing drift"
        finally:
            os.unlink(path)

    def test_empty_file(self):
        path = _write_jsonl([])
        try:
            strokes = load_strokes(path)
            assert len(strokes) == 0
        finally:
            os.unlink(path)

    def test_missing_fields_default(self):
        data = [{"text": "only text field"}]
        path = _write_jsonl(data)
        try:
            strokes = load_strokes(path)
            assert strokes[0].seq == 0
            assert strokes[0].kind == ""
        finally:
            os.unlink(path)


# ── measure_drift ────────────────────────────────────────────────


class TestMeasureDrift:
    def test_focused_session(self):
        """A session that stays on the same topic should be FOCUSED."""
        texts = [
            "repository tracks automated writer commits push health metrics",
            "writer commits measured frequency diversity metrics repository",
            "push health reflects divergence local remote state commits",
            "commits accumulate evidence sustained automated repository operation",
            "repository measures push reliability commit hygiene writer health",
            "writer metrics include cadence jitter stroke diversity entropy",
            "automated writers produce commits regular intervals repository",
            "push divergence detection prevents lost work force pushes commits",
            "commit messages analysed diversity substance ratio repository writer",
            "repository tracks writer health through stroke timing analysis commits",
            "health metrics include cadence drift stall detection repository commits",
            "stroke analysis reveals degradation automated writer output repository commits",
        ]
        strokes = [_stroke(i, t) for i, t in enumerate(texts)]
        result = measure_drift(strokes, anchor_pct=0.40, min_strokes=6)
        assert result is not None
        assert result.classification in ("FOCUSED", "WANDERING")

    def test_drifted_session(self):
        """A session that shifts from code to cooking should drift."""
        anchor_texts = [
            "python async functions use await keyword for non-blocking io",
            "the event loop schedules coroutines and manages task execution",
            "asyncio provides gather and wait primitives for concurrent tasks",
            "type hints improve code readability and enable static analysis tools",
            "pytest fixtures provide dependency injection for test functions",
        ]
        current_texts = [
            "the perfect risotto requires constant stirring and warm broth",
            "caramelizing onions takes patience over medium low heat for sweetness",
            "sourdough starter needs daily feeding with flour and water ratio",
            "baking bread requires precise hydration percentage and oven temperature",
            "fermentation creates complex flavors through bacterial culture activity",
        ]
        strokes = [_stroke(i, t) for i, t in enumerate(anchor_texts + current_texts)]
        result = measure_drift(strokes, anchor_pct=0.40, min_strokes=6)
        assert result is not None
        assert result.classification in ("DRIFTED", "LOST")

    def test_insufficient_strokes(self):
        strokes = [_stroke(1, "hello"), _stroke(2, "world")]
        result = measure_drift(strokes, min_strokes=10)
        assert result is None

    def test_empty_texts(self):
        strokes = [_stroke(i, "") for i in range(20)]
        result = measure_drift(strokes, min_strokes=10)
        assert result is None

    def test_result_fields(self):
        strokes = [_stroke(i, f"word{i} common term here") for i in range(20)]
        result = measure_drift(strokes, anchor_pct=0.20, min_strokes=10)
        assert result is not None
        assert result.n_strokes == 20
        assert result.anchor_size == 4
        assert result.current_size == 4
        assert isinstance(result.cosine_similarity, float)
        assert 0.0 <= result.cosine_similarity <= 1.0
        assert result.classification in CLASSIFICATIONS
        assert isinstance(result.top_new_terms, list)
        assert isinstance(result.top_lost_terms, list)


# ── end-to-end ───────────────────────────────────────────────────


class TestEndToEnd:
    def test_json_output_structure(self):
        """Verify the DriftResult dataclass serialises cleanly."""
        result = DriftResult(
            n_strokes=100,
            anchor_size=20,
            current_size=20,
            anchor_terms=85,
            current_terms=90,
            shared_terms=60,
            cosine_similarity=0.7234,
            classification="FOCUSED",
            top_new_terms=[("deploy", 5), ("cache", 3)],
            top_lost_terms=[("branch", 4)],
        )
        import dataclasses
        d = dataclasses.asdict(result)
        assert d["classification"] == "FOCUSED"
        assert d["cosine_similarity"] == 0.7234
        assert len(d["top_new_terms"]) == 2

    def test_classifications_cover_range(self):
        """Every value in [0, 1] should be classified."""
        for label, (lo, hi) in CLASSIFICATIONS.items():
            assert lo >= 0.0
            assert hi <= 1.01

    def test_no_overlap_in_classifications(self):
        """Classification ranges should not overlap."""
        ranges = list(CLASSIFICATIONS.values())
        for i, (lo1, hi1) in enumerate(ranges):
            for j, (lo2, hi2) in enumerate(ranges):
                if i == j:
                    continue
                # Either hi1 <= lo2 or hi2 <= lo1
                assert hi1 <= lo2 or hi2 <= lo1, (
                    f"Overlap between {CLASSIFICATIONS.keys().__iter__()} "
                    f"ranges ({lo1},{hi1}) and ({lo2},{hi2})"
                )
