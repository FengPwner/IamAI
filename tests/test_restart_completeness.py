#!/usr/bin/env python3
"""tests for iamai.restart_completeness — restart effectiveness scoring.

covers:
  - classification thresholds
  - each dimension scorer independently
  - process survival with various alive/dead configurations
  - first stroke latency across all thresholds
  - first commit health (ok/dirty/failed/absent)
  - restall absence scoring
  - cadence return ratio scoring
  - full score_restart pipeline
  - completeness_report formatting
  - completeness_json serialization
  - CLI integration
  - edge cases (empty inputs, None values, boundary values)

written by QwenGo during caretaker visit 893, 2026-12-19
"""

import json
import subprocess
import sys

import pytest

from iamai.restart_completeness import (
    CADENCE_RATIO_ACCEPTABLE,
    CADENCE_RATIO_EXCELLENT,
    CADENCE_RATIO_GOOD,
    CLEAN_THRESHOLD,
    DEGRADED_THRESHOLD,
    FIRST_STROKE_ACCEPTABLE,
    FIRST_STROKE_EXCELLENT,
    FIRST_STROKE_GOOD,
    FIRST_STROKE_SLOW,
    MOSTLY_COMPLETE_THRESHOLD,
    PARTIAL_THRESHOLD,
    CompletenessResult,
    DimensionScore,
    classify,
    completeness_json,
    completeness_report,
    score_cadence_return,
    score_first_commit,
    score_first_stroke,
    score_process_survival,
    score_restart,
    score_restall_absence,
)


# =========================================================================
# classify
# =========================================================================

class TestClassify:
    def test_clean(self):
        assert classify(80) == "clean"
        assert classify(100) == "clean"

    def test_mostly_complete(self):
        assert classify(60) == "mostly_complete"
        assert classify(79) == "mostly_complete"

    def test_partial(self):
        assert classify(40) == "partial"
        assert classify(59) == "partial"

    def test_degraded(self):
        assert classify(20) == "degraded"
        assert classify(39) == "degraded"

    def test_failed(self):
        assert classify(0) == "failed"
        assert classify(19) == "failed"

    def test_boundary_values(self):
        """Ensure thresholds are inclusive at lower bound."""
        assert classify(CLEAN_THRESHOLD) == "clean"
        assert classify(MOSTLY_COMPLETE_THRESHOLD) == "mostly_complete"
        assert classify(PARTIAL_THRESHOLD) == "partial"
        assert classify(DEGRADED_THRESHOLD) == "degraded"


# =========================================================================
# DimensionScore
# =========================================================================

class TestDimensionScore:
    def test_ratio_full(self):
        d = DimensionScore("test", 20, 20)
        assert d.ratio == 1.0

    def test_ratio_half(self):
        d = DimensionScore("test", 10, 20)
        assert d.ratio == 0.5

    def test_ratio_zero(self):
        d = DimensionScore("test", 0, 20)
        assert d.ratio == 0.0

    def test_ratio_zero_max(self):
        d = DimensionScore("test", 0, 0)
        assert d.ratio == 0.0  # no division by zero

    def test_detail_preserved(self):
        d = DimensionScore("test", 15, detail="custom message")
        assert d.detail == "custom message"


# =========================================================================
# score_process_survival
# =========================================================================

class TestProcessSurvival:
    def test_all_alive(self):
        pids = {100: "writer", 101: "batch"}
        result = score_process_survival(pids, lambda pid: True)
        assert result.score == 20
        assert "all" in result.detail

    def test_majority_alive(self):
        pids = {100: "writer", 101: "batch"}
        # writer alive, batch dead
        result = score_process_survival(pids, lambda pid: pid == 100)
        assert result.score == 10
        assert "batch" in result.detail

    def test_none_alive(self):
        pids = {100: "writer", 101: "batch"}
        result = score_process_survival(pids, lambda pid: False)
        assert result.score == 0

    def test_single_process_alive(self):
        pids = {100: "writer"}
        result = score_process_survival(pids, lambda pid: True)
        assert result.score == 20

    def test_single_process_dead(self):
        pids = {100: "writer"}
        result = score_process_survival(pids, lambda pid: False)
        assert result.score == 0

    def test_empty_pids(self):
        result = score_process_survival({}, lambda pid: True)
        assert result.score == 0

    def test_three_processes_all_alive(self):
        pids = {1: "writer", 2: "batch", 3: "monitor"}
        result = score_process_survival(pids, lambda pid: True)
        assert result.score == 20

    def test_three_processes_one_alive(self):
        """1/3 < 0.5, so should score 0."""
        pids = {1: "writer", 2: "batch", 3: "monitor"}
        result = score_process_survival(pids, lambda pid: pid == 1)
        assert result.score == 0

    def test_three_processes_two_alive(self):
        """2/3 >= 0.5, so should score 10."""
        pids = {1: "writer", 2: "batch", 3: "monitor"}
        result = score_process_survival(pids, lambda pid: pid in (1, 2))
        assert result.score == 10
        assert "monitor" in result.detail


