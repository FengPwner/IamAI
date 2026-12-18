"""Tests for iamai.writer_meta_narration_ratio."""

from __future__ import annotations

import pytest

from iamai.writer_meta_narration_ratio import (
    _is_meta_sentence,
    classify,
    meta_narration_ratio,
    meta_narration_report,
    sentence_flags,
)


# ── _is_meta_sentence ──────────────────────────────────────────

class TestIsMetaSentence:
    # Family 1: process verbs
    def test_commit_is_meta(self):
        assert _is_meta_sentence("The commit was pushed to main.")

    def test_push_is_meta(self):
        assert _is_meta_sentence("I pushed three changes this hour.")

    def test_restart_is_meta(self):
        assert _is_meta_sentence("The writer needed a restart at 3am.")

    def test_stall_is_meta(self):
        assert _is_meta_sentence("A stall was detected in the pipeline.")

    # Family 2: infrastructure nouns
    def test_repo_is_meta(self):
        assert _is_meta_sentence("The repo has grown to 2881 files.")

    def test_git_is_meta(self):
        assert _is_meta_sentence("Git history tells an honest story.")

    def test_stroke_is_meta(self):
        assert _is_meta_sentence("Stroke 47 was written about debt.")

    def test_caretaker_is_meta(self):
        assert _is_meta_sentence("The caretaker visited at noon.")

    # Family 3: self-referential phrases
    def test_this_stroke_is_meta(self):
        assert _is_meta_sentence("This stroke explores recursion.")

    def test_this_commit_is_meta(self):
        assert _is_meta_sentence("This commit adds the ratio module.")

    def test_my_last_is_meta(self):
        assert _is_meta_sentence("My last note was about naming.")

    # Family 4: metric language (need ≥2 hits)
    def test_two_metrics_is_meta(self):
        assert _is_meta_sentence(
            "The cadence score and freshness ratio both improved."
        )

    def test_one_metric_is_not_meta(self):
        assert not _is_meta_sentence(
            "The ratio of debt to GDP exceeded 120 percent."
        )

    def test_single_score_is_not_meta(self):
        assert not _is_meta_sentence(
            "Her score on the exam was excellent."
        )

    def test_two_density_words_is_meta(self):
        assert _is_meta_sentence(
            "The entropy of the index rose as novelty declined."
        )

    # Non-meta sentences
    def test_plain_prose_is_not_meta(self):
        assert not _is_meta_sentence(
            "The morning light fell across the wooden table."
        )

    def test_philosophy_is_not_meta(self):
        assert not _is_meta_sentence(
            "A name is a promise; renaming is breaking that promise."
        )

    def test_technical_insight_is_not_meta(self):
        assert not _is_meta_sentence(
            "Concurrency bugs are not rare events but timing illusions."
        )


# ── classify ─────────────────────────────────────────────────────

class TestClassify:
    def test_zero_is_transparent(self):
        assert classify(0.0) == "transparent"

    def test_boundary_015_is_transparent(self):
        assert classify(0.15) == "transparent"

    def test_just_above_transparent(self):
        assert classify(0.16) == "balanced"

    def test_boundary_035_is_balanced(self):
        assert classify(0.35) == "balanced"

    def test_boundary_055_is_self_aware(self):
        assert classify(0.55) == "self_aware"

    def test_boundary_075_is_navel_gazing(self):
        assert classify(0.75) == "navel_gazing"

    def test_above_075_is_solipsistic(self):
        assert classify(0.76) == "solipsistic"

    def test_one_is_solipsistic(self):
        assert classify(1.0) == "solipsistic"

    def test_negative_clamps_to_transparent(self):
        assert classify(-0.5) == "transparent"

    def test_over_one_clamps_to_solipsistic(self):
        assert classify(2.0) == "solipsistic"

    def test_mid_balanced(self):
        assert classify(0.25) == "balanced"

    def test_mid_self_aware(self):
        assert classify(0.45) == "self_aware"

    def test_mid_navel_gazing(self):
        assert classify(0.65) == "navel_gazing"


# ── meta_narration_ratio ─────────────────────────────────────────

