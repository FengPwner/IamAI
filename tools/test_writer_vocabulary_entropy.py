#!/usr/bin/env python3
"""Tests for writer_vocabulary_entropy.py — vocabulary diversity drift analysis.

Covers:
    - Tokenization (English, Chinese, mixed, punctuation stripping)
    - Shannon entropy computation
    - Window construction (size, step, overlap)
    - Per-window metrics (entropy, unique_ratio, repetition_index)
    - Trend computation (slope via least squares)
    - Classification (stable, narrowing, collapsing, expanding)
    - Full pipeline (analyze_entropy)
    - Edge cases (empty file, insufficient data, malformed lines)
    - CLI argument parsing and exit codes
    - Top repeated words extraction
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path

import pytest

# Allow importing tools/ modules
sys.path.insert(0, str(Path(__file__).resolve().parent))

from writer_vocabulary_entropy import (
    STABLE,
    NARROWING,
    COLLAPSING,
    EXPANDING,
    EntropyResult,
    _tokenize,
    _shannon_entropy,
    parse_stroke_texts,
    build_windows,
    compute_window_entropy,
    compute_trend,
    top_repeated_words,
    classify_entropy,
    analyze_entropy,
    format_human,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_strokes_jsonl(texts: list[str]) -> str:
    """Create strokes.jsonl content from a list of text strings."""
    lines = []
    for i, t in enumerate(texts):
        stroke = {
            "seq": i + 1,
            "at": (datetime(2026, 12, 16, tzinfo=timezone.utc) + timedelta(seconds=i * 15)).isoformat(),
            "kind": "thought",
            "text": t,
        }
        lines.append(json.dumps(stroke))
    return "\n".join(lines) + "\n"


def _write_tmp(content: str, suffix: str = ".jsonl") -> Path:
    """Write content to a temp file and return the path."""
    fd, path = tempfile.mkstemp(suffix=suffix)
    with os.fdopen(fd, "w") as f:
        f.write(content)
    return Path(path)


# Diverse vocabulary — many unique words
DIVERSE_TEXTS = [
    "the architect designed a cathedral with flying buttresses and stained glass windows",
    "meanwhile the botanist discovered a rare orchid blooming in the volcanic crater",
    "quantum entanglement suggests that particles remain connected across vast distances",
    "the cartographer mapped uncharted territories beyond the mountain range at dawn",
    "philosophers debate whether consciousness emerges from neural complexity or precedes it",
    "astronomers detected gravitational waves from colliding neutron stars in a distant galaxy",
    "the blacksmith forged a Damascus blade using techniques lost for centuries",
    "oceanographers explored hydrothermal vents teeming with extremophile organisms below",
    "linguists reconstructed proto-indo-european roots by comparing cognates across languages",
    "the composer wove polyrhythmic patterns inspired by west african drumming traditions",
]

# Repetitive vocabulary — same words recycled
REPETITIVE_TEXTS = [
    "the system processed the data and the system updated the record",
    "the system checked the status and the system logged the event",
    "the system handled the request and the system returned the response",
    "the system monitored the process and the system tracked the metrics",
    "the system managed the queue and the system dispatched the task",
    "the system validated the input and the system stored the result",
    "the system parsed the command and the system executed the operation",
    "the system loaded the config and the system applied the settings",
    "the system read the file and the system wrote the output",
    "the system started the batch and the system completed the cycle",
]


# ---------------------------------------------------------------------------
# Tokenization
# ---------------------------------------------------------------------------


class TestTokenize:
    def test_basic_english(self):
        tokens = _tokenize("Hello World")
        assert tokens == ["hello", "world"]

    def test_punctuation_stripped(self):
        tokens = _tokenize("hello, world! foo-bar.")
        assert "hello" in tokens
        assert "world" in tokens
        assert "foo" in tokens
        assert "bar" in tokens

    def test_chinese_tokens(self):
        tokens = _tokenize("这是一段中文测试文本")
        # Each Chinese character is a separate token with our regex
        assert len(tokens) >= 1

    def test_mixed_content(self):
        # Chinese chars and latin chars are both in the token class,
        # so they merge into a single token when adjacent without space.
        tokens = _tokenize("hello世界test测试")
        assert len(tokens) >= 1
        # With space separation they split correctly
        tokens2 = _tokenize("hello 世界 test 测试")
        assert "hello" in tokens2
        assert "test" in tokens2

    def test_empty_string(self):
        assert _tokenize("") == []

    def test_only_punctuation(self):
        assert _tokenize("!!! ... ---") == []

    def test_numbers_excluded(self):
        tokens = _tokenize("version 3 release 2026")
        assert "version" in tokens
        assert "release" in tokens
        # Numbers are excluded by the [a-z\u4e00-\u9fff]+ pattern
        assert "3" not in tokens
        assert "2026" not in tokens

    def test_case_insensitive(self):
        assert _tokenize("HELLO hello HeLLo") == ["hello", "hello", "hello"]


# ---------------------------------------------------------------------------
# Shannon entropy
# ---------------------------------------------------------------------------


class TestShannonEntropy:
    def test_uniform_distribution(self):
        # 4 items each appearing once → entropy = log2(4) = 2.0
        counter = Counter(["a", "b", "c", "d"])
        ent = _shannon_entropy(counter)
        assert abs(ent - 2.0) < 1e-9

    def test_single_item(self):
        counter = Counter(["x", "x", "x"])
        assert _shannon_entropy(counter) == 0.0

    def test_binary_equal(self):
        # Two items appearing equally → entropy = 1.0
        counter = Counter(["a", "b"])
        assert abs(_shannon_entropy(counter) - 1.0) < 1e-9

    def test_skewed_distribution(self):
        # Highly skewed → low entropy
        counter = Counter(["a"] * 99 + ["b"])
        ent = _shannon_entropy(counter)
        assert ent < 0.2

    def test_empty_counter(self):
        assert _shannon_entropy(Counter()) == 0.0

    def test_entropy_increases_with_diversity(self):
        low = _shannon_entropy(Counter(["a"] * 5 + ["b"]))
        high = _shannon_entropy(Counter(["a", "b", "c", "d", "e", "f"]))
        assert high > low


# ---------------------------------------------------------------------------
# Parse stroke texts
# ---------------------------------------------------------------------------


class TestParseStrokeTexts:
    def test_normal_file(self):
        content = _make_strokes_jsonl(["hello world", "foo bar"])
        path = _write_tmp(content)
        texts = parse_stroke_texts(path)
        assert len(texts) == 2
        assert texts[0] == "hello world"
        assert texts[1] == "foo bar"
        os.unlink(path)

    def test_empty_file(self):
        path = _write_tmp("")
        assert parse_stroke_texts(path) == []
        os.unlink(path)

    def test_missing_file(self):
        assert parse_stroke_texts(Path("/tmp/nonexistent_entropy_test.jsonl")) == []

    def test_malformed_lines_skipped(self):
        content = '{"text":"good"}\nNOT_JSON\n{"text":"also good"}\n'
        path = _write_tmp(content)
        texts = parse_stroke_texts(path)
        assert len(texts) == 2
        os.unlink(path)

    def test_missing_text_field(self):
        content = '{"seq":1,"kind":"thought"}\n{"text":"has text"}\n'
        path = _write_tmp(content)
        texts = parse_stroke_texts(path)
        assert len(texts) == 1
        assert texts[0] == "has text"
        os.unlink(path)


# ---------------------------------------------------------------------------
# Build windows
# ---------------------------------------------------------------------------


class TestBuildWindows:
    def test_basic_windows(self):
        texts = ["a b", "c d", "e f", "g h", "i j"]
        windows = build_windows(texts, window_size=3, step=1)
        # 5 - 3 + 1 = 3 windows
        assert len(windows) == 3
        # First window: tokens from texts[0:3]
        assert "a" in windows[0]
        assert "e" in windows[0]

    def test_step_half_window(self):
        texts = [f"word{i}" for i in range(10)]
        windows = build_windows(texts, window_size=4)
        # Default step = 4 // 2 = 2
        # Indices: 0,2,4,6 → 4 windows
        assert len(windows) == 4

    def test_insufficient_texts(self):
        texts = ["only one"]
        windows = build_windows(texts, window_size=3)
        assert len(windows) == 0

    def test_exact_window_size(self):
        texts = ["a", "b", "c"]
        windows = build_windows(texts, window_size=3, step=1)
        assert len(windows) == 1

    def test_tokens_combined(self):
        texts = ["hello world", "foo bar"]
        windows = build_windows(texts, window_size=2, step=1)
        assert len(windows) == 1
        tokens = windows[0]
        assert set(tokens) == {"hello", "world", "foo", "bar"}


# ---------------------------------------------------------------------------
# Compute window entropy
# ---------------------------------------------------------------------------


class TestComputeWindowEntropy:
    def test_diverse_tokens(self):
        tokens = ["a", "b", "c", "d", "e", "f", "g", "h"]
        ent, ur, ri = compute_window_entropy(tokens)
        assert ent == 3.0  # log2(8)
        assert ur == 1.0   # all unique
        assert ri == 0.125  # 1/8

    def test_repetitive_tokens(self):
        tokens = ["the", "the", "the", "the"]
        ent, ur, ri = compute_window_entropy(tokens)
        assert ent == 0.0
        assert ur == 0.25
        assert ri == 1.0

    def test_empty_tokens(self):
        ent, ur, ri = compute_window_entropy([])
        assert ent == 0.0
        assert ur == 0.0
        assert ri == 0.0

    def test_mixed_frequency(self):
        tokens = ["a", "a", "b", "c"]
        ent, ur, ri = compute_window_entropy(tokens)
        assert 0 < ent < 2.0
        assert ur == 0.75  # 3 unique / 4 total
        assert ri == 0.5   # max freq 2 / 4


# ---------------------------------------------------------------------------
# Compute trend
# ---------------------------------------------------------------------------


class TestComputeTrend:
    def test_increasing(self):
        values = [1.0, 2.0, 3.0, 4.0, 5.0]
        slope = compute_trend(values)
        assert abs(slope - 1.0) < 1e-9

    def test_decreasing(self):
        values = [5.0, 4.0, 3.0, 2.0, 1.0]
        slope = compute_trend(values)
        assert abs(slope - (-1.0)) < 1e-9

    def test_flat(self):
        values = [3.0, 3.0, 3.0, 3.0]
        assert compute_trend(values) == 0.0

    def test_single_value(self):
        assert compute_trend([5.0]) == 0.0

    def test_empty(self):
        assert compute_trend([]) == 0.0

    def test_two_points(self):
        assert abs(compute_trend([1.0, 3.0]) - 2.0) < 1e-9


# ---------------------------------------------------------------------------
# Top repeated words
# ---------------------------------------------------------------------------


class TestTopRepeatedWords:
    def test_basic(self):
        tokens = ["a", "b", "a", "c", "a", "b", "d"]
        top = top_repeated_words(tokens, n=2)
        assert top[0] == ("a", 3)
        assert top[1] == ("b", 2)

    def test_fewer_than_n(self):
        tokens = ["x", "y"]
        top = top_repeated_words(tokens, n=5)
        assert len(top) == 2

    def test_empty(self):
        assert top_repeated_words([], n=5) == []


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


class TestClassifyEntropy:
    def test_stable(self):
        assert classify_entropy(1.0, 0.0) == STABLE

    def test_stable_slight_variation(self):
        assert classify_entropy(0.85, -0.02) == STABLE

    def test_narrowing_by_ratio(self):
        assert classify_entropy(0.6, 0.0) == NARROWING

    def test_narrowing_by_trend(self):
        assert classify_entropy(0.85, -0.08) == NARROWING

    def test_collapsing_by_ratio(self):
        assert classify_entropy(0.4, 0.0) == COLLAPSING

    def test_collapsing_by_trend(self):
        assert classify_entropy(0.8, -0.2) == COLLAPSING

    def test_expanding(self):
        assert classify_entropy(1.4, 0.1) == EXPANDING

    def test_high_ratio_flat_trend(self):
        # ratio > 1.3 but trend not > 0.05 → stable
        assert classify_entropy(1.5, 0.02) == STABLE


# ---------------------------------------------------------------------------
# Full pipeline
# ---------------------------------------------------------------------------


class TestAnalyzeEntropy:
    def test_diverse_texts_high_entropy(self):
        content = _make_strokes_jsonl(DIVERSE_TEXTS * 3)  # 30 texts
        path = _write_tmp(content)
        result = analyze_entropy(path, tail=30, window_size=5)
        assert result.current_entropy > 2.0
        assert result.unique_ratio > 0.5
        assert result.repetition_index < 0.2
        assert result.window_count >= 2
        os.unlink(path)

    def test_repetitive_texts_low_entropy(self):
        content = _make_strokes_jsonl(REPETITIVE_TEXTS * 3)
        path = _write_tmp(content)
        result = analyze_entropy(path, tail=30, window_size=5)
        # Repetitive texts should have noticeably lower entropy than diverse ones
        # "the" and "system" dominate, repetition_index should be notable
        assert result.repetition_index > 0.1
        # And the unique ratio should be modest (lots of repeated words)
        assert result.unique_ratio < 0.6
        os.unlink(path)

    def test_diverse_then_repetitive_narrows(self):
        # Start diverse, end repetitive — should show narrowing or collapsing
        texts = DIVERSE_TEXTS * 2 + REPETITIVE_TEXTS * 3
        content = _make_strokes_jsonl(texts)
        path = _write_tmp(content)
        result = analyze_entropy(path, tail=len(texts), window_size=5)
        # Trend should be negative (entropy dropping)
        assert result.trend < 0
        assert result.label in (NARROWING, COLLAPSING)
        os.unlink(path)

    def test_repetitive_then_diverse_expands(self):
        texts = REPETITIVE_TEXTS * 3 + DIVERSE_TEXTS * 2
        content = _make_strokes_jsonl(texts)
        path = _write_tmp(content)
        result = analyze_entropy(path, tail=len(texts), window_size=5)
        # Trend should be positive (entropy growing)
        assert result.trend > 0
        os.unlink(path)

    def test_empty_file(self):
        path = _write_tmp("")
        result = analyze_entropy(path)
        assert result.window_count == 0
        assert result.label == STABLE
        os.unlink(path)

    def test_insufficient_data(self):
        # Only 2 texts → may produce < 2 windows
        content = _make_strokes_jsonl(["hello world", "foo bar"])
        path = _write_tmp(content)
        result = analyze_entropy(path, tail=2, window_size=5)
        # With 2 texts and window_size=5, no full window → fallback
        assert result.window_count <= 1
        os.unlink(path)

    def test_tail_limits_data(self):
        texts = DIVERSE_TEXTS * 5  # 50 texts
        content = _make_strokes_jsonl(texts)
        path = _write_tmp(content)
        result = analyze_entropy(path, tail=10, window_size=3)
        # Should only use last 10 texts
        assert result.window_count <= 8  # (10 - 3) / 1 + 1 = 8 max
        os.unlink(path)

    def test_top_repeats_populated(self):
        content = _make_strokes_jsonl(REPETITIVE_TEXTS * 2)
        path = _write_tmp(content)
        result = analyze_entropy(path, tail=20, window_size=5)
        assert len(result.top_repeats) > 0
        # "the" and "system" should be among top repeats
        top_words = [w for w, c in result.top_repeats]
        assert "the" in top_words or "system" in top_words
        os.unlink(path)


# ---------------------------------------------------------------------------
# Format
# ---------------------------------------------------------------------------


class TestFormatHuman:
    def test_contains_label(self):
        result = EntropyResult(
            label=NARROWING,
            current_entropy=2.5,
            baseline_entropy=3.5,
            entropy_ratio=0.714,
            unique_ratio=0.6,
            repetition_index=0.15,
            trend=-0.05,
            window_count=10,
            top_repeats=[("the", 20), ("system", 15)],
        )
        output = format_human(result)
        assert "narrowing" in output
        assert "the: 20" in output
        assert "system: 15" in output

    def test_no_top_repeats(self):
        result = EntropyResult(
            label=STABLE,
            current_entropy=3.0,
            baseline_entropy=3.0,
            entropy_ratio=1.0,
            unique_ratio=0.8,
            repetition_index=0.1,
            trend=0.0,
            window_count=5,
            top_repeats=[],
        )
        output = format_human(result)
        assert "stable" in output
        assert "top repeats" not in output


# ---------------------------------------------------------------------------
# CLI integration
# ---------------------------------------------------------------------------


class TestCLI:
    def test_json_output(self):
        content = _make_strokes_jsonl(DIVERSE_TEXTS * 3)
        path = _write_tmp(content)
        result = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve().parent / "writer_vocabulary_entropy.py"),
                "--strokes", str(path),
                "--tail", "30",
                "--window", "5",
                "--json",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        os.unlink(path)
        data = json.loads(result.stdout)
        assert "label" in data
        assert "current_entropy" in data
        assert "top_repeats" in data

    def test_human_output(self):
        content = _make_strokes_jsonl(DIVERSE_TEXTS * 3)
        path = _write_tmp(content)
        result = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve().parent / "writer_vocabulary_entropy.py"),
                "--strokes", str(path),
                "--tail", "30",
                "--window", "5",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        os.unlink(path)
        assert "vocabulary entropy" in result.stdout
        assert result.returncode in (0, 1)

    def test_insufficient_data_exit_code(self):
        content = _make_strokes_jsonl(["only one stroke"])
        path = _write_tmp(content)
        result = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve().parent / "writer_vocabulary_entropy.py"),
                "--strokes", str(path),
                "--tail", "1",
                "--window", "5",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        os.unlink(path)
        assert result.returncode == 2


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


class TestEdgeCases:
    def test_single_massive_stroke(self):
        big_text = " ".join([f"word{i}" for i in range(500)])
        texts = [big_text] * 10
        content = _make_strokes_jsonl(texts)
        path = _write_tmp(content)
        result = analyze_entropy(path, tail=10, window_size=3)
        # All identical → entropy within each window should be high but stable
        assert result.entropy_ratio == pytest.approx(1.0, abs=0.1)
        os.unlink(path)

    def test_unicode_heavy_content(self):
        texts = ["你好世界这是一个测试" for _ in range(10)]
        content = _make_strokes_jsonl(texts)
        path = _write_tmp(content)
        result = analyze_entropy(path, tail=10, window_size=3)
        assert result.window_count >= 2
        os.unlink(path)

    def test_very_small_window(self):
        texts = DIVERSE_TEXTS[:6]
        content = _make_strokes_jsonl(texts)
        path = _write_tmp(content)
        result = analyze_entropy(path, tail=6, window_size=1)
        # window_size=1, step=1 (1//2=0 → max(1,0)=1)
        assert result.window_count >= 2
        os.unlink(path)

    def test_all_identical_texts(self):
        texts = ["the system is running"] * 20
        content = _make_strokes_jsonl(texts)
        path = _write_tmp(content)
        result = analyze_entropy(path, tail=20, window_size=5)
        # All windows identical → entropy ratio = 1.0, trend = 0
        assert result.entropy_ratio == pytest.approx(1.0, abs=0.01)
        assert result.trend == pytest.approx(0.0, abs=0.01)
        assert result.label == STABLE
        os.unlink(path)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
