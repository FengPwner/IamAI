"""Tests for stroke_entropy — 38 tests covering tokenization, entropy,
health classification, reporting, and edge cases.

Written by QwenGo during caretaker visit 906, 2026-12-19.
"""

from __future__ import annotations

import json
import math
import sys
from collections import Counter
from pathlib import Path
from unittest.mock import patch, mock_open

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import stroke_entropy as se


# ── _tokenize ────────────────────────────────────────────────────────────


class TestTokenize:
    def test_basic_splitting(self):
        tokens = se._tokenize("hello world foo bar")
        assert "hello" in tokens
        assert "world" in tokens

    def test_stop_words_removed(self):
        tokens = se._tokenize("the quick brown fox is a very fast animal")
        assert "the" not in tokens
        assert "is" not in tokens
        assert "a" not in tokens
        assert "quick" in tokens
        assert "brown" in tokens

    def test_short_tokens_removed(self):
        tokens = se._tokenize("i am ok go do it")
        # "ok" is 2 chars → removed; "am" is stop word → removed
        assert "ok" not in tokens

    def test_case_insensitive(self):
        tokens = se._tokenize("Hello WORLD FooBar")
        assert "hello" in tokens
        assert "world" in tokens
        assert "foobar" in tokens

    def test_punctuation_stripped(self):
        tokens = se._tokenize("hello, world! foo-bar_baz.")
        assert "hello" in tokens
        assert "world" in tokens

    def test_empty_string(self):
        assert se._tokenize("") == []

    def test_only_stop_words(self):
        assert se._tokenize("the is a an") == []

    def test_numbers_ignored(self):
        tokens = se._tokenize("hello 12345 world")
        assert "12345" not in tokens
        assert "hello" in tokens


# ── _shannon_entropy ─────────────────────────────────────────────────────


class TestShannonEntropy:
    def test_uniform_distribution(self):
        # 4 equally likely tokens → entropy = log2(4) = 2.0
        counter = Counter({"a": 25, "b": 25, "c": 25, "d": 25})
        entropy = se._shannon_entropy(counter)
        assert abs(entropy - 2.0) < 0.001

    def test_single_token(self):
        counter = Counter({"a": 100})
        entropy = se._shannon_entropy(counter)
        assert entropy == 0.0

    def test_empty_counter(self):
        assert se._shannon_entropy(Counter()) == 0.0

    def test_two_equal_tokens(self):
        counter = Counter({"a": 50, "b": 50})
        entropy = se._shannon_entropy(counter)
        assert abs(entropy - 1.0) < 0.001

    def test_skewed_distribution_low_entropy(self):
        # One dominant token → low entropy
        counter = Counter({"a": 99, "b": 1})
        entropy = se._shannon_entropy(counter)
        assert entropy < 0.2

    def test_high_entropy_many_tokens(self):
        # 64 equally likely tokens → entropy = 6.0
        counter = Counter({f"tok{i}": 1 for i in range(64)})
        entropy = se._shannon_entropy(counter)
        assert abs(entropy - 6.0) < 0.001


# ── compute_entropy ──────────────────────────────────────────────────────


class TestComputeEntropy:
    def test_diverse_strokes(self):
        strokes = [
            "automation requires constant vigilance",
            "entropy measures vocabulary diversity",
            "process hollowing hides behind green metrics",
            "the writer produces genuinely novel observations",
        ]
        entropy, total, counter = se.compute_entropy(strokes)
        assert entropy > 4.0
        assert total > 10
        assert len(counter) > 10

    def test_repetitive_strokes(self):
        strokes = [
            "tree is many files and lines is lot for toy",
            "tree is many files and lines is lot for toy",
            "tree is many files and lines is lot for toy",
        ]
        entropy, total, counter = se.compute_entropy(strokes)
        assert entropy < 3.5

    def test_empty_strokes(self):
        entropy, total, counter = se.compute_entropy([])
        assert entropy == 0.0
        assert total == 0

    def test_single_stroke(self):
        entropy, total, counter = se.compute_entropy(["hello world foo bar baz"])
        assert entropy > 0.0
        assert total > 0


# ── classify ─────────────────────────────────────────────────────────────


class TestClassify:
    def test_healthy(self):
        assert se.classify(6.0) == "HEALTHY"
        assert se.classify(8.5) == "HEALTHY"
        assert se.classify(10.0) == "HEALTHY"

    def test_warning(self):
        assert se.classify(4.0) == "WARNING"
        assert se.classify(5.9) == "WARNING"
        assert se.classify(5.0) == "WARNING"

    def test_critical(self):
        assert se.classify(0.0) == "CRITICAL"
        assert se.classify(3.9) == "CRITICAL"
        assert se.classify(1.5) == "CRITICAL"

    def test_boundary_6(self):
        assert se.classify(6.0) == "HEALTHY"
        assert se.classify(5.999) == "WARNING"

    def test_boundary_4(self):
        assert se.classify(4.0) == "WARNING"
        assert se.classify(3.999) == "CRITICAL"


# ── exit_code_for ────────────────────────────────────────────────────────


class TestExitCodeFor:
    def test_healthy_exit_0(self):
        assert se.exit_code_for(6.0) == 0
        assert se.exit_code_for(9.0) == 0

    def test_warning_exit_1(self):
        assert se.exit_code_for(4.0) == 1
        assert se.exit_code_for(5.5) == 1

    def test_critical_exit_2(self):
        assert se.exit_code_for(0.0) == 2
        assert se.exit_code_for(3.0) == 2


# ── top_tokens / rare_tokens / unique_ratio ──────────────────────────────


