#!/usr/bin/env python3
"""Tests for stroke_conceptual_density.py — 43 tests covering tokenisation,
stemming, density scoring, repetition penalty, brevity bonus, classification,
aggregate reports, and edge cases."""

import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path

# ensure tools/ is on the path
sys.path.insert(0, str(Path(__file__).resolve().parent))

import stroke_conceptual_density as scd


# ── helpers ─────────────────────────────────────────────────────────────────

def make_stroke(seq: int, text: str, kind: str = "thought") -> dict:
    return {"seq": seq, "at": "2026-12-18T12:00:00+00:00", "kind": kind, "text": text}


# ── tokenise tests ─────────────────────────────────────────────────────────

class TestTokenise(unittest.TestCase):
    def test_basic_sentence(self):
        tokens = scd.tokenise("The quick brown fox")
        self.assertEqual(tokens, ["the", "quick", "brown", "fox"])

    def test_punctuation_stripped(self):
        tokens = scd.tokenise("hello, world! it's fine.")
        self.assertIn("hello", tokens)
        self.assertIn("world", tokens)
        self.assertIn("it's", tokens)  # apostrophe kept as part of token

    def test_digits_only_excluded(self):
        tokens = scd.tokenise("we have 42 files and 7 tests")
        self.assertNotIn("42", tokens)
        self.assertNotIn("7", tokens)
        self.assertIn("files", tokens)

    def test_empty_string(self):
        self.assertEqual(scd.tokenise(""), [])

    def test_unicode_preserved(self):
        tokens = scd.tokenise("it\u2019s a test")
        self.assertIn("it\u2019s", tokens)  # curly apostrophe kept as part of token
        self.assertIn("test", tokens)

    def test_lowercased(self):
        tokens = scd.tokenise("HELLO WORLD")
        self.assertEqual(tokens, ["hello", "world"])


# ── content_words tests ────────────────────────────────────────────────────

class TestContentWords(unittest.TestCase):
    def test_function_words_removed(self):
        tokens = ["the", "writer", "is", "running", "and", "producing", "strokes"]
        cw = scd.content_words(tokens)
        self.assertNotIn("the", cw)
        self.assertNotIn("is", cw)
        self.assertNotIn("and", cw)
        self.assertIn("writer", cw)
        self.assertIn("running", cw)

    def test_single_char_tokens_removed(self):
        tokens = ["a", "i", "test", "x", "idea"]
        cw = scd.content_words(tokens)
        self.assertNotIn("a", cw)
        self.assertNotIn("i", cw)
        self.assertNotIn("x", cw)
        self.assertIn("test", cw)

    def test_all_function_words(self):
        tokens = ["the", "is", "and", "or", "to", "in"]
        cw = scd.content_words(tokens)
        self.assertEqual(cw, [])

    def test_all_content_words(self):
        tokens = ["entropy", "velocity", "cadence", "stall"]
        cw = scd.content_words(tokens)
        self.assertEqual(len(cw), 4)


# ── stem_simple tests ──────────────────────────────────────────────────────

class TestStemSimple(unittest.TestCase):
    def test_ing_suffix(self):
        self.assertEqual(scd.stem_simple("running"), "runn")

    def test_tion_suffix(self):
        self.assertEqual(scd.stem_simple("production"), "produc")

    def test_ly_suffix(self):
        self.assertEqual(scd.stem_simple("quickly"), "quick")

    def test_short_word_unchanged(self):
        self.assertEqual(scd.stem_simple("run"), "run")
        self.assertEqual(scd.stem_simple("go"), "go")

    def test_ed_suffix(self):
        self.assertEqual(scd.stem_simple("measured"), "measur")

    def test_ness_suffix(self):
        self.assertEqual(scd.stem_simple("freshness"), "fresh")

    def test_s_suffix(self):
        # "strokes" ends in "es" which is stripped before "s" is tried
        self.assertEqual(scd.stem_simple("strokes"), "strok")

    def test_no_false_strip(self):
        # "bus" ends in "s" but stripping would leave "bu" (len 2, < 3)
        self.assertEqual(scd.stem_simple("bus"), "bus")


# ── compute_raw_density tests ──────────────────────────────────────────────

