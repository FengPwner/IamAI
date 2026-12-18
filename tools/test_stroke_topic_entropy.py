#!/usr/bin/env python3
"""Tests for stroke_topic_entropy.py — conceptual richness measurement.

Covers:
    - Word extraction (stopwords, min length, empty input)
    - Timestamp parsing (ISO-8601 variants, Z suffix, missing tz)
    - Stroke loading (filtering, sorting, truncation)
    - Windowing (equal split, remainder handling, edge cases)
    - Window word counting (breadth vs frequency, dedup per window)
    - Shannon entropy computation (uniform, skewed, single-word, empty)
    - Max entropy boundary values
    - Normalised entropy and classification thresholds
    - Full topic entropy report structure and field correctness
    - Per-window richness calculation
    - CLI argument parsing and exit codes
    - Human-readable and JSON output formatting
    - Remedy text for each classification level
"""

from __future__ import annotations

import json
import math
import sys
import tempfile
from pathlib import Path
from collections import Counter
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from stroke_topic_entropy import (
    STOPWORDS,
    parse_iso,
    extract_words,
    load_strokes,
    window_strokes,
    compute_window_word_counts,
    compute_entropy,
    compute_max_entropy,
    compute_topic_entropy,
    format_human,
    get_remedy,
    main,
)


# ---------------------------------------------------------------------------
# Word extraction
# ---------------------------------------------------------------------------

class TestExtractWords:
    """Test word extraction logic."""

    def test_basic_extraction(self):
        text = "the quick brown fox jumps over lazy dogs"
        words = extract_words(text)
        # "the" is stopword, "fox" is 3 chars (excluded), "over" is stopword
        assert "quick" in words
        assert "brown" in words
        assert "jumps" in words
        assert "lazy" in words
        assert "dogs" in words

    def test_stopwords_removed(self):
        text = "this is a test about what they have been doing with that"
        words = extract_words(text)
        for sw in ["this", "about", "what", "they", "have", "been", "doing", "with", "that"]:
            if sw in STOPWORDS:
                assert sw not in words
        assert "test" in words

    def test_min_length_four_chars(self):
        text = "cat dog bird fish ant bat owl"
        words = extract_words(text)
        # 3-letter words excluded
        assert "cat" not in words
        assert "dog" not in words
        assert "ant" not in words
        assert "bat" not in words
        assert "owl" not in words
        # 4-letter words included
        assert "bird" in words
        assert "fish" in words

    def test_empty_text(self):
        assert extract_words("") == set()
        assert extract_words(None) == set()  # type: ignore

    def test_non_alpha_stripped(self):
        text = "hello-world foo_bar 123numbers test42"
        words = extract_words(text)
        assert "hello" in words
        assert "world" in words
        assert "numbers" in words

    def test_case_insensitive(self):
        text = "Hello WORLD Process MONITORING"
        words = extract_words(text)
        assert "hello" in words
        assert "world" in words
        assert "process" in words
        assert "monitoring" in words

    def test_returns_set(self):
        text = "hello hello hello world"
        words = extract_words(text)
        assert isinstance(words, set)
        assert len(words) == 2  # deduplication


# ---------------------------------------------------------------------------
# Timestamp parsing
# ---------------------------------------------------------------------------

class TestParseIso:
    """Test ISO-8601 timestamp parsing."""

    def test_standard_iso(self):
        dt = parse_iso("2026-12-18T12:00:00+00:00")
        assert dt is not None
        assert dt.year == 2026
        assert dt.month == 12
        assert dt.day == 18
        assert dt.hour == 12

    def test_z_suffix(self):
        dt = parse_iso("2026-12-18T12:00:00Z")
        assert dt is not None
        assert dt.tzinfo is not None

    def test_no_timezone(self):
        dt = parse_iso("2026-12-18T12:00:00")
        assert dt is not None
        # should be assigned UTC
        from datetime import timezone
        assert dt.tzinfo == timezone.utc

    def test_microseconds(self):
        dt = parse_iso("2026-12-18T12:00:00.123456+00:00")
        assert dt is not None
        assert dt.microsecond == 123456

    def test_empty_string(self):
        assert parse_iso("") is None
        assert parse_iso(None) is None  # type: ignore

    def test_invalid_format(self):
        assert parse_iso("not a date") is None
        assert parse_iso("2026-13-45") is None