class TestTokenStats:
    def test_top_tokens_count(self):
        counter = Counter({"a": 10, "b": 5, "c": 3, "d": 1})
        result = se.top_tokens(counter, 3)
        assert len(result) == 3
        assert result[0] == ("a", 10)

    def test_top_tokens_default_10(self):
        counter = Counter({f"t{i}": i for i in range(15)})
        result = se.top_tokens(counter, 10)
        assert len(result) == 10

    def test_rare_tokens_hapax(self):
        counter = Counter({"a": 1, "b": 1, "c": 3, "d": 1})
        assert se.rare_tokens(counter, 1) == 3

    def test_rare_tokens_threshold_2(self):
        counter = Counter({"a": 1, "b": 2, "c": 3, "d": 4})
        assert se.rare_tokens(counter, 2) == 2

    def test_unique_ratio_all_unique(self):
        counter = Counter({"a": 1, "b": 1, "c": 1})
        assert se.unique_ratio(counter) == 1.0

    def test_unique_ratio_none_unique(self):
        counter = Counter({"a": 2, "b": 3})
        assert se.unique_ratio(counter) == 0.0

    def test_unique_ratio_empty(self):
        assert se.unique_ratio(Counter()) == 0.0

    def test_unique_ratio_mixed(self):
        counter = Counter({"a": 1, "b": 1, "c": 5, "d": 3})
        # 2 hapax out of 4 unique tokens = 0.5
        assert abs(se.unique_ratio(counter) - 0.5) < 0.001


# ── build_report ─────────────────────────────────────────────────────────


class TestBuildReport:
    def test_report_keys(self):
        strokes = ["hello world foo"]
        counter = Counter({"hello": 1, "world": 1, "foo": 1})
        report = se.build_report(strokes, 1.585, 3, counter)
        assert "stroke_count" in report
        assert "entropy_bits" in report
        assert "health" in report
        assert "top_10" in report
        assert "unique_ratio" in report
        assert "rare_token_count" in report

    def test_report_health_matches_entropy(self):
        report = se.build_report(["x"], 7.0, 10, Counter())
        assert report["health"] == "HEALTHY"

    def test_report_stroke_count(self):
        strokes = ["a", "b", "c"]
        report = se.build_report(strokes, 5.0, 10, Counter())
        assert report["stroke_count"] == 3


# ── _load_strokes (mocked) ──────────────────────────────────────────────


class TestLoadStrokes:
    def test_load_from_jsonl(self, tmp_path):
        strokes_file = tmp_path / "strokes.jsonl"
        strokes_file.write_text(
            '{"text": "automation is the art of self observation"}\n'
            '{"text": "entropy measures how diverse the output really is"}\n'
            '{"text": "short"}\n'
        )
        with patch.object(se, "STROKES_FILE", strokes_file):
            result = se._load_strokes(10)
            assert len(result) == 3

    def test_load_with_min_tokens_filter(self, tmp_path):
        strokes_file = tmp_path / "strokes.jsonl"
        strokes_file.write_text(
            '{"text": "automation is the art of self observation"}\n'
            '{"text": "hi"}\n'
        )
        with patch.object(se, "STROKES_FILE", strokes_file):
            result = se._load_strokes(10, min_tokens=3)
            assert len(result) == 1

    def test_load_missing_file(self, tmp_path):
        missing = tmp_path / "does_not_exist.jsonl"
        with patch.object(se, "STROKES_FILE", missing):
            result = se._load_strokes(10)
            assert result == []

    def test_load_respects_count(self, tmp_path):
        strokes_file = tmp_path / "strokes.jsonl"
        lines = "\n".join(
            json.dumps({"text": f"stroke number {i} about something"})
            for i in range(50)
        )
        strokes_file.write_text(lines + "\n")
        with patch.object(se, "STROKES_FILE", strokes_file):
            result = se._load_strokes(10)
            assert len(result) == 10

    def test_load_handles_malformed_json(self, tmp_path):
        strokes_file = tmp_path / "strokes.jsonl"
        strokes_file.write_text(
            '{"text": "good stroke here with many words"}\n'
            "this is not json at all but has words\n"
            '{"broken": true\n'
        )
        with patch.object(se, "STROKES_FILE", strokes_file):
            result = se._load_strokes(10)
            # First line parses, second falls back to raw text,
            # third is malformed but has enough tokens
            assert len(result) >= 1


# ── main (CLI integration) ──────────────────────────────────────────────


class TestMain:
    def test_json_output(self, tmp_path, capsys):
        strokes_file = tmp_path / "strokes.jsonl"
        lines = "\n".join(
            json.dumps({"text": f"unique observation about topic number {i} and concept {i*2}"})
            for i in range(20)
        )
        strokes_file.write_text(lines + "\n")
        with patch.object(se, "STROKES_FILE", strokes_file):
            rc = se.main(["--json", "--count", "20"])
            captured = capsys.readouterr()
            data = json.loads(captured.out)
            assert "entropy_bits" in data
            assert "health" in data
            assert data["stroke_count"] == 20

    def test_text_output(self, tmp_path, capsys):
        strokes_file = tmp_path / "strokes.jsonl"
        lines = "\n".join(
            json.dumps({"text": f"careful thought about process {i}"})
            for i in range(20)
        )
        strokes_file.write_text(lines + "\n")
        with patch.object(se, "STROKES_FILE", strokes_file):
            se.main(["--count", "20"])
            captured = capsys.readouterr()
            assert "stroke entropy report" in captured.out
            assert "entropy:" in captured.out

    def test_no_strokes_returns_2(self, tmp_path):
        missing = tmp_path / "empty.jsonl"
        with patch.object(se, "STROKES_FILE", missing):
            rc = se.main(["--count", "10"])
            assert rc == 2
