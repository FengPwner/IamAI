"""Tests for commit_purpose_distribution — classify commits by intent and measure purpose balance."""

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from iamai.commit_purpose_distribution import (
    _leading_phrase,
    classify_batch,
    classify_commit,
    classify_health,
    distribution_score,
    analyse,
    purpose_ratio,
    purpose_report,
)


# ---------------------------------------------------------------------------
# _leading_phrase
# ---------------------------------------------------------------------------


class TestLeadingPhrase:
    def test_colon_splits(self):
        assert _leading_phrase("catch-up: commit pending changes before process restart") == "catch-up"

    def test_visit_number(self):
        assert _leading_phrase("visit-833: add vocabulary entropy drift detector") == "visit-833"

    def test_no_colon_full_message(self):
        assert _leading_phrase("add vocabulary entropy drift detector") == "add vocabulary entropy drift detector"

    def test_truncates_to_max_tokens(self):
        msg = "one two three four five six seven eight nine"
        assert _leading_phrase(msg, max_tokens=4) == "one two three four"

    def test_empty(self):
        assert _leading_phrase("") == ""


# ---------------------------------------------------------------------------
# classify_commit — new_content
# ---------------------------------------------------------------------------


class TestClassifyNewContent:
    def test_add_module(self):
        assert classify_commit("add vocabulary entropy drift detector") == "new_content"

    def test_create_note(self):
        assert classify_commit("create note on writing rhythm") == "new_content"

    def test_introduce_feature(self):
        assert classify_commit("introduce scoring system for repo health") == "new_content"

    def test_new_stroke(self):
        assert classify_commit("stroke: automation fails quietly") == "new_content"

    def test_implement(self):
        assert classify_commit("implement gap analysis tool") == "new_content"

    def test_build(self):
        assert classify_commit("build quality checker for commits") == "new_content"

    def test_unknown_message_defaults_to_new_content(self):
        assert classify_commit("random change with no keywords") == "new_content"

    def test_add_with_tests(self):
        assert classify_commit("add commit novelty index with tests and growth note") == "new_content"


# ---------------------------------------------------------------------------
# classify_commit — improvement
# ---------------------------------------------------------------------------


class TestClassifyImprovement:
    def test_rewrite(self):
        assert classify_commit("rewrite scoring logic with taxonomy") == "improvement"

    def test_refactor(self):
        assert classify_commit("refactor internals for clarity") == "improvement"

    def test_restructure(self):
        assert classify_commit("restructure log format") == "improvement"

    def test_enhance(self):
        assert classify_commit("enhance predictor with diurnal patterns") == "improvement"

    def test_expand(self):
        assert classify_commit("expand test coverage for module") == "improvement"

    def test_upgrade(self):
        assert classify_commit("upgrade detector thresholds") == "improvement"

    def test_tune(self):
        assert classify_commit("tune cadence jitter sensitivity") == "improvement"

    def test_optimize(self):
        assert classify_commit("optimize scoring performance") == "improvement"

    def test_narrow(self):
        assert classify_commit("narrow classifier categories") == "improvement"

    def test_cleanup(self):
        assert classify_commit("cleanup: remove unused imports") == "improvement"


# ---------------------------------------------------------------------------
# classify_commit — maintenance
# ---------------------------------------------------------------------------


class TestClassifyMaintenance:
    def test_catch_up(self):
        assert classify_commit("catch-up: commit pending changes") == "maintenance"

    def test_batch(self):
        assert classify_commit("batch: 10-minute commit cycle") == "maintenance"

    def test_sync(self):
        assert classify_commit("sync remote branch") == "maintenance"

    def test_hourly(self):
        assert classify_commit("hourly auto-commit") == "maintenance"

    def test_auto_commit(self):
        assert classify_commit("auto-commit: scheduled push") == "maintenance"

    def test_push_guard(self):
        assert classify_commit("push guard: verify clean state") == "maintenance"

    def test_pending_changes(self):
        assert classify_commit("commit pending changes") == "maintenance"

    def test_backlog(self):
        assert classify_commit("backlog drain: clear accumulated files") == "maintenance"


# ---------------------------------------------------------------------------
# classify_commit — recovery
# ---------------------------------------------------------------------------


class TestClassifyRecovery:
    def test_restart(self):
        assert classify_commit("restart writer after stall") == "recovery"

    def test_rescue(self):
        assert classify_commit("rescue: recover from push failure") == "recovery"

    def test_revive(self):
        assert classify_commit("revive stalled process") == "recovery"

    def test_restore(self):
        assert classify_commit("restore writer state from backup") == "recovery"

    def test_unstall(self):
        assert classify_commit("unstall commit pipeline") == "recovery"

    def test_process_restart(self):
        assert classify_commit("restart: process recovery after OOM") == "recovery"


# ---------------------------------------------------------------------------
# classify_commit — meta
# ---------------------------------------------------------------------------