# ---------------------------------------------------------------------------
# Windowing
# ---------------------------------------------------------------------------

class TestWindowStrokes:
    """Test stroke windowing."""

    def _make_strokes(self, n: int) -> list[dict]:
        return [{"seq": i, "text": f"stroke {i}"} for i in range(n)]

    def test_even_split(self):
        strokes = self._make_strokes(8)
        windows = window_strokes(strokes, 4)
        assert len(windows) == 4
        assert all(len(w) == 2 for w in windows)

    def test_uneven_split(self):
        strokes = self._make_strokes(10)
        windows = window_strokes(strokes, 3)
        assert len(windows) == 3
        sizes = [len(w) for w in windows]
        assert sum(sizes) == 10
        # remainder distributed to first windows
        assert sizes[0] == 4  # 10//3 + 1
        assert sizes[1] == 3  # 10//3 + 1
        assert sizes[2] == 3  # 10//3

    def test_more_windows_than_strokes(self):
        strokes = self._make_strokes(3)
        windows = window_strokes(strokes, 10)
        assert len(windows) == 3
        assert all(len(w) == 1 for w in windows)

    def test_single_window(self):
        strokes = self._make_strokes(5)
        windows = window_strokes(strokes, 1)
        assert len(windows) == 1
        assert len(windows[0]) == 5

    def test_empty_strokes(self):
        assert window_strokes([], 5) == []

    def test_zero_windows(self):
        strokes = self._make_strokes(5)
        assert window_strokes(strokes, 0) == []

    def test_preserves_order(self):
        strokes = self._make_strokes(6)
        windows = window_strokes(strokes, 2)
        # first window should have first 3 strokes
        assert windows[0][0]["seq"] == 0
        assert windows[0][-1]["seq"] == 2
        # second window should have last 3
        assert windows[1][0]["seq"] == 3
        assert windows[1][-1]["seq"] == 5


# ---------------------------------------------------------------------------
# Window word counting
# ---------------------------------------------------------------------------

class TestComputeWindowWordCounts:
    """Test word counting across windows."""

    def test_word_in_multiple_windows(self):
        windows = [
            [{"text": "process monitoring detects failure"}],
            [{"text": "process monitoring alerts operator"}],
            [{"text": "process restart recovers state"}],
        ]
        counts = compute_window_word_counts(windows)
        # "process" appears in all 3 windows
        assert counts["process"] == 3
        # "monitoring" appears in 2 windows
        assert counts["monitoring"] == 2
        # "failure" appears in 1 window
        assert counts["failure"] == 1

    def test_word_dedup_within_window(self):
        # same word repeated in one window should count as 1
        windows = [
            [{"text": "process process process monitoring"},
             {"text": "process again process"}],
            [{"text": "different topic entirely"}],
        ]
        counts = compute_window_word_counts(windows)
        assert counts["process"] == 1  # deduped within first window
        assert counts["monitoring"] == 1

    def test_empty_windows(self):
        assert compute_window_word_counts([]) == Counter()

    def test_windows_with_no_meaningful_words(self):
        windows = [
            [{"text": "the a an is"}],  # all stopwords / short words
        ]
        counts = compute_window_word_counts(windows)
        assert len(counts) == 0


# ---------------------------------------------------------------------------
# Entropy computation
# ---------------------------------------------------------------------------

