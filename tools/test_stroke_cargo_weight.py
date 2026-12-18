#!/usr/bin/env python3
"""Tests for stroke_cargo_weight.py — cargo weight auditor.

Covers:
  - Tokenisation and skeleton extraction
  - Novelty / variation / density scoring
  - Composite scoring and classification
  - Audit report generation (empty, single, many strokes)
  - Edge cases (blank text, numbers-only, all filler)
  - End-to-end audit with synthetic stroke sequences
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.stroke_cargo_weight import (
    tokenize,
    skeleton,
    content_words,
    compute_novelty,
    compute_variation,
    compute_density,
    classify,
    audit,
    load_strokes,
    CargoScore,
    AuditReport,
    HEAVY,
    MEDIUM,
    BALLAST,
    HEAVY_THRESHOLD,
    BALLAST_THRESHOLD,
    FUNCTION_WORDS,
)


# ---------------------------------------------------------------------------
# Tokenisation helpers
# ---------------------------------------------------------------------------


class TestTokenize:

    def test_basic(self):
        assert tokenize("Hello World") == ["hello", "world"]

    def test_strips_punctuation(self):
        assert tokenize("it's a test, really.") == ["it's", "a", "test", "really"]

    def test_drops_number_only(self):
        assert tokenize("there are 42 cats") == ["there", "are", "cats"]

    def test_empty(self):
        assert tokenize("") == []
        assert tokenize("123 456") == []

    def test_unicode_ignored(self):
        # only ASCII [a-z']+ matched; non-ASCII splits tokens
        assert tokenize("café résumé") == ["caf", "r", "sum"]


class TestSkeleton:

    def test_replaces_numbers(self):
        assert skeleton("commit 1632: pushed") == "commit #: pushed"

    def test_floats(self):
        assert skeleton("ratio 0.75 now") == "ratio # now"

    def test_no_numbers(self):
        assert skeleton("hello world") == "hello world"

    def test_strips_whitespace(self):
        assert skeleton("  spaced  ") == "spaced"


class TestContentWords:

    def test_filters_function_words(self):
        tokens = ["the", "quick", "brown", "fox", "is", "a", "fast", "animal"]
        cw = content_words(tokens)
        assert "the" not in cw
        assert "is" not in cw
        assert "quick" in cw
        assert "brown" in cw

    def test_drops_single_char(self):
        assert content_words(["i", "a", "go"]) == ["go"]

    def test_empty(self):
        assert content_words([]) == []


# ---------------------------------------------------------------------------
# Scoring components
# ---------------------------------------------------------------------------


class TestComputeNovelty:

    def test_no_recent(self):
        assert compute_novelty(["hello", "world"], []) == 1.0

    def test_all_seen(self):
        recent = [{"hello", "world"}]
        assert compute_novelty(["hello", "world"], recent) == 0.0

    def test_half_novel(self):
        recent = [{"hello"}]
        assert compute_novelty(["hello", "world"], recent) == 0.5

    def test_empty_tokens(self):
        assert compute_novelty([], [{"hello"}]) == 0.0

    def test_multiple_recent_windows(self):
        recent = [{"alpha"}, {"beta"}, {"gamma"}]
        tokens = ["alpha", "delta"]
        # alpha is in recent union, delta is not → 0.5
        assert compute_novelty(tokens, recent) == 0.5


class TestComputeVariation:

    def test_no_recent(self):
        assert compute_variation("hello", []) == 1.0

    def test_all_same(self):
        skels = ["hello"] * 5
        assert compute_variation("hello", skels) == 0.0

    def test_all_different(self):
        skels = ["foo", "bar", "baz"]
        assert compute_variation("hello", skels) == 1.0

    def test_partial_match(self):
        skels = ["hello", "world", "hello"]
        # 2 out of 3 match → 1 - 2/3 = 0.333...
        result = compute_variation("hello", skels)
        assert abs(result - (1 - 2 / 3)) < 0.001


class TestComputeDensity:

    def test_all_content(self):
        # "quick" "brown" "fox" are all content words (not in FUNCTION_WORDS)
        assert compute_density(["quick", "brown", "fox"]) == 1.0

    def test_all_function(self):
        tokens = list(FUNCTION_WORDS)[:5]
        assert compute_density(tokens) == 0.0

    def test_mixed(self):
        tokens = ["the", "quick", "brown", "is", "fox"]
        cw = content_words(tokens)
        expected = len(cw) / len(tokens)
        assert compute_density(tokens) == expected

    def test_empty(self):
        assert compute_density([]) == 0.0


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


class TestClassify:

    def test_heavy(self):
        assert classify(0.6) == HEAVY
        assert classify(0.9) == HEAVY
        assert classify(1.0) == HEAVY

    def test_medium(self):
        assert classify(0.3) == MEDIUM
        assert classify(0.5) == MEDIUM
        assert classify(0.59) == MEDIUM

    def test_ballast(self):
        assert classify(0.0) == BALLAST
        assert classify(0.1) == BALLAST
        assert classify(0.29) == BALLAST


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------


def _make_stroke(seq: int, text: str) -> dict:
    return {"seq": seq, "text": text, "kind": "thought", "at": "2026-12-18T00:00:00+00:00"}


class TestAudit:

    def test_empty_strokes(self):
        report = audit([])
        assert report.total_strokes == 0
        assert report.analysed == 0
        assert report.verdict == "healthy"

    def test_single_stroke(self):
        strokes = [_make_stroke(1, "novel insight about distributed systems")]
        report = audit(strokes)
        assert report.analysed == 1
        assert report.total_strokes == 1
        # First stroke has no recent window → novelty=1, variation=1
        score = report.scores[0]
        assert score.novelty == 1.0
        assert score.variation == 1.0

    def test_repeating_strokes_are_ballast(self):
        # Same text repeated 10 times → low novelty, low variation
        text = "a repo that only accumulates is a landfill with a README"
        strokes = [_make_stroke(i, text) for i in range(10)]
        report = audit(strokes, window=5)
        # After the first few, most should be ballast
        ballast_scores = [s for s in report.scores if s.classification == BALLAST]
        assert len(ballast_scores) >= 5
        assert report.ballast_ratio > 0.4

    def test_diverse_strokes_are_heavy(self):
        texts = [
            "the garbage collector runs at midnight",
            "distributed consensus requires quorum intersection",
            "photons carry information at light speed",
            "market makers provide liquidity to thin order books",
            "neural networks learn hierarchical representations",
        ]
        strokes = [_make_stroke(i, t) for i, t in enumerate(texts)]
        report = audit(strokes, window=3)
        heavy_scores = [s for s in report.scores if s.classification == HEAVY]
        assert len(heavy_scores) >= 3

    def test_tail_limits_analysis(self):
        strokes = [_make_stroke(i, f"stroke number {i} with unique text") for i in range(100)]
        report = audit(strokes, tail=10)
        assert report.analysed == 10
        assert report.total_strokes == 100

    def test_window_lookback(self):
        # First 5: filler, next 5: novel content
        filler = "the quick brown fox is a very fast animal indeed"
        novel_texts = [
            "distributed hash tables use consistent hashing",
            "byzantine fault tolerance requires three f plus one nodes",
            "monotonic clocks prevent time travel in distributed systems",
            "log structured merge trees amortise write cost",
            "raft consensus elects leaders via randomised timeouts",
        ]
        strokes = [_make_stroke(i, filler) for i in range(5)]
        strokes += [_make_stroke(5 + i, t) for i, t in enumerate(novel_texts)]
        report = audit(strokes, window=5)
        # Last 5 should have better novelty than first 5
        last_5 = report.scores[-5:]
        first_5 = report.scores[:5]
        avg_last = sum(s.composite for s in last_5) / 5
        avg_first = sum(s.composite for s in first_5) / 5
        assert avg_last > avg_first

    def test_verdict_overloaded(self):
        # >50% ballast → overloaded
        text = "an append-only log forces you to be wrong in public"
        strokes = [_make_stroke(i, text) for i in range(20)]
        report = audit(strokes, window=5)
        assert report.verdict == "overloaded"

    def test_verdict_healthy(self):
        texts = [
            "garbage collection pauses affect tail latency",
            "bloom filters trade false positives for space efficiency",
            "skip lists provide logarithmic search with simple implementation",
            "write ahead logs ensure durability before acknowledgement",
            "circuit breakers prevent cascading failures in microservices",
            "event sourcing captures intent not just state",
            "backpressure signals flow upstream in reactive systems",
            "idempotency keys make retries safe in distributed APIs",
        ]
        strokes = [_make_stroke(i, t) for i, t in enumerate(texts)]
        report = audit(strokes, window=3)
        assert report.verdict in ("healthy", "mixed")

    def test_composite_range(self):
        strokes = [_make_stroke(i, f"text {i}") for i in range(10)]
        report = audit(strokes)
        for s in report.scores:
            assert 0.0 <= s.composite <= 1.0

    def test_report_fields_populated(self):
        strokes = [_make_stroke(i, f"unique sentence number {i} about topic x") for i in range(5)]
        report = audit(strokes)
        assert report.total_strokes == 5
        assert report.analysed == 5
        assert report.heavy_count + report.medium_count + report.ballast_count == 5
        assert 0.0 <= report.mean_composite <= 1.0
        assert 0.0 <= report.ballast_ratio <= 1.0
        assert report.verdict in ("healthy", "mixed", "overloaded")


# ---------------------------------------------------------------------------
# load_strokes with temp file
# ---------------------------------------------------------------------------


class TestLoadStrokes:

    def test_load_valid(self, tmp_path):
        f = tmp_path / "strokes.jsonl"
        f.write_text(
            json.dumps({"seq": 1, "text": "hello"}) + "\n"
            + json.dumps({"seq": 2, "text": "world"}) + "\n",
            encoding="utf-8",
        )
        strokes = load_strokes(f)
        assert len(strokes) == 2
        assert strokes[0]["seq"] == 1

    def test_load_skips_bad_json(self, tmp_path):
        f = tmp_path / "strokes.jsonl"
        f.write_text(
            json.dumps({"seq": 1, "text": "ok"}) + "\n"
            + "NOT JSON\n"
            + json.dumps({"seq": 3, "text": "also ok"}) + "\n",
            encoding="utf-8",
        )
        strokes = load_strokes(f)
        assert len(strokes) == 2

    def test_load_missing_file(self, tmp_path):
        strokes = load_strokes(tmp_path / "nonexistent.jsonl")
        assert strokes == []

    def test_load_empty_file(self, tmp_path):
        f = tmp_path / "strokes.jsonl"
        f.write_text("", encoding="utf-8")
        assert load_strokes(f) == []


# ---------------------------------------------------------------------------
# Integration: audit on synthetic writer loop
# ---------------------------------------------------------------------------


class TestAuditIntegration:

    def test_mixed_cargo_stream(self):
        """Simulate a realistic writer: some novel, some repetitive."""
        strokes = []
        # 5 diverse strokes
        diverse = [
            "the scheduler picks the oldest ready task first",
            "compacting collectors reduce fragmentation over time",
            "read committed isolation allows phantom reads",
            "exponential backoff with jitter avoids thundering herds",
            "eventual consistency trades latency for availability",
        ]
        for i, t in enumerate(diverse):
            strokes.append(_make_stroke(i, t))

        # 5 repetitive (only numbers change)
        for i in range(5):
            strokes.append(_make_stroke(5 + i, f"measured now: {7000 + i} lines across {2800 + i} tracked files"))

        report = audit(strokes, window=5)
        assert report.analysed == 10
        # Repetitive ones should score lower
        diverse_avg = sum(s.composite for s in report.scores[:5]) / 5
        repeat_avg = sum(s.composite for s in report.scores[5:]) / 5
        assert diverse_avg > repeat_avg

    def test_numbers_only_variation(self):
        """Strokes that are structurally identical except for numbers."""
        strokes = [
            _make_stroke(i, f"commit {1600 + i}: the count of times this repo was pushed")
            for i in range(10)
        ]
        report = audit(strokes, window=5)
        # Skeleton is identical → low variation for later strokes
        later = report.scores[5:]
        for s in later:
            assert s.variation < 0.5

    def test_audit_report_is_dataclass(self):
        strokes = [_make_stroke(1, "test")]
        report = audit(strokes)
        # Should be convertible to dict via asdict
        from dataclasses import asdict
        d = asdict(report)
        assert "total_strokes" in d
        assert "scores" in d