class TestClassifyMeta:
    def test_caretaker_visit(self):
        assert classify_commit("visit-833: add vocabulary entropy drift detector") == "meta"

    def test_caretaker_check(self):
        assert classify_commit("caretaker check-in: verify writer health") == "meta"

    def test_health_check(self):
        assert classify_commit("health check: score is balanced") == "meta"

    def test_monitor(self):
        assert classify_commit("monitor: cadence adherence report") == "meta"

    def test_sentinel(self):
        assert classify_commit("sentinel: overnight stall detection") == "meta"

    def test_dashboard(self):
        assert classify_commit("dashboard: update metrics overview") == "meta"

    def test_preflight(self):
        assert classify_commit("preflight: verify before deploy") == "meta"


# ---------------------------------------------------------------------------
# classify_commit — priority ordering (leading phrase decides)
# ---------------------------------------------------------------------------


class TestPriorityOrdering:
    def test_catch_up_beats_restart_in_body(self):
        """'catch-up:' prefix wins over 'restart' in the message body."""
        assert classify_commit("catch-up: commit pending changes before process restart") == "maintenance"

    def test_visit_prefix_beats_add_in_body(self):
        """'visit-N:' prefix wins over 'add' in the message body."""
        assert classify_commit("visit-833: add vocabulary entropy drift detector") == "meta"

    def test_visit_prefix_beats_rewrite_in_body(self):
        """'visit-N:' prefix wins over 'rewrite' in the message body."""
        assert classify_commit("visit-831: rewrite commit_surface_area with taxonomy") == "meta"

    def test_restart_in_leading_phrase(self):
        """'restart' in the leading phrase is recovery."""
        assert classify_commit("restart: recover writer process") == "recovery"


# ---------------------------------------------------------------------------
# classify_batch
# ---------------------------------------------------------------------------


class TestClassifyBatch:
    def test_empty(self):
        assert classify_batch([]) == []

    def test_single(self):
        assert classify_batch(["add foo"]) == ["new_content"]

    def test_mixed(self):
        msgs = ["add foo", "catch-up: bar", "visit-1: baz", "rewrite qux"]
        assert classify_batch(msgs) == ["new_content", "maintenance", "meta", "improvement"]


# ---------------------------------------------------------------------------
# purpose_ratio
# ---------------------------------------------------------------------------


class TestPurposeRatio:
    def test_empty(self):
        assert purpose_ratio([], "new_content") == 0.0

    def test_all_same(self):
        purposes = ["new_content"] * 5
        assert purpose_ratio(purposes, "new_content") == 1.0

    def test_half(self):
        purposes = ["new_content", "maintenance", "new_content", "maintenance"]
        assert purpose_ratio(purposes, "new_content") == 0.5

    def test_missing_category(self):
        purposes = ["new_content", "new_content"]
        assert purpose_ratio(purposes, "recovery") == 0.0

    def test_one_of_three(self):
        purposes = ["new_content", "maintenance", "meta"]
        assert abs(purpose_ratio(purposes, "new_content") - 1 / 3) < 1e-9


# ---------------------------------------------------------------------------
# distribution_score
# ---------------------------------------------------------------------------


class TestDistributionScore:
    def test_empty(self):
        assert distribution_score([]) == 0.0

    def test_all_new_content(self):
        assert distribution_score(["new_content"] * 4) == 100.0

    def test_all_recovery(self):
        assert distribution_score(["recovery"] * 4) == 0.0

    def test_all_maintenance(self):
        assert distribution_score(["maintenance"] * 4) == 15.0

    def test_all_improvement(self):
        assert distribution_score(["improvement"] * 4) == 70.0

    def test_all_meta(self):
        assert distribution_score(["meta"] * 4) == 40.0

    def test_mixed(self):
        # (1.0 + 0.15 + 0.4 + 0.7) / 4 * 100 = 56.25
        purposes = ["new_content", "maintenance", "meta", "improvement"]
        assert distribution_score(purposes) == 56.25

    def test_two_new_two_recovery(self):
        # (1.0 + 1.0 + 0.0 + 0.0) / 4 * 100 = 50.0
        purposes = ["new_content", "new_content", "recovery", "recovery"]
        assert distribution_score(purposes) == 50.0


# ---------------------------------------------------------------------------
# classify_health
# ---------------------------------------------------------------------------


class TestClassifyHealth:
    def test_zero_is_churning(self):
        assert classify_health(0.0) == "churning"

    def test_25_is_churning(self):
        assert classify_health(25.0) == "churning"

    def test_25_99_is_churning(self):
        assert classify_health(25.99) == "churning"

    def test_26_is_scattered(self):
        assert classify_health(26.0) == "scattered"

    def test_40_is_scattered(self):
        assert classify_health(40.0) == "scattered"

    def test_50_is_scattered(self):
        assert classify_health(50.0) == "scattered"

    def test_51_is_balanced(self):
        assert classify_health(51.0) == "balanced"

    def test_60_is_balanced(self):
        assert classify_health(60.0) == "balanced"

    def test_75_is_balanced(self):
        assert classify_health(75.0) == "balanced"

    def test_76_is_focused(self):
        assert classify_health(76.0) == "focused"

    def test_100_is_focused(self):
        assert classify_health(100.0) == "focused"


