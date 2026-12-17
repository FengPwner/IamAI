#!/usr/bin/env python3
"""Tests for commit_origin_classifier.py — commit origin classification."""

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import commit_origin_classifier as coc


# ---------------------------------------------------------------------------
# classify — single message classification
# ---------------------------------------------------------------------------

class TestClassify:
    """classify() maps a commit message to VISIT, CATCH_UP, or ORGANIC."""

    # -- VISIT patterns --

    def test_visit_basic(self):
        assert coc.classify("visit 870: add stroke_length_decay") == "VISIT"

    def test_visit_single_digit(self):
        assert coc.classify("visit 1: initial tooling") == "VISIT"

    def test_visit_large_number(self):
        assert coc.classify("visit 9999: deep maintenance") == "VISIT"

    def test_visit_case_insensitive(self):
        assert coc.classify("Visit 100: something") == "VISIT"

    def test_visit_uppercase(self):
        assert coc.classify("VISIT 42: overhaul metrics") == "VISIT"

    def test_visit_with_extra_text(self):
        msg = "visit 50: add cadence jitter with 15 tests — detects timing irregularity"
        assert coc.classify(msg) == "VISIT"

    # -- CATCH_UP patterns --

    def test_catchup_hyphenated(self):
        assert coc.classify("catch-up: hourly monitor auto-commit") == "CATCH_UP"

    def test_catchup_spaced(self):
        assert coc.classify("catch up: commit pending changes") == "CATCH_UP"

    def test_catchup_before_restart(self):
        msg = "catch-up: commit pending changes before process restart"
        assert coc.classify(msg) == "CATCH_UP"

    def test_catchup_auto_commit(self):
        assert coc.classify("auto-commit: flush writer state") == "CATCH_UP"

    def test_catchup_auto_commit_hyphenated(self):
        assert coc.classify("auto commit: emergency save") == "CATCH_UP"

    def test_catchup_backlog_drain(self):
        assert coc.classify("backlog drain: flush 47 pending files") == "CATCH_UP"

    def test_catchup_emergency(self):
        assert coc.classify("emergency commit: writer going down") == "CATCH_UP"

    def test_catchup_hourly_monitor(self):
        assert coc.classify("hourly monitor auto-commit") == "CATCH_UP"

    def test_catchup_pre_restart_flush(self):
        assert coc.classify("pre-restart flush: save all strokes") == "CATCH_UP"

    def test_catchup_case_insensitive(self):
        assert coc.classify("Catch-Up: something") == "CATCH_UP"

    # -- ORGANIC (default) --

    def test_organic_fix(self):
        assert coc.classify("fix: correct off-by-one in stroke counter") == "ORGANIC"

    def test_organic_docs(self):
        assert coc.classify("docs: update README with new tool list") == "ORGANIC"

    def test_organic_add_file(self):
        assert coc.classify("add writer_fingerprint.py with tests") == "ORGANIC"

    def test_organic_refactor(self):
        assert coc.classify("refactor: extract shared test helpers") == "ORGANIC"

    def test_organic_plain_text(self):
        assert coc.classify("updated some stuff") == "ORGANIC"

    def test_organic_empty_string(self):
        assert coc.classify("") == "ORGANIC"

    def test_organic_none_like(self):
        assert coc.classify("   ") == "ORGANIC"

    def test_organic_unrelated_keyword(self):
        assert coc.classify("implement dark mode toggle") == "ORGANIC"

    # -- Edge: visit vs catch-up priority --

    def test_visit_wins_over_catchup_text(self):
        """A visit message that mentions 'catch-up' still classifies as VISIT."""
        msg = "visit 200: add catch-up detection tool"
        assert coc.classify(msg) == "VISIT"


# ---------------------------------------------------------------------------
# classify_batch
# ---------------------------------------------------------------------------

class TestClassifyBatch:
    def test_empty_list(self):
        assert coc.classify_batch([]) == []

    def test_mixed_messages(self):
        msgs = [
            "visit 100: add tests",
            "catch-up: flush state",
            "fix: typo in docs",
        ]
        result = coc.classify_batch(msgs)
        assert len(result) == 3
        assert result[0]["origin"] == "VISIT"
        assert result[1]["origin"] == "CATCH_UP"
        assert result[2]["origin"] == "ORGANIC"
        assert result[0]["message"] == "visit 100: add tests"

    def test_all_same_type(self):
        msgs = ["fix a", "fix b", "fix c"]
        result = coc.classify_batch(msgs)
        assert all(r["origin"] == "ORGANIC" for r in result)


# ---------------------------------------------------------------------------
# analyze_origins
# ---------------------------------------------------------------------------