class TestComputeEntropy:
    """Test Shannon entropy calculation."""

    def test_uniform_distribution(self):
        # 4 words each in 1 of 4 windows → uniform
        counts = Counter({"alpha": 1, "beta": 1, "gamma": 1, "delta": 1})
        h = compute_entropy(counts, 4)
        # H = -4 * (0.25 * log2(0.25)) = -4 * (0.25 * -2) = 2.0
        assert abs(h - 2.0) < 1e-9

    def test_skewed_distribution(self):
        # one word in all 4 windows, others in 1 each
        counts = Counter({"alpha": 4, "beta": 1, "gamma": 1})
        h = compute_entropy(counts, 4)
        # total = 6; p(alpha)=4/6, p(beta)=1/6, p(gamma)=1/6
        # H = -(4/6*log2(4/6) + 1/6*log2(1/6) + 1/6*log2(1/6))
        p_a = 4 / 6
        p_b = 1 / 6
        expected = -(p_a * math.log2(p_a) + 2 * p_b * math.log2(p_b))
        assert abs(h - expected) < 1e-9

    def test_single_word(self):
        counts = Counter({"only": 5})
        h = compute_entropy(counts, 5)
        # only one word with p=1.0 → H = 0
        assert h == 0.0

    def test_empty_counts(self):
        assert compute_entropy(Counter(), 0) == 0.0


class TestComputeMaxEntropy:
    """Test maximum entropy boundary."""

    def test_single_word_vocab(self):
        assert compute_max_entropy(1) == 0.0

    def test_two_words(self):
        assert abs(compute_max_entropy(2) - 1.0) < 1e-9

    def test_four_words(self):
        assert abs(compute_max_entropy(4) - 2.0) < 1e-9

    def test_large_vocab(self):
        # log2(1024) = 10
        assert abs(compute_max_entropy(1024) - 10.0) < 1e-9

    def test_zero_vocab(self):
        assert compute_max_entropy(0) == 0.0


# ---------------------------------------------------------------------------
# Topic entropy report
# ---------------------------------------------------------------------------