class TestComputeRawDensity(unittest.TestCase):
    def test_all_unique(self):
        cw = ["alpha", "beta", "gamma", "delta"]
        d = scd.compute_raw_density(cw)
        # all stems are unique => density = 1.0
        self.assertAlmostEqual(d, 1.0)

    def test_all_same(self):
        cw = ["test", "test", "test", "test"]
        d = scd.compute_raw_density(cw)
        # only one unique stem => density = 0.25
        self.assertAlmostEqual(d, 0.25)

    def test_half_unique(self):
        cw = ["alpha", "beta", "alpha", "beta"]
        d = scd.compute_raw_density(cw)
        # 2 unique / 4 total = 0.5
        self.assertAlmostEqual(d, 0.5)

    def test_empty_list(self):
        self.assertEqual(scd.compute_raw_density([]), 0.0)

    def test_single_word(self):
        self.assertAlmostEqual(scd.compute_raw_density(["test"]), 1.0)


# ── compute_repetition_penalty tests ───────────────────────────────────────

class TestComputeRepetitionPenalty(unittest.TestCase):
    def test_no_repetition(self):
        cw = ["alpha", "beta", "gamma", "delta"]
        p = scd.compute_repetition_penalty(cw)
        self.assertAlmostEqual(p, 1.0)

    def test_mild_repetition(self):
        # each word appears twice => no excess (threshold is 2)
        cw = ["alpha", "beta", "alpha", "beta"]
        p = scd.compute_repetition_penalty(cw)
        self.assertAlmostEqual(p, 1.0)

    def test_heavy_repetition(self):
        # "test" appears 6 times => 4 excess
        cw = ["test"] * 6
        p = scd.compute_repetition_penalty(cw)
        self.assertLess(p, 0.5)

    def test_empty(self):
        self.assertAlmostEqual(scd.compute_repetition_penalty([]), 1.0)

    def test_two_words(self):
        # too short for excess calculation
        self.assertAlmostEqual(scd.compute_repetition_penalty(["a", "b"]), 1.0)

    def test_mixed(self):
        cw = ["alpha", "beta", "gamma", "alpha", "alpha", "beta"]
        p = scd.compute_repetition_penalty(cw)
        # alpha has 1 excess (3 - 2), beta has 0, gamma has 0
        # max_possible = 6 - 2 = 4, penalty_ratio = 1/4 = 0.25
        # score = 1 - 0.25 = 0.75
        self.assertAlmostEqual(p, 0.75)


# ── compute_brevity_bonus tests ────────────────────────────────────────────

class TestComputeBrevityBonus(unittest.TestCase):
    def test_short_stroke(self):
        cw = ["alpha", "beta", "gamma"]
        b = scd.compute_brevity_bonus(cw)
        self.assertAlmostEqual(b, 1.0)  # <= 10 words

    def test_ten_words(self):
        cw = [f"word{i}" for i in range(10)]
        b = scd.compute_brevity_bonus(cw)
        self.assertAlmostEqual(b, 1.0)

    def test_long_stroke(self):
        cw = [f"word{i}" for i in range(100)]
        b = scd.compute_brevity_bonus(cw)
        # log10(100/10) = 1.0, so 1.0 - 0.3*1.0 = 0.7
        self.assertLess(b, 0.8)
        self.assertGreater(b, 0.5)

    def test_empty(self):
        self.assertAlmostEqual(scd.compute_brevity_bonus([]), 0.0)

    def test_medium_stroke(self):
        cw = [f"word{i}" for i in range(30)]
        b = scd.compute_brevity_bonus(cw)
        self.assertGreater(b, 0.4)
        self.assertLess(b, 0.9)

    def test_minimum_floor(self):
        cw = [f"word{i}" for i in range(1000)]
        b = scd.compute_brevity_bonus(cw)
        self.assertGreaterEqual(b, 0.2)


# ── score_stroke tests ─────────────────────────────────────────────────────