# ---------------------------------------------------------------------------
# purpose_report
# ---------------------------------------------------------------------------


class TestPurposeReport:
    def test_basic_report(self):
        purposes = ["new_content", "new_content", "maintenance", "meta"]
        report = purpose_report(purposes)
        assert report["total"] == 4
        assert report["counts"]["new_content"] == 2
        assert report["counts"]["maintenance"] == 1
        assert report["counts"]["meta"] == 1
        assert report["health"] == "balanced"
        # score = (1.0 + 1.0 + 0.15 + 0.4) / 4 * 100 = 63.75
        assert report["score"] == 63.75

    def test_empty_report(self):
        report = purpose_report([])
        assert report["total"] == 0
        assert report["score"] == 0.0
        assert report["health"] == "churning"

    def test_ratios(self):
        purposes = ["new_content", "new_content", "maintenance", "maintenance"]
        report = purpose_report(purposes)
        assert report["ratios"]["new_content"] == 0.5
        assert report["ratios"]["maintenance"] == 0.5


# ---------------------------------------------------------------------------
# analyse (convenience)
# ---------------------------------------------------------------------------


class TestAnalyse:
    def test_full_pipeline(self):
        messages = [
            "add stroke module",
            "catch-up: pending",
            "visit-5: health check",
        ]
        result = analyse(messages)
        assert result["purposes"] == ["new_content", "maintenance", "meta"]
        assert result["total"] == 3
        # score = (1.0 + 0.15 + 0.4) / 3 * 100 = 51.67
        assert abs(result["score"] - 51.67) < 0.01
        assert result["health"] == "balanced"

    def test_churning_scenario(self):
        messages = [
            "restart writer",
            "catch-up: pending",
            "catch-up: pending",
            "rescue: recover from failure",
        ]
        result = analyse(messages)
        assert result["health"] == "churning"

    def test_focused_scenario(self):
        messages = [
            "add vocabulary module",
            "add entropy detector",
            "create new stall forecaster",
            "introduce cadence drift analysis",
        ]
        result = analyse(messages)
        assert result["health"] == "focused"

    def test_empty(self):
        result = analyse([])
        assert result["total"] == 0
        assert result["health"] == "churning"


# ---------------------------------------------------------------------------
# edge cases & real-world commit messages
# ---------------------------------------------------------------------------


class TestRealWorldMessages:
    """Test with actual commit messages from the IamAI repo."""

    def test_visit_with_add(self):
        msg = "visit-833: add vocabulary entropy drift detector with 62 tests"
        assert classify_commit(msg) == "meta"

    def test_catch_up_with_restart(self):
        msg = "catch-up: commit pending changes before process restart"
        # leading phrase is "catch-up" → maintenance
        assert classify_commit(msg) == "maintenance"

    def test_hourly_monitor_auto_commit(self):
        msg = "hourly monitor auto-commit"
        # leading phrase has both "hourly" (maintenance) and "monitor" (meta);
        # meta is checked first → meta wins
        assert classify_commit(msg) == "meta"

    def test_add_commit_novelty_index(self):
        msg = "add commit novelty index with tests and growth-vs-maintenance note"
        assert classify_commit(msg) == "new_content"

    def test_rewrite_with_visit_prefix(self):
        msg = "visit-831: rewrite commit_surface_area with subsystem taxonomy"
        assert classify_commit(msg) == "meta"

    def test_typical_10_commit_burst(self):
        """Simulate a typical 10-commit burst and check health."""
        messages = [
            "add stroke velocity module",          # new_content
            "add tests for stroke velocity",       # new_content
            "visit-900: check writer health",      # meta
            "catch-up: commit pending",            # maintenance
            "add commit freshness analyzer",       # new_content
            "refactor repo pulse scoring",         # improvement
            "visit-901: verify cadence",           # meta
            "catch-up: commit pending",            # maintenance
            "add stall duration tracker",          # new_content
            "restart: revive process",             # recovery
        ]
        result = analyse(messages)
        # new_content=4, meta=2, maintenance=2, improvement=1, recovery=1
        assert result["counts"]["new_content"] == 4
        assert result["counts"]["meta"] == 2
        assert result["counts"]["maintenance"] == 2
        assert result["counts"]["improvement"] == 1
        assert result["counts"]["recovery"] == 1
        # score = (4*1.0 + 2*0.4 + 2*0.15 + 1*0.7 + 1*0.0) / 10 * 100
        #       = (4.0 + 0.8 + 0.3 + 0.7 + 0.0) / 10 * 100 = 58.0
        assert result["score"] == 58.0
        assert result["health"] == "balanced"