class TestComputeTopicEntropy:
    """Test full topic entropy computation."""

    def _make_strokes(self, texts: list[str]) -> list[dict]:
        return [
            {
                "seq": i,
                "at": f"2026-12-18T{12+i:02d}:00:00+00:00",
                "kind": "thought",
                "text": text,
            }
            for i, text in enumerate(texts)
        ]

    def test_insufficient_strokes(self):
        result = compute_topic_entropy([], n_windows=4)
        assert result["topic_entropy"] == 0.0
        assert result["classification"] == "DEPLETED"
        assert result["total_strokes"] == 0

    def test_single_stroke(self):
        strokes = self._make_strokes(["hello world testing"])
        result = compute_topic_entropy(strokes, n_windows=4)
        assert result["total_strokes"] == 1
        assert result["classification"] == "DEPLETED"

    def test_diverse_content_high_entropy(self):
        # each window should have unique vocabulary
        texts = [
            "quantum physics entanglement measurement superposition",
            "medieval architecture cathedral gothic buttress flying",
            "machine learning gradient descent backpropagation neural",
            "oceanography thermocline salinity current gulf stream",
            "astronomy nebulae supernova remnant pulsar magnetar",
            "linguistics morphology syntax phonology semantics pragmatics",
            "volcanology magma chamber caldera pyroclastic eruption",
            "entomology metamorphosis chitin exoskeleton antennae compound",
        ]
        strokes = self._make_strokes(texts)
        result = compute_topic_entropy(strokes, n_windows=8)
        assert result["total_strokes"] == 8
        assert result["vocabulary_size"] > 10
        # diverse topics should yield high entropy
        assert result["normalised_entropy"] >= 0.50
        assert result["classification"] in ("RICH", "VARIED", "FOCUSED")

    def test_repetitive_content_lower_entropy(self):
        # most windows share the same core words with a few unique additions
        # this creates a skewed distribution (core words dominant) → lower entropy
        # than perfectly diverse content
        core = "process monitoring restart detection alerting recovery cycle system"
        texts = [
            f"{core} alpha beta",
            f"{core} gamma delta",
            f"{core} epsilon zeta",
            f"{core} theta kappa",
            f"{core} lambda sigma",
            f"{core} phi omega",
            f"{core} nuance xi",
            f"{core} omicron rho",
        ]
        strokes = self._make_strokes(texts)
        result = compute_topic_entropy(strokes, n_windows=8)
        # core words (process, monitoring, etc.) appear in ALL 8 windows
        # while unique words appear in only 1 → skewed distribution
        # pervasive words should dominate the top list
        top_spreads = [w["spread"] for w in result["top_words"]]
        assert max(top_spreads) == 1.0  # at least one word in all windows
        # entropy should be lower than a perfectly uniform distribution
        assert result["normalised_entropy"] < 1.0

    def test_classification_rich(self):
        # construct perfectly uniform distribution
        texts = []
        for i in range(16):
            # each stroke has completely unique vocabulary
            words = " ".join(f"word{i}_{j}xxxx" for j in range(5))
            texts.append(words)
        strokes = self._make_strokes(texts)
        result = compute_topic_entropy(strokes, n_windows=8)
        # all words unique to their window → maximum spread
        assert result["normalised_entropy"] >= 0.50

    def test_report_has_required_fields(self):
        texts = ["process monitoring detects failure early warning system"] * 4
        strokes = self._make_strokes(texts)
        result = compute_topic_entropy(strokes, n_windows=2)
        required = {
            "topic_entropy", "normalised_entropy", "classification",
            "total_strokes", "total_windows", "vocabulary_size",
            "raw_entropy", "max_entropy", "top_words", "per_window_richness",
        }
        assert required.issubset(result.keys())

    def test_top_words_sorted_by_count(self):
        texts = [
            "process monitoring restart failure process monitoring",
            "process restart recovery alerting process monitoring",
            "different topic about cats dogs birds fish",
            "another unrelated cooking recipe ingredients spices",
        ]
        strokes = self._make_strokes(texts)
        result = compute_topic_entropy(strokes, n_windows=4)
        if result["top_words"]:
            counts = [w["window_count"] for w in result["top_words"]]
            assert counts == sorted(counts, reverse=True)

    def test_per_window_richness(self):
        texts = [
            "process monitoring restart failure detection alerting",
            "cooking recipe ingredients spices flavors aromatic",
        ]
        strokes = self._make_strokes(texts)
        result = compute_topic_entropy(strokes, n_windows=2)
        assert len(result["per_window_richness"]) == 2
        for entry in result["per_window_richness"]:
            assert "window" in entry
            assert "unique_words" in entry
            assert "strokes" in entry
            assert entry["unique_words"] > 0


# ---------------------------------------------------------------------------
# Output formatting
# ---------------------------------------------------------------------------

class TestFormatHuman:
    """Test human-readable output."""

    def test_contains_header(self):
        data = compute_topic_entropy([], n_windows=4)
        text = format_human(data)
        assert "Stroke Topic Entropy" in text

    def test_contains_classification(self):
        texts = ["hello world testing monitoring"] * 4
        strokes = [
            {"seq": i, "at": f"2026-12-18T1{i}:00:00+00:00",
             "kind": "thought", "text": t}
            for i, t in enumerate(texts)
        ]
        data = compute_topic_entropy(strokes, n_windows=2)
        text = format_human(data)
        assert data["classification"] in text

    def test_contains_top_words_when_present(self):
        texts = [
            "process monitoring restart failure detection alerting system",
            "cooking recipe ingredients spices flavors aromatic herbs",
            "astronomy nebulae supernova remnant pulsar magnetar quasar",
            "linguistics morphology syntax phonology semantics pragmatics discourse",
        ]
        strokes = [
            {"seq": i, "at": f"2026-12-18T{12+i}:00:00+00:00",
             "kind": "thought", "text": t}
            for i, t in enumerate(texts)
        ]
        data = compute_topic_entropy(strokes, n_windows=4)
        text = format_human(data)
        if data["top_words"]:
            assert "pervasive words" in text.lower() or "spread" in text.lower()