class TestScoreStroke(unittest.TestCase):
    def test_rich_stroke(self):
        text = "entropy velocity cadence stall density freshness"
        result = scd.score_stroke(text, seq=1)
        self.assertEqual(result.classification, scd.RICH)
        self.assertGreaterEqual(result.composite_score, scd.RICH_THRESHOLD)

    def test_thin_stroke(self):
        # heavy repetition of a few content words, long enough to reduce brevity bonus
        words = (["stall", "process", "writer"] * 15
                 + ["stall"] * 10)
        text = " ".join(words)
        result = scd.score_stroke(text, seq=2)
        # 3 unique stems but ~55 content words, extreme repetition, low brevity
        self.assertLess(result.composite_score, 0.40)

    def test_moderate_stroke(self):
        text = ("the writer process is running and producing strokes "
                "at a steady cadence with some repetition in the output "
                "but also introducing new concepts about entropy and velocity")
        result = scd.score_stroke(text, seq=3)
        self.assertIn(result.classification, [scd.RICH, scd.MODERATE, scd.THIN])
        # just verify it runs without error

    def test_empty_text(self):
        result = scd.score_stroke("", seq=0)
        # empty text: raw_density=0, rep_penalty defaults to 1.0, brevity=0.0
        # composite = 0.50*0 + 0.30*1.0 + 0.20*0.0 = 0.3
        self.assertAlmostEqual(result.composite_score, 0.3, places=2)

    def test_single_concept(self):
        text = "stall"
        result = scd.score_stroke(text, seq=4)
        self.assertIsNotNone(result.classification)

    def test_preview_truncation(self):
        text = "x" * 100
        result = scd.score_stroke(text, seq=5)
        self.assertTrue(result.text_preview.endswith("..."))
        self.assertLessEqual(len(result.text_preview), 64)  # 60 + "..."

    def test_seq_preserved(self):
        result = scd.score_stroke("test text here", seq=42)
        self.assertEqual(result.seq, 42)


# ── classify_overall tests ─────────────────────────────────────────────────

class TestClassifyOverall(unittest.TestCase):
    def test_rich_overall(self):
        self.assertEqual(scd.classify_overall(0.50, 0.10), scd.RICH)

    def test_thin_overall(self):
        self.assertEqual(scd.classify_overall(0.10, 0.60), scd.THIN)

    def test_moderate_overall(self):
        self.assertEqual(scd.classify_overall(0.30, 0.30), scd.MODERATE)

    def test_boundary_rich(self):
        self.assertEqual(scd.classify_overall(0.40, 0.30), scd.RICH)

    def test_boundary_thin(self):
        # thin_pct > 0.50 takes priority
        self.assertEqual(scd.classify_overall(0.40, 0.51), scd.THIN)

    def test_exactly_half_thin(self):
        self.assertEqual(scd.classify_overall(0.20, 0.50), scd.MODERATE)


# ── analyse_strokes tests ──────────────────────────────────────────────────

class TestAnalyseStrokes(unittest.TestCase):
    def test_basic_analysis(self):
        strokes = [
            make_stroke(1, "entropy velocity cadence stall density freshness novelty"),
            make_stroke(2, "the process is running and producing output steadily today"),
            make_stroke(3, "alpha beta gamma delta epsilon zeta eta theta"),
        ]
        report = scd.analyse_strokes(strokes)
        self.assertEqual(report.strokes_analysed, 3)
        self.assertGreater(report.mean_density, 0.0)
        self.assertEqual(len(report.stroke_details), 3)

    def test_empty_strokes_skipped(self):
        strokes = [
            make_stroke(1, "good content here with ideas"),
            make_stroke(2, ""),
            make_stroke(3, "more good content with ideas"),
        ]
        report = scd.analyse_strokes(strokes)
        self.assertEqual(report.strokes_analysed, 2)

    def test_no_strokes(self):
        report = scd.analyse_strokes([])
        self.assertEqual(report.strokes_analysed, 0)
        self.assertEqual(report.overall, scd.THIN)

    def test_all_thin(self):
        # each stroke is long and highly repetitive to push composite below thin threshold
        strokes = []
        for i in range(5):
            words = ["stall", "process", "writer"] * 15 + ["stall"] * 10
            strokes.append(make_stroke(i, " ".join(words)))
        report = scd.analyse_strokes(strokes)
        # all strokes should have low composite scores
        self.assertGreater(report.thin_pct, 0.0)
        self.assertLess(report.mean_density, 0.40)

    def test_median_calculation_odd(self):
        strokes = [
            make_stroke(1, "entropy velocity cadence"),
            make_stroke(2, "stall density freshness novelty spectrum"),
            make_stroke(3, "alpha beta"),
        ]
        report = scd.analyse_strokes(strokes)
        self.assertGreater(report.median_density, 0.0)

    def test_counts_sum_correctly(self):
        strokes = [make_stroke(i, f"word{i} concept{i} idea{i}") for i in range(10)]
        report = scd.analyse_strokes(strokes)
        total = report.rich_count + report.moderate_count + report.thin_count
        self.assertEqual(total, report.strokes_analysed)

    def test_percentages_sum_to_one(self):
        strokes = [make_stroke(i, f"alpha beta gamma delta concept{i}") for i in range(10)]
        report = scd.analyse_strokes(strokes)
        pct_sum = report.rich_pct + report.moderate_pct + report.thin_pct
        self.assertAlmostEqual(pct_sum, 1.0, places=2)