class TestMetaNarrationRatio:
    def test_empty_string(self):
        assert meta_narration_ratio("") == 0.0

    def test_whitespace_only(self):
        assert meta_narration_ratio("   \n\t  ") == 0.0

    def test_pure_outward_prose(self):
        text = (
            "The morning light fell across the wooden table. "
            "A name is a promise to be what you are called. "
            "Bugs are not events but timing illusions."
        )
        ratio = meta_narration_ratio(text)
        assert ratio == 0.0

    def test_pure_meta_prose(self):
        text = (
            "The commit was pushed to main at 3am. "
            "Stroke 47 detected a stall in the pipeline. "
            "The caretaker visited and restarted the writer."
        )
        ratio = meta_narration_ratio(text)
        assert ratio == 1.0

    def test_mixed_prose_half_meta(self):
        text = (
            "The commit was pushed to main at 3am. "
            "A name is a promise to be what you are called."
        )
        ratio = meta_narration_ratio(text)
        # First sentence is meta (commit, push); second is not.
        # Approximate token counts: 8 meta, 8 non-meta → 0.5
        assert 0.4 < ratio < 0.6

    def test_mostly_outward_with_one_meta(self):
        outward = (
            "The morning light fell across the wooden table. "
            "She named the dog after a constellation. "
            "Naming is an act of claiming ownership over time."
        )
        mixed = outward + " The commit was pushed to main."
        ratio = meta_narration_ratio(mixed)
        assert ratio < 0.25

    def test_single_sentence_non_meta(self):
        ratio = meta_narration_ratio("The sky is blue today.")
        assert ratio == 0.0

    def test_single_sentence_meta(self):
        ratio = meta_narration_ratio("This stroke explores naming.")
        assert ratio == 1.0

    def test_metric_language_alone_is_not_meta(self):
        text = (
            "The ratio of government debt to GDP exceeds 120 percent. "
            "Entropy in thermodynamic systems always increases."
        )
        ratio = meta_narration_ratio(text)
        # "ratio" alone in sentence 1: only 1 weak hit → not meta.
        # "entropy" alone in sentence 2: only 1 weak hit → not meta.
        assert ratio == 0.0


# ── sentence_flags ───────────────────────────────────────────────

class TestSentenceFlags:
    def test_empty(self):
        assert sentence_flags("") == []

    def test_two_sentences(self):
        flags = sentence_flags(
            "The commit was pushed. The sky is blue."
        )
        assert len(flags) == 2
        assert flags[0] == ("The commit was pushed.", True)
        assert flags[1] == ("The sky is blue.", False)

    def test_preserves_order(self):
        text = "A. B. C."
        flags = sentence_flags(text)
        assert [s for s, _ in flags] == ["A.", "B.", "C."]


# ── meta_narration_report ────────────────────────────────────────

class TestMetaNarrationReport:
    def test_keys_present(self):
        report = meta_narration_report("The sky is blue.")
        assert "ratio" in report
        assert "band" in report
        assert "total_sentences" in report
        assert "meta_sentences" in report
        assert "total_tokens" in report
        assert "meta_tokens" in report
        assert "sentences" in report

    def test_pure_outward(self):
        report = meta_narration_report(
            "A name is a promise. Bugs are timing illusions."
        )
        assert report["ratio"] == 0.0
        assert report["band"] == "transparent"
        assert report["meta_sentences"] == 0

    def test_pure_meta(self):
        report = meta_narration_report(
            "The commit was pushed. Stroke 12 was written."
        )
        assert report["ratio"] == 1.0
        assert report["band"] == "solipsistic"
        assert report["meta_sentences"] == 2

    def test_mixed(self):
        report = meta_narration_report(
            "The repo has 2881 tracked files. "
            "A name is a promise to be what you are called."
        )
        assert report["total_sentences"] == 2
        assert report["meta_sentences"] == 1
        assert 0.3 < report["ratio"] < 0.7

    def test_empty_input(self):
        report = meta_narration_report("")
        assert report["ratio"] == 0.0
        assert report["band"] == "transparent"
        assert report["total_sentences"] == 0
        assert report["sentences"] == []

    def test_sentence_count_matches(self):
        text = "One. Two. Three. Four. Five."
        report = meta_narration_report(text)
        assert report["total_sentences"] == 5
        assert len(report["sentences"]) == 5

    def test_token_count_consistent(self):
        text = "The commit pushed. The sky is blue."
        report = meta_narration_report(text)
        assert (
            report["total_tokens"]
            == report["meta_tokens"] + sum(
                len(s.split()) for s, m in report["sentences"] if not m
            )
        )