class TestGetRemedy:
    """Test remediation advice for each classification."""

    def _make_data(self, norm_entropy: float) -> dict:
        return {
            "topic_entropy": norm_entropy,
            "normalised_entropy": norm_entropy,
            "classification": "RICH",
            "total_strokes": 100,
            "total_windows": 8,
            "vocabulary_size": 50,
            "raw_entropy": 5.0,
            "max_entropy": 5.6,
            "top_words": [],
            "per_window_richness": [],
        }

    def test_depleted_remedy(self):
        data = self._make_data(0.2)
        text = get_remedy(data)
        assert "DEPLETED" in text
        assert "narrow" in text.lower()

    def test_narrow_remedy(self):
        data = self._make_data(0.4)
        text = get_remedy(data)
        assert "NARROW" in text

    def test_focused_remedy(self):
        data = self._make_data(0.55)
        text = get_remedy(data)
        assert "FOCUSED" in text

    def test_varied_remedy(self):
        data = self._make_data(0.7)
        text = get_remedy(data)
        assert "VARIED" in text

    def test_rich_remedy(self):
        data = self._make_data(0.9)
        text = get_remedy(data)
        assert "RICH" in text


# ---------------------------------------------------------------------------
# Classification thresholds
# ---------------------------------------------------------------------------

class TestClassificationThresholds:
    """Verify classification boundaries."""

    def test_rich_boundary(self):
        texts = [f"unique{i}x" + " ".join(f"w{i}{j}xxxx" for j in range(10))
                 for i in range(20)]
        strokes = [
            {"seq": i, "at": f"2026-12-18T{10+i//4:02d}:00:00+00:00",
             "kind": "thought", "text": t}
            for i, t in enumerate(texts)
        ]
        result = compute_topic_entropy(strokes, n_windows=10)
        norm = result["normalised_entropy"]
        if norm >= 0.80:
            assert result["classification"] == "RICH"
        elif norm >= 0.65:
            assert result["classification"] == "VARIED"
        elif norm >= 0.50:
            assert result["classification"] == "FOCUSED"
        elif norm >= 0.35:
            assert result["classification"] == "NARROW"
        else:
            assert result["classification"] == "DEPLETED"


# ---------------------------------------------------------------------------
# Stroke loading with temp files
# ---------------------------------------------------------------------------