# =========================================================================
# score_first_stroke
# =========================================================================

class TestFirstStroke:
    def test_immediate(self):
        result = score_first_stroke(4)
        assert result.score == 20

    def test_fast(self):
        result = score_first_stroke(15)
        assert result.score == 15

    def test_acceptable(self):
        result = score_first_stroke(60)
        assert result.score == 10

    def test_slow(self):
        result = score_first_stroke(200)
        assert result.score == 5

    def test_too_slow(self):
        result = score_first_stroke(500)
        assert result.score == 0

    def test_none(self):
        result = score_first_stroke(None)
        assert result.score == 0
        assert "no stroke" in result.detail

    def test_boundary_excellent(self):
        """Just under FIRST_STROKE_EXCELLENT threshold."""
        result = score_first_stroke(FIRST_STROKE_EXCELLENT - 1)
        assert result.score == 20

    def test_boundary_excellent_exact(self):
        """At exactly FIRST_STROKE_EXCELLENT, should drop to 15."""
        result = score_first_stroke(FIRST_STROKE_EXCELLENT)
        assert result.score == 15

    def test_boundary_good_exact(self):
        result = score_first_stroke(FIRST_STROKE_GOOD)
        assert result.score == 10

    def test_boundary_acceptable_exact(self):
        result = score_first_stroke(FIRST_STROKE_ACCEPTABLE)
        assert result.score == 5

    def test_zero_seconds(self):
        result = score_first_stroke(0)
        assert result.score == 20

    def test_detail_shows_seconds(self):
        result = score_first_stroke(42)
        assert "42" in result.detail


# =========================================================================
# score_first_commit
# =========================================================================

class TestFirstCommit:
    def test_clean_commit(self):
        result = score_first_commit(ok=True, clean=True)
        assert result.score == 20
        assert "clean" in result.detail

    def test_dirty_commit(self):
        result = score_first_commit(ok=True, clean=False)
        assert result.score == 10
        assert "conflict" in result.detail

    def test_failed_commit(self):
        result = score_first_commit(ok=False)
        assert result.score == 5
        assert "retryable" in result.detail

    def test_no_commit(self):
        result = score_first_commit(ok=None)
        assert result.score == 0
        assert "no commit" in result.detail


# =========================================================================
# score_restall_absence
# =========================================================================

class TestRestallAbsence:
    def test_no_restalls(self):
        result = score_restall_absence(0)
        assert result.score == 20

    def test_one_restall(self):
        result = score_restall_absence(1)
        assert result.score == 10
        assert "1 re-stall" in result.detail

    def test_two_restalls(self):
        result = score_restall_absence(2)
        assert result.score == 0

    def test_many_restalls(self):
        result = score_restall_absence(10)
        assert result.score == 0

    def test_custom_window(self):
        result = score_restall_absence(0, window_seconds=300)
        assert "300" in result.detail


# =========================================================================
# score_cadence_return
# =========================================================================

class TestCadenceReturn:
    def test_excellent(self):
        result = score_cadence_return(0.95)
        assert result.score == 20

    def test_good(self):
        result = score_cadence_return(0.75)
        assert result.score == 15

    def test_acceptable(self):
        result = score_cadence_return(0.55)
        assert result.score == 10

    def test_weak(self):
        result = score_cadence_return(0.30)
        assert result.score == 5

    def test_zero(self):
        result = score_cadence_return(0.0)
        assert result.score == 0

    def test_none(self):
        result = score_cadence_return(None)
        assert result.score == 0

    def test_boundary_excellent(self):
        result = score_cadence_return(CADENCE_RATIO_EXCELLENT)
        assert result.score == 20

    def test_boundary_good(self):
        result = score_cadence_return(CADENCE_RATIO_GOOD)
        assert result.score == 15

    def test_boundary_acceptable(self):
        result = score_cadence_return(CADENCE_RATIO_ACCEPTABLE)
        assert result.score == 10

    def test_negative(self):
        result = score_cadence_return(-0.5)
        assert result.score == 0

    def test_over_one(self):
        """Cadence improved beyond original — still excellent."""
        result = score_cadence_return(1.2)
        assert result.score == 20


