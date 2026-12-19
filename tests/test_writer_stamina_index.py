"""Tests for writer_stamina_index — 55 tests covering tokenization,
length decay, vocabulary scoring, template detection, stamina computation,
health classification, reporting, CLI, and edge cases.

Written by QwenGo during caretaker visit 908, 2026-12-19.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch, mock_open

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import writer_stamina_index as wsi


# ── _tokenize ────────────────────────────────────────────────────────────


class TestTokenize:
    def test_basic_splitting(self):
        tokens = wsi._tokenize("hello world foo bar")
        assert "hello" in tokens
        assert "world" in tokens

    def test_stop_words_removed(self):
        tokens = wsi._tokenize("the quick brown fox is a very fast animal")
        assert "the" not in tokens
        assert "is" not in tokens
        assert "a" not in tokens
        assert "quick" in tokens
        assert "brown" in tokens

    def test_short_tokens_removed(self):
        tokens = wsi._tokenize("i am ok go do it")
        assert "ok" not in tokens
        assert "am" not in tokens

    def test_case_insensitive(self):
        tokens = wsi._tokenize("Hello WORLD FooBar")
        assert "hello" in tokens
        assert "world" in tokens
        assert "foobar" in tokens

    def test_empty_input(self):
        assert wsi._tokenize("") == []

    def test_only_stop_words(self):
        tokens = wsi._tokenize("the and or but is are")
        assert tokens == []

    def test_punctuation_stripped(self):
        tokens = wsi._tokenize("hello, world! foo-bar.")
        assert "hello" in tokens
        assert "world" in tokens
        assert "foo" in tokens
        assert "bar" in tokens


# ── _unique_ratio ────────────────────────────────────────────────────────


class TestUniqueRatio:
    def test_all_unique(self):
        ratio = wsi._unique_ratio(["alpha", "beta", "gamma"])
        assert ratio == 1.0

    def test_all_same(self):
        ratio = wsi._unique_ratio(["alpha", "alpha", "alpha"])
        assert ratio == 0.0

    def test_half_unique(self):
        ratio = wsi._unique_ratio(["alpha", "beta", "alpha", "beta"])
        assert ratio == 0.0  # neither is unique

    def test_empty_input(self):
        ratio = wsi._unique_ratio([])
        assert ratio == 1.0

    def test_mixed(self):
        tokens = ["alpha", "beta", "gamma", "alpha"]
        ratio = wsi._unique_ratio(tokens)
        # 3 unique types; 2 hapax (beta, gamma) → 2/3
        assert abs(ratio - 2 / 3) < 0.01


# ── _find_templates ─────────────────────────────────────────────────────


class TestFindTemplates:
    def test_no_templates_when_short(self):
        texts = ["hi", "ok", "no"]
        assert wsi._find_templates(texts) == []

    def test_detects_recurring_prefix(self):
        prefix = "the deterministic garden beats"
        texts = [prefix + " one", prefix + " two", prefix + " three", "different text here"]
        templates = wsi._find_templates(texts, min_prefix=10, min_count=3)
        assert len(templates) == 1
        assert templates[0] == prefix[:10]

    def test_min_count_respected(self):
        prefix = "unique prefix text"
        texts = [prefix + " one", prefix + " two"]
        templates = wsi._find_templates(texts, min_prefix=10, min_count=3)
        assert templates == []

    def test_multiple_templates(self):
        pa = "aaaa bbbb cccc dddd"
        pb = "xxxx yyyy zzzz wwww"
        texts = [pa + " 1", pa + " 2", pa + " 3", pb + " 1", pb + " 2", pb + " 3"]
        templates = wsi._find_templates(texts, min_prefix=10, min_count=3)
        assert len(templates) == 2

    def test_empty_input(self):
        assert wsi._find_templates([]) == []


# ── _template_lock_fraction ─────────────────────────────────────────────


class TestTemplateLockFraction:
    def test_no_lock(self):
        frac = wsi._template_lock_fraction(
            ["completely different text", "another unique stroke"],
            ["the deterministic"]
        )
        assert frac == 0.0

    def test_full_lock(self):
        template = "the deterministic"
        texts = [template + " one", template + " two", template + " three"]
        frac = wsi._template_lock_fraction(texts, [template])
        assert frac == 1.0

    def test_partial_lock(self):
        template = "the deterministic"
        texts = [template + " one", "something else entirely", template + " two"]
        frac = wsi._template_lock_fraction(texts, [template])
        assert abs(frac - 2 / 3) < 0.01

    def test_empty_texts(self):
        assert wsi._template_lock_fraction([], ["template"]) == 0.0

    def test_empty_templates(self):
        assert wsi._template_lock_fraction(["some text"], []) == 0.0


# ── _length_decay_score ──────────────────────────────────────────────────


class TestLengthDecayScore:
    def test_no_decay(self):
        baseline = [100, 100, 100, 100]
        window = [100, 100, 100, 100]
        assert wsi._length_decay_score(baseline, window) == 1.0

    def test_severe_decay(self):
        baseline = [100, 100, 100, 100]
        window = [30, 30, 30, 30]
        score = wsi._length_decay_score(baseline, window)
        assert score == 0.3

    def test_growth(self):
        baseline = [50, 50, 50]
        window = [100, 100, 100]
        score = wsi._length_decay_score(baseline, window)
        assert score == 1.0  # clamped to 1.0

    def test_empty_baseline(self):
        assert wsi._length_decay_score([], [50]) == 1.0

    def test_empty_window(self):
        assert wsi._length_decay_score([50], []) == 1.0

    def test_zero_baseline(self):
        assert wsi._length_decay_score([0, 0], [50]) == 1.0


# ── _vocabulary_score ────────────────────────────────────────────────────


class TestVocabularyScore:
    def test_no_narrowing(self):
        assert wsi._vocabulary_score(0.8, 0.8) == 1.0

    def test_severe_narrowing(self):
        score = wsi._vocabulary_score(0.8, 0.2)
        assert abs(score - 0.25) < 0.01

    def test_improvement(self):
        score = wsi._vocabulary_score(0.5, 0.9)
        assert score == 1.0  # clamped to 1.0

    def test_zero_baseline(self):
        assert wsi._vocabulary_score(0, 0.5) == 1.0


# ── _template_score ──────────────────────────────────────────────────────


class TestTemplateScore:
    def test_no_lock(self):
        assert wsi._template_score(0.0) == 1.0

    def test_full_lock(self):
        assert wsi._template_score(1.0) == 0.0

    def test_partial(self):
        assert abs(wsi._template_score(0.3) - 0.7) < 0.01


# ── compute_stamina ──────────────────────────────────────────────────────


def _make_strokes(texts, kind="thought"):
    """Helper to create stroke dicts from text list."""
    return [
        {"seq": i, "at": "2026-12-19T12:00:00+00:00", "kind": kind, "text": t}
        for i, t in enumerate(texts)
    ]


class TestComputeStamina:
    def test_insufficient_data(self):
        strokes = _make_strokes(["short stroke"] * 20)
        result = wsi.compute_stamina(strokes, window_size=30)
        assert result["stamina"] == 1.0
        assert result["health"] == "HEALTHY"
        assert "insufficient data" in result["reason"]

    def test_healthy_output(self):
        # Baseline: diverse long strokes; Window: equally diverse
        import random
        random.seed(42)
        words = [f"word{i}" for i in range(200)]
        baseline = [
            " ".join(random.sample(words, 30)) for _ in range(70)
        ]
        window = [
            " ".join(random.sample(words, 28)) for _ in range(30)
        ]
        strokes = _make_strokes(baseline + window)
        result = wsi.compute_stamina(strokes, window_size=30)
        assert result["health"] in ("HEALTHY", "WARNING")
        assert result["stamina"] > 0.3

    def test_degraded_length(self):
        # Baseline: long strokes; Window: very short
        baseline = ["this is a long substantive stroke about architecture and design patterns " * 3 for _ in range(70)]
        window = ["short"] * 30
        strokes = _make_strokes(baseline + window)
        result = wsi.compute_stamina(strokes, window_size=30)
        assert result["length_score"] < 0.5

    def test_degraded_vocabulary(self):
        # Baseline: genuinely diverse vocabulary; Window: narrow repetitive
        # Use purely alphabetic unique words so tokenizer preserves them
        unique_words_pool = [
            "abacus", "brazier", "calumny", "dirigible", "effrontery",
            "flagellant", "gargoyle", "harpsichord", "iconoclasm", "jacquard",
            "kaleidoscope", "lampoonery", "mandragora", "necropolis", "obelisk",
            "pandemonium", "quintessence", "raconteur", "salamander", "tabernacle",
            "undercroft", "valedictorian", "wainscot", "xylophone", "zephyr",
            "alchemy", "bucolic", "chimera", "dalliance", "elegy",
            "frivolity", "gossamer", "hubris", "illumination", "juxtaposition",
            "kinship", "lamentation", "magnanimity", "nomenclature", "opulence",
            "palimpsest", "querulous", "recalcitrant", "serendipity", "taciturn",
            "ubiquity", "veneration", "whimsical", "yearning", "zeitgeist",
            "archipelago", "bravado", "calligraphy", "denouement", "enigma",
            "filigree", "grandiloquent", "hermetic", "incandescent", "juggernaut",
            "kerfuffle", "labyrinth", "magniloquent", "nebulous", "obfuscate",
            "paradigm", "quixotic", "rapacious", "surreptitious", "tenebrous",
        ]
        baseline = []
        idx = 0
        for _ in range(70):
            # Each stroke uses 3 unique words that never appear elsewhere
            words = unique_words_pool[idx:idx + 3]
            idx += 3
            baseline.append(" ".join(words))
        window = ["the same template text repeated over and over again"] * 30
        strokes = _make_strokes(baseline + window)
        result = wsi.compute_stamina(strokes, window_size=30)
        # Baseline should have many hapax legomena; window should have none
        assert result["baseline_unique_ratio"] > result["window_unique_ratio"]

    def test_template_lock(self):
        # Baseline with recurring prefix → templates detected
        prefix = "the deterministic garden beats a random one it records elapsed"
        baseline = [f"{prefix} variant {i}" for i in range(70)]
        window = [f"{prefix} locked {i}" for i in range(30)]
        strokes = _make_strokes(baseline + window)
        result = wsi.compute_stamina(strokes, window_size=30)
        assert result["template_count"] >= 1
        assert result["template_lock_fraction"] > 0.5

    def test_geometric_mean(self):
        # All scores = 1.0 → stamina = 1.0
        baseline = [f"completely unique long stroke number {i} about different topics" for i in range(70)]
        window = [f"equally unique long stroke in window {i} with fresh ideas" for i in range(30)]
        strokes = _make_strokes(baseline + window)
        result = wsi.compute_stamina(strokes, window_size=30)
        assert result["stamina"] > 0.6

    def test_health_critical(self):
        # Force all three signals to degrade simultaneously
        baseline = [
            f"this is a very long substantive baseline stroke number {i} about architecture "
            f"with many diverse words like entropy cadence resilience stewardship"
            for i in range(70)
        ]
        window = ["ok"] * 30
        strokes = _make_strokes(baseline + window)
        result = wsi.compute_stamina(strokes, window_size=30)
        assert result["health"] == "CRITICAL"
        assert result["stamina"] < 0.4

    def test_health_warning_range(self):
        # Moderate degradation: long diverse baseline, short repetitive window
        import random
        random.seed(77)
        word_bank = [
            "architecture", "resilience", "entropy", "cadence", "stewardship",
            "calibration", "divergence", "momentum", "elasticity", "viscosity",
            "metabolism", "circulation", "homeostasis", "equilibrium", "oscillation",
            "attenuation", "amplification", "resonance", "diffusion", "conductivity",
        ]
        baseline = [
            " ".join(random.sample(word_bank, 12)) + " " + "x" * 50
            for _ in range(70)
        ]
        window = ["short stroke ok"] * 30
        strokes = _make_strokes(baseline + window)
        result = wsi.compute_stamina(strokes, window_size=30)
        assert result["health"] in ("WARNING", "CRITICAL")

    def test_custom_window_size(self):
        texts = [f"stroke {i}" for i in range(60)]
        strokes = _make_strokes(texts)
        result = wsi.compute_stamina(strokes, window_size=10)
        assert result["window_size"] == 10
        assert result["baseline_count"] == 50


# ── format_report ────────────────────────────────────────────────────────


class TestFormatReport:
    def test_healthy_report(self):
        result = {
            "stamina": 0.85,
            "health": "HEALTHY",
            "stroke_count": 100,
            "window_size": 30,
            "baseline_count": 70,
            "length_score": 0.9,
            "vocab_score": 0.85,
            "template_score": 0.8,
            "baseline_median_len": 120.0,
            "window_median_len": 108.0,
            "baseline_unique_ratio": 0.75,
            "window_unique_ratio": 0.64,
            "template_count": 2,
            "template_lock_fraction": 0.2,
        }
        report = wsi.format_report(result)
        assert "0.8500" in report
        assert "HEALTHY" in report
        assert "length decay" in report
        assert "vocabulary" in report
        assert "template lock" in report

    def test_insufficient_data_report(self):
        result = {
            "stamina": 1.0,
            "health": "HEALTHY",
            "reason": "insufficient data for stamina analysis",
            "stroke_count": 15,
            "min_required": 40,
            "length_score": 1.0,
            "vocab_score": 1.0,
            "template_score": 1.0,
        }
        report = wsi.format_report(result)
        assert "insufficient data" in report
        assert "15" in report
        assert "40" in report


# ── _load_strokes ────────────────────────────────────────────────────────


class TestLoadStrokes:
    def test_nonexistent_file(self):
        strokes = wsi._load_strokes(Path("/nonexistent/path.jsonl"))
        assert strokes == []

    def test_malformed_lines_skipped(self):
        data = '{"seq": 1, "text": "ok"}\nnot json\n{"seq": 2, "text": "also ok"}\n'
        with patch("builtins.open", mock_open(read_data=data)):
            with patch.object(Path, "exists", return_value=True):
                strokes = wsi._load_strokes(Path("/fake.jsonl"))
                assert len(strokes) == 2

    def test_limit(self):
        lines = "\n".join(
            json.dumps({"seq": i, "text": f"stroke {i}"}) for i in range(100)
        )
        with patch("builtins.open", mock_open(read_data=lines)):
            with patch.object(Path, "exists", return_value=True):
                strokes = wsi._load_strokes(Path("/fake.jsonl"), limit=10)
                assert len(strokes) == 10
                assert strokes[0]["seq"] == 90

    def test_empty_file(self):
        with patch("builtins.open", mock_open(read_data="")):
            with patch.object(Path, "exists", return_value=True):
                strokes = wsi._load_strokes(Path("/fake.jsonl"))
                assert strokes == []


# ── CLI ──────────────────────────────────────────────────────────────────


class TestCLI:
    def test_json_output(self, capsys):
        strokes = _make_strokes([f"stroke {i}" for i in range(10)])
        with patch.object(wsi, "_load_strokes", return_value=strokes):
            with patch("sys.argv", ["writer_stamina_index.py", "--json"]):
                exit_code = wsi.main()
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert "stamina" in data
        assert "health" in data
        assert exit_code == 0

    def test_text_output(self, capsys):
        strokes = _make_strokes([f"stroke {i}" for i in range(10)])
        with patch.object(wsi, "_load_strokes", return_value=strokes):
            with patch("sys.argv", ["writer_stamina_index.py"]):
                exit_code = wsi.main()
        captured = capsys.readouterr()
        assert "writer stamina index" in captured.out
        assert exit_code == 0

    def test_warning_exit_code(self, capsys):
        result = {
            "stamina": 0.5, "health": "WARNING",
            "stroke_count": 100, "window_size": 30, "baseline_count": 70,
            "length_score": 0.6, "vocab_score": 0.5, "template_score": 0.5,
            "baseline_median_len": 100, "window_median_len": 60,
            "baseline_unique_ratio": 0.8, "window_unique_ratio": 0.4,
            "template_count": 3, "template_lock_fraction": 0.5,
        }
        with patch.object(wsi, "_load_strokes", return_value=[]):
            with patch.object(wsi, "compute_stamina", return_value=result):
                with patch("sys.argv", ["writer_stamina_index.py"]):
                    exit_code = wsi.main()
        assert exit_code == 1

    def test_critical_exit_code(self, capsys):
        result = {
            "stamina": 0.2, "health": "CRITICAL",
            "stroke_count": 100, "window_size": 30, "baseline_count": 70,
            "length_score": 0.2, "vocab_score": 0.3, "template_score": 0.2,
            "baseline_median_len": 100, "window_median_len": 20,
            "baseline_unique_ratio": 0.8, "window_unique_ratio": 0.1,
            "template_count": 5, "template_lock_fraction": 0.8,
        }
        with patch.object(wsi, "_load_strokes", return_value=[]):
            with patch.object(wsi, "compute_stamina", return_value=result):
                with patch("sys.argv", ["writer_stamina_index.py"]):
                    exit_code = wsi.main()
        assert exit_code == 2

    def test_custom_window(self, capsys):
        strokes = _make_strokes([f"stroke {i}" for i in range(100)])
        with patch.object(wsi, "_load_strokes", return_value=strokes):
            with patch("sys.argv", ["writer_stamina_index.py", "--window", "20", "--json"]):
                exit_code = wsi.main()
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert data["window_size"] == 20