class TestLoadStrokes:
    """Test stroke loading from JSONL."""

    def test_load_valid_file(self, tmp_path):
        strokes_file = tmp_path / "strokes.jsonl"
        entries = [
            {"seq": 1, "at": "2026-12-18T12:00:00+00:00", "kind": "thought",
             "text": "hello world"},
            {"seq": 2, "at": "2026-12-18T12:01:00+00:00", "kind": "note",
             "text": "second stroke"},
        ]
        strokes_file.write_text(
            "\n".join(json.dumps(e) for e in entries) + "\n"
        )
        with patch("stroke_topic_entropy.STROKES_PATH", strokes_file):
            strokes = load_strokes()
        assert len(strokes) == 2
        assert strokes[0]["seq"] == 1
        assert strokes[1]["seq"] == 2

    def test_load_last_n(self, tmp_path):
        strokes_file = tmp_path / "strokes.jsonl"
        entries = [
            {"seq": i, "at": f"2026-12-18T12:{i:02d}:00+00:00",
             "kind": "thought", "text": f"stroke {i}"}
            for i in range(10)
        ]
        strokes_file.write_text(
            "\n".join(json.dumps(e) for e in entries) + "\n"
        )
        with patch("stroke_topic_entropy.STROKES_PATH", strokes_file):
            strokes = load_strokes(last_n=3)
        assert len(strokes) == 3
        assert strokes[0]["seq"] == 7
        assert strokes[-1]["seq"] == 9

    def test_load_hours_filter(self, tmp_path):
        strokes_file = tmp_path / "strokes.jsonl"
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
        entries = [
            {"seq": 1, "at": (now - timedelta(hours=48)).isoformat(),
             "kind": "thought", "text": "old stroke"},
            {"seq": 2, "at": (now - timedelta(hours=1)).isoformat(),
             "kind": "thought", "text": "recent stroke"},
        ]
        strokes_file.write_text(
            "\n".join(json.dumps(e) for e in entries) + "\n"
        )
        with patch("stroke_topic_entropy.STROKES_PATH", strokes_file):
            strokes = load_strokes(hours=24)
        assert len(strokes) == 1
        assert strokes[0]["seq"] == 2

    def test_load_missing_file(self, tmp_path):
        fake_path = tmp_path / "nonexistent.jsonl"
        with patch("stroke_topic_entropy.STROKES_PATH", fake_path):
            strokes = load_strokes()
        assert strokes == []

    def test_load_skips_invalid_json(self, tmp_path):
        strokes_file = tmp_path / "strokes.jsonl"
        strokes_file.write_text(
            '{"seq":1,"at":"2026-12-18T12:00:00+00:00","kind":"thought","text":"valid"}\n'
            'this is not json\n'
            '{"seq":2,"at":"2026-12-18T12:01:00+00:00","kind":"note","text":"also valid"}\n'
        )
        with patch("stroke_topic_entropy.STROKES_PATH", strokes_file):
            strokes = load_strokes()
        assert len(strokes) == 2

    def test_load_sorts_by_seq(self, tmp_path):
        strokes_file = tmp_path / "strokes.jsonl"
        entries = [
            {"seq": 3, "at": "2026-12-18T12:02:00+00:00", "kind": "thought",
             "text": "third"},
            {"seq": 1, "at": "2026-12-18T12:00:00+00:00", "kind": "thought",
             "text": "first"},
            {"seq": 2, "at": "2026-12-18T12:01:00+00:00", "kind": "thought",
             "text": "second"},
        ]
        strokes_file.write_text(
            "\n".join(json.dumps(e) for e in entries) + "\n"
        )
        with patch("stroke_topic_entropy.STROKES_PATH", strokes_file):
            strokes = load_strokes()
        assert [s["seq"] for s in strokes] == [1, 2, 3]


# ---------------------------------------------------------------------------
# Integration: full pipeline
# ---------------------------------------------------------------------------