# =========================================================================
# score_restart — integration
# =========================================================================

class TestScoreRestart:
    def test_perfect_restart(self):
        """All dimensions maxed out = 100."""
        result = score_restart(
            expected_pids={2144: "writer", 2145: "batch"},
            alive_check=lambda pid: True,
            first_stroke_seconds=4,
            first_commit_ok=True,
            first_commit_clean=True,
            restall_count=0,
            post_cadence_ratio=0.95,
        )
        assert result.total == 100
        assert result.classification == "clean"

    def test_good_restart(self):
        """Minor lag in stroke latency, cadence not fully recovered."""
        result = score_restart(
            expected_pids={2144: "writer", 2145: "batch"},
            alive_check=lambda pid: True,
            first_stroke_seconds=20,
            first_commit_ok=True,
            first_commit_clean=True,
            restall_count=0,
            post_cadence_ratio=0.80,
        )
        # 20 (survival) + 15 (stroke) + 20 (commit) + 20 (restall) + 15 (cadence) = 90
        assert result.classification == "clean"
        assert result.total == 90

    def test_mostly_complete_restart(self):
        """Batch died, commit was dirty — score drops to mostly_complete."""
        result = score_restart(
            expected_pids={2144: "writer", 2145: "batch"},
            alive_check=lambda pid: pid == 2144,  # only writer alive
            first_stroke_seconds=4,
            first_commit_ok=True,
            first_commit_clean=False,
            restall_count=0,
            post_cadence_ratio=0.75,
        )
        # 10 (survival) + 20 (stroke) + 10 (commit) + 20 (restall) + 15 (cadence) = 75
        assert result.classification == "mostly_complete"
        assert result.total == 75

    def test_degraded_restart(self):
        """One process dead, slow stroke, restall."""
        result = score_restart(
            expected_pids={2144: "writer", 2145: "batch"},
            alive_check=lambda pid: pid == 2144,  # batch dead
            first_stroke_seconds=200,
            first_commit_ok=True,
            first_commit_clean=False,
            restall_count=1,
            post_cadence_ratio=0.40,
        )
        assert result.classification in ("partial", "degraded")

    def test_failed_restart(self):
        """Nothing came back."""
        result = score_restart(
            expected_pids={2144: "writer", 2145: "batch"},
            alive_check=lambda pid: False,
            first_stroke_seconds=None,
            first_commit_ok=None,
            restall_count=3,
            post_cadence_ratio=None,
        )
        assert result.total == 0
        assert result.classification == "failed"

    def test_five_dimensions(self):
        result = score_restart(
            expected_pids={1: "w"},
            alive_check=lambda pid: True,
        )
        assert len(result.dimensions) == 5

    def test_dimension_names(self):
        result = score_restart(
            expected_pids={1: "w"},
            alive_check=lambda pid: True,
        )
        names = {d.name for d in result.dimensions}
        assert names == {
            "process_survival",
            "first_stroke_latency",
            "first_commit_health",
            "restall_absence",
            "cadence_return",
        }

    def test_custom_observation_window(self):
        result = score_restart(
            expected_pids={1: "w"},
            alive_check=lambda pid: True,
            restall_count=0,
            observation_window=120,
        )
        restall_dim = next(d for d in result.dimensions if d.name == "restall_absence")
        assert "120" in restall_dim.detail


# =========================================================================
# CompletenessResult
# =========================================================================

class TestCompletenessResult:
    def test_auto_total(self):
        dims = [DimensionScore("a", 10), DimensionScore("b", 15)]
        result = CompletenessResult(dimensions=dims)
        assert result.total == 25

    def test_explicit_total(self):
        dims = [DimensionScore("a", 10)]
        result = CompletenessResult(dimensions=dims, total=50)
        assert result.total == 50  # explicit wins

    def test_auto_classification(self):
        dims = [DimensionScore("a", 20)] * 5
        result = CompletenessResult(dimensions=dims)
        assert result.classification == "clean"