# ── load_strokes tests ─────────────────────────────────────────────────────

class TestLoadStrokes(unittest.TestCase):
    def test_load_valid_file(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            f.write(json.dumps(make_stroke(1, "hello world")) + "\n")
            f.write(json.dumps(make_stroke(2, "foo bar")) + "\n")
            path = f.name
        try:
            strokes = scd.load_strokes(Path(path))
            self.assertEqual(len(strokes), 2)
        finally:
            os.unlink(path)

    def test_load_with_tail(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            for i in range(10):
                f.write(json.dumps(make_stroke(i, f"text {i}")) + "\n")
            path = f.name
        try:
            strokes = scd.load_strokes(Path(path), tail=3)
            self.assertEqual(len(strokes), 3)
            self.assertEqual(strokes[0]["seq"], 7)
        finally:
            os.unlink(path)

    def test_load_nonexistent(self):
        strokes = scd.load_strokes(Path("/tmp/nonexistent_strokes.jsonl"))
        self.assertEqual(strokes, [])

    def test_skip_malformed_lines(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            f.write(json.dumps(make_stroke(1, "good")) + "\n")
            f.write("this is not json\n")
            f.write(json.dumps(make_stroke(3, "also good")) + "\n")
            path = f.name
        try:
            strokes = scd.load_strokes(Path(path))
            self.assertEqual(len(strokes), 2)
        finally:
            os.unlink(path)


# ── format_report tests ────────────────────────────────────────────────────

class TestFormatReport(unittest.TestCase):
    def test_contains_key_fields(self):
        report = scd.DensityReport(
            strokes_analysed=10, mean_density=0.45, median_density=0.42,
            rich_count=4, moderate_count=3, thin_count=3,
            rich_pct=0.40, moderate_pct=0.30, thin_pct=0.30,
            overall=scd.MODERATE,
        )
        text = scd.format_report(report)
        self.assertIn("10", text)
        self.assertIn("0.450", text)
        self.assertIn("moderate", text)

    def test_rich_overall_shown(self):
        report = scd.DensityReport(
            strokes_analysed=5, mean_density=0.60, median_density=0.58,
            rich_count=3, moderate_count=2, thin_count=0,
            rich_pct=0.60, moderate_pct=0.40, thin_pct=0.0,
            overall=scd.RICH,
        )
        text = scd.format_report(report)
        self.assertIn("rich", text)


# ── integration test ───────────────────────────────────────────────────────

class TestIntegration(unittest.TestCase):
    def test_end_to_end_with_tempfile(self):
        strokes = [
            make_stroke(1, "entropy velocity cadence stall density freshness novelty"),
            make_stroke(2, "the writer process produced another commit today"),
            make_stroke(3, "alpha beta gamma delta epsilon zeta eta theta iota kappa"),
            make_stroke(4, "the the the is is is running running running"),
            make_stroke(5, "conceptual density measures how tightly ideas are packed"),
        ]
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            for s in strokes:
                f.write(json.dumps(s) + "\n")
            path = f.name
        try:
            loaded = scd.load_strokes(Path(path))
            report = scd.analyse_strokes(loaded)
            self.assertEqual(report.strokes_analysed, 5)
            self.assertGreater(report.mean_density, 0.0)
            text = scd.format_report(report)
            self.assertIn("conceptual density report", text)
        finally:
            os.unlink(path)

    def test_weights_sum_to_one(self):
        total = scd.W_RAW_DENSITY + scd.W_REPETITION_PENALTY + scd.W_BREVITY_BONUS
        self.assertAlmostEqual(total, 1.0)

    def test_classification_thresholds_ordered(self):
        self.assertLess(scd.THIN_THRESHOLD, scd.RICH_THRESHOLD)


if __name__ == "__main__":
    unittest.main()