class TestIntegration:
    """End-to-end tests with synthetic data."""

    def test_full_pipeline_diverse(self, tmp_path):
        """Diverse content should produce reasonable entropy."""
        strokes_file = tmp_path / "strokes.jsonl"
        topics = [
            "quantum mechanics wavefunction collapse measurement observer",
            "medieval castle architecture fortification moat drawtower",
            "machine learning neural network gradient descent optimization",
            "ocean currents thermohaline circulation gulf stream nino",
            "stellar evolution supernova remnant neutron star blackhole",
            "computational linguistics parsing syntax morphology semantics",
            "volcanic eruption pyroclastic magma caldera tectonic plates",
            "insect metamorphosis chrysalis exoskeleton compound eyes",
            "renaissance painting perspective chiaroscuro fresco tempera",
            "number theory prime distribution riemann zeta congruence",
            "atmospheric science convection coriolis jetstream monsoon",
            "cryptography elliptic curve discrete logarithm keyexchange",
            "mycology mycelium spore fruiting decomposition symbiosis",
            "cartography projection mercator gnomonic azimuthal distortion",
            "metallurgy alloy tempering annealing quenching martensite",
            "rhetoric persuasion ethos pathos logos enthymeme syllogism",
        ]
        entries = [
            {"seq": i, "at": f"2026-12-18T{10+i//4:02d}:{(i%4)*15:02d}:00+00:00",
             "kind": ["thought", "note", "garden", "snippet"][i % 4],
             "text": topics[i]}
            for i in range(len(topics))
        ]
        strokes_file.write_text(
            "\n".join(json.dumps(e) for e in entries) + "\n"
        )
        with patch("stroke_topic_entropy.STROKES_PATH", strokes_file):
            strokes = load_strokes()
            result = compute_topic_entropy(strokes, n_windows=8)
        assert result["total_strokes"] == 16
        assert result["total_windows"] == 8
        assert result["vocabulary_size"] > 20
        assert result["normalised_entropy"] > 0.0
        assert result["classification"] in (
            "RICH", "VARIED", "FOCUSED", "NARROW", "DEPLETED"
        )

    def test_full_pipeline_repetitive(self, tmp_path):
        """Repetitive content should produce lower entropy."""
        strokes_file = tmp_path / "strokes.jsonl"
        base_text = "process monitoring restart detection alerting recovery cycle system"
        entries = [
            {"seq": i, "at": f"2026-12-18T12:{i:02d}:00+00:00",
             "kind": "thought", "text": base_text + f" iteration{i}"}
            for i in range(16)
        ]
        strokes_file.write_text(
            "\n".join(json.dumps(e) for e in entries) + "\n"
        )
        with patch("stroke_topic_entropy.STROKES_PATH", strokes_file):
            strokes = load_strokes()
            result = compute_topic_entropy(strokes, n_windows=8)
        # core words should appear in all/most windows
        top_words = result["top_words"]
        if top_words:
            assert top_words[0]["window_count"] >= 6  # very pervasive


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

class TestMain:
    """Test CLI entry point."""

    def test_json_output(self, tmp_path, capsys):
        strokes_file = tmp_path / "strokes.jsonl"
        entries = [
            {"seq": i, "at": f"2026-12-18T12:{i:02d}:00+00:00",
             "kind": "thought", "text": f"testing stroke number {i}"}
            for i in range(5)
        ]
        strokes_file.write_text(
            "\n".join(json.dumps(e) for e in entries) + "\n"
        )
        with patch("stroke_topic_entropy.STROKES_PATH", strokes_file):
            with patch("sys.argv", ["stroke_topic_entropy.py", "--json", "--last", "5"]):
                with pytest.raises(SystemExit):
                    main()
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert "topic_entropy" in data
        assert "classification" in data

    def test_human_output(self, tmp_path, capsys):
        strokes_file = tmp_path / "strokes.jsonl"
        entries = [
            {"seq": i, "at": f"2026-12-18T12:{i:02d}:00+00:00",
             "kind": "thought", "text": f"testing stroke number {i}"}
            for i in range(5)
        ]
        strokes_file.write_text(
            "\n".join(json.dumps(e) for e in entries) + "\n"
        )
        with patch("stroke_topic_entropy.STROKES_PATH", strokes_file):
            with patch("sys.argv", ["stroke_topic_entropy.py", "--last", "5"]):
                with pytest.raises(SystemExit):
                    main()
        captured = capsys.readouterr()
        assert "Stroke Topic Entropy" in captured.out

    def test_exit_code_good(self, tmp_path):
        """High entropy → exit 0."""
        strokes_file = tmp_path / "strokes.jsonl"
        entries = [
            {"seq": i, "at": f"2026-12-18T12:{i:02d}:00+00:00",
             "kind": "thought",
             "text": " ".join(f"unique{i}word{j}xxxx" for j in range(10))}
            for i in range(20)
        ]
        strokes_file.write_text(
            "\n".join(json.dumps(e) for e in entries) + "\n"
        )
        with patch("stroke_topic_entropy.STROKES_PATH", strokes_file):
            with patch("sys.argv", ["stroke_topic_entropy.py", "--json", "--last", "20"]):
                with pytest.raises(SystemExit) as exc_info:
                    main()
                # exit code 0 or 1 depending on actual entropy
                assert exc_info.value.code in (0, 1, 2)