# =========================================================================
# completeness_report
# =========================================================================

class TestCompletenessReport:
    def test_report_contains_score(self):
        result = score_restart(
            expected_pids={1: "writer"},
            alive_check=lambda pid: True,
            first_stroke_seconds=5,
            first_commit_ok=True,
            restall_count=0,
            post_cadence_ratio=0.95,
        )
        report = completeness_report(result)
        assert "100/100" in report
        assert "clean" in report

    def test_report_contains_dimensions(self):
        result = score_restart(
            expected_pids={1: "w"},
            alive_check=lambda pid: True,
        )
        report = completeness_report(result)
        assert "process_survival" in report
        assert "first_stroke_latency" in report
        assert "first_commit_health" in report
        assert "restall_absence" in report
        assert "cadence_return" in report

    def test_report_contains_remedy(self):
        result = score_restart(
            expected_pids={1: "w"},
            alive_check=lambda pid: False,
        )
        report = completeness_report(result)
        assert "remedy" in report

    def test_report_bar_length(self):
        """Bar should always be 20 characters."""
        result = score_restart(
            expected_pids={1: "w"},
            alive_check=lambda pid: True,
        )
        report = completeness_report(result)
        for line in report.split("\n"):
            if "[" in line and "]" in line:
                bar = line.split("[")[1].split("]")[0]
                assert len(bar) == 20


# =========================================================================
# completeness_json
# =========================================================================

class TestCompletenessJson:
    def test_valid_json(self):
        result = score_restart(
            expected_pids={1: "w"},
            alive_check=lambda pid: True,
        )
        data = json.loads(completeness_json(result))
        assert "total" in data
        assert "classification" in data
        assert "dimensions" in data

    def test_json_dimensions_count(self):
        result = score_restart(
            expected_pids={1: "w"},
            alive_check=lambda pid: True,
        )
        data = json.loads(completeness_json(result))
        assert len(data["dimensions"]) == 5

    def test_json_dimension_fields(self):
        result = score_restart(
            expected_pids={1: "w"},
            alive_check=lambda pid: True,
        )
        data = json.loads(completeness_json(result))
        for dim in data["dimensions"]:
            assert "name" in dim
            assert "score" in dim
            assert "max_score" in dim
            assert "detail" in dim

    def test_json_remedy_present(self):
        result = score_restart(
            expected_pids={1: "w"},
            alive_check=lambda pid: True,
        )
        data = json.loads(completeness_json(result))
        assert len(data["remedy"]) > 0


# =========================================================================
# CLI
# =========================================================================

class TestCLI:
    def test_cli_help(self):
        proc = subprocess.run(
            [sys.executable, "-m", "iamai.restart_completeness", "--help"],
            capture_output=True, text=True,
        )
        assert proc.returncode == 0
        assert "restart completeness" in proc.stdout

    def test_cli_with_pids(self):
        """Use our own PID as the alive process."""
        import os
        my_pid = os.getpid()
        proc = subprocess.run(
            [
                sys.executable, "-m", "iamai.restart_completeness",
                "--pids", str(my_pid),
                "--names", "self",
                "--first-stroke", "3",
                "--commit-ok",
                "--restalls", "0",
                "--cadence-ratio", "0.95",
            ],
            capture_output=True, text=True,
        )
        assert proc.returncode == 0
        assert "clean" in proc.stdout

    def test_cli_json_output(self):
        import os
        my_pid = os.getpid()
        proc = subprocess.run(
            [
                sys.executable, "-m", "iamai.restart_completeness",
                "--pids", str(my_pid),
                "--names", "self",
                "--first-stroke", "3",
                "--commit-ok",
                "--cadence-ratio", "0.95",
                "--json",
            ],
            capture_output=True, text=True,
        )
        assert proc.returncode == 0
        data = json.loads(proc.stdout)
        assert "total" in data

    def test_cli_failed_exit_code(self):
        """Dead PID should produce a low score and exit 1."""
        proc = subprocess.run(
            [
                sys.executable, "-m", "iamai.restart_completeness",
                "--pids", "999999999",
                "--names", "ghost",
            ],
            capture_output=True, text=True,
        )
        assert proc.returncode == 1