class TestAnalyzeOrigins:
    def test_empty_classified(self):
        result = coc.analyze_origins([])
        assert result["total"] == 0
        assert result["health"] == "STAGNANT"
        assert result["top_origin"] == "NONE"

    def test_all_visits(self):
        classified = [{"message": f"visit {i}", "origin": "VISIT"} for i in range(20)]
        result = coc.analyze_origins(classified)
        assert result["total"] == 20
        assert result["visit_count"] == 20
        assert result["visit_ratio"] == 1.0
        assert result["catchup_count"] == 0
        assert result["organic_count"] == 0
        assert result["health"] == "THRIVING"
        assert result["top_origin"] == "VISIT"

    def test_all_catchups(self):
        classified = [
            {"message": "catch-up: flush", "origin": "CATCH_UP"}
            for _ in range(30)
        ]
        result = coc.analyze_origins(classified)
        assert result["catchup_ratio"] == 1.0
        assert result["health"] == "MAINTENANCE_HEAVY"
        assert result["top_origin"] == "CATCH_UP"

    def test_all_organic(self):
        classified = [
            {"message": "fix something", "origin": "ORGANIC"}
            for _ in range(50)
        ]
        result = coc.analyze_origins(classified)
        assert result["organic_ratio"] == 1.0
        assert result["visit_count"] == 0
        assert result["health"] == "STAGNANT"

    def test_thriving_mix(self):
        """≥10% visits, ≤40% catch-ups → THRIVING."""
        classified = (
            [{"message": "visit", "origin": "VISIT"} for _ in range(15)]
            + [{"message": "catch-up", "origin": "CATCH_UP"} for _ in range(30)]
            + [{"message": "fix", "origin": "ORGANIC"} for _ in range(55)]
        )
        result = coc.analyze_origins(classified)
        assert result["total"] == 100
        assert result["visit_count"] == 15
        assert result["catchup_count"] == 30
        assert result["organic_count"] == 55
        assert result["visit_ratio"] == pytest.approx(0.15, abs=0.01)
        assert result["catchup_ratio"] == pytest.approx(0.30, abs=0.01)
        assert result["health"] == "THRIVING"

    def test_balanced_mix(self):
        """5–10% visits, ≤50% catch-ups → BALANCED."""
        classified = (
            [{"message": "visit", "origin": "VISIT"} for _ in range(7)]
            + [{"message": "catch-up", "origin": "CATCH_UP"} for _ in range(40)]
            + [{"message": "fix", "origin": "ORGANIC"} for _ in range(53)]
        )
        result = coc.analyze_origins(classified)
        assert result["health"] == "BALANCED"

    def test_maintenance_heavy(self):
        """Catch-ups > 50% → MAINTENANCE_HEAVY regardless of visits."""
        classified = (
            [{"message": "visit", "origin": "VISIT"} for _ in range(20)]
            + [{"message": "catch-up", "origin": "CATCH_UP"} for _ in range(55)]
            + [{"message": "fix", "origin": "ORGANIC"} for _ in range(25)]
        )
        result = coc.analyze_origins(classified)
        assert result["health"] == "MAINTENANCE_HEAVY"
        assert result["catchup_ratio"] == pytest.approx(0.55, abs=0.01)

    def test_stagnant_low_visits_low_catchups(self):
        """<5% visits and ≤50% catch-ups → STAGNANT."""
        classified = (
            [{"message": "visit", "origin": "VISIT"} for _ in range(2)]
            + [{"message": "catch-up", "origin": "CATCH_UP"} for _ in range(10)]
            + [{"message": "fix", "origin": "ORGANIC"} for _ in range(88)]
        )
        result = coc.analyze_origins(classified)
        assert result["health"] == "STAGNANT"
        assert result["visit_ratio"] == pytest.approx(0.02, abs=0.01)

    def test_ratios_sum_to_one(self):
        """All three ratios should sum to ~1.0."""
        classified = (
            [{"message": "v", "origin": "VISIT"} for _ in range(11)]
            + [{"message": "c", "origin": "CATCH_UP"} for _ in range(33)]
            + [{"message": "o", "origin": "ORGANIC"} for _ in range(56)]
        )
        result = coc.analyze_origins(classified)
        total_ratio = (
            result["visit_ratio"]
            + result["catchup_ratio"]
            + result["organic_ratio"]
        )
        assert total_ratio == pytest.approx(1.0, abs=0.01)

    def test_top_origin_is_most_frequent(self):
        classified = (
            [{"message": "v", "origin": "VISIT"} for _ in range(5)]
            + [{"message": "c", "origin": "CATCH_UP"} for _ in range(20)]
            + [{"message": "o", "origin": "ORGANIC"} for _ in range(75)]
        )
        result = coc.analyze_origins(classified)
        assert result["top_origin"] == "ORGANIC"

    def test_single_commit(self):
        classified = [{"message": "visit 1: start", "origin": "VISIT"}]
        result = coc.analyze_origins(classified)
        assert result["total"] == 1
        assert result["visit_ratio"] == 1.0
        assert result["health"] == "THRIVING"
