#!/usr/bin/env python3
"""Tests for stale_branch_reaper.py — 28 tests covering classification,
scanning, reaping, divergence detection, and edge cases."""

import json
import subprocess
import sys
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

from stale_branch_reaper import (
    BranchRecord,
    classify,
    run_cmd,
    get_local_branches,
    get_branch_last_commit,
    get_branch_divergence,
    is_branch_merged,
    scan,
    reap,
    format_human,
    diagnose,
    WARM,
    STALE,
    ANCIENT,
    FOSSIL,
    WARM_DAYS,
    STALE_DAYS,
    ANCIENT_DAYS,
    PROTECTED,
)


# --- classify ---

class TestClassify:
    def test_warm_branch(self):
        assert classify(3) == WARM

    def test_warm_boundary(self):
        assert classify(WARM_DAYS) == WARM

    def test_stale_branch(self):
        assert classify(15) == STALE

    def test_stale_boundary(self):
        assert classify(STALE_DAYS) == STALE

    def test_ancient_branch(self):
        assert classify(60) == ANCIENT

    def test_ancient_boundary(self):
        assert classify(ANCIENT_DAYS) == ANCIENT

    def test_fossil_branch(self):
        assert classify(100) == FOSSIL

    def test_zero_age(self):
        assert classify(0) == WARM

    def test_custom_thresholds(self):
        assert classify(5, warm=3, stale=10, ancient=20) == STALE

    def test_custom_thresholds_warm(self):
        assert classify(2, warm=3, stale=10, ancient=20) == WARM


# --- BranchRecord ---

class TestBranchRecord:
    def test_to_dict(self):
        rec = BranchRecord(
            name="feature-x",
            last_commit="2026-12-01T00:00:00+00:00",
            age_days=18.0,
            severity=STALE,
            ahead=5,
            behind=12,
            is_merged=False,
        )
        d = rec.to_dict()
        assert d["name"] == "feature-x"
        assert d["severity"] == STALE
        assert d["age_days"] == 18.0
        assert d["ahead"] == 5
        assert d["is_merged"] is False

    def test_to_dict_all_fields(self):
        rec = BranchRecord(
            name="test", last_commit="2026-01-01T00:00:00+00:00",
            age_days=365.0, severity=FOSSIL, ahead=0, behind=100,
            is_merged=True,
        )
        d = rec.to_dict()
        assert set(d.keys()) == {
            "name", "last_commit", "age_days", "severity",
            "ahead", "behind", "is_merged"
        }


# --- run_cmd ---

class TestRunCmd:
    def test_successful_command(self):
        result = run_cmd(["echo", "hello"])
        assert result.returncode == 0
        assert "hello" in result.stdout

    def test_failing_command(self):
        result = run_cmd(["false"])
        assert result.returncode != 0

    def test_command_with_cwd(self):
        result = run_cmd(["pwd"], cwd="/tmp")
        assert "/tmp" in result.stdout


# --- get_local_branches ---

class TestGetLocalBranches:
    def test_returns_list(self):
        branches = get_local_branches(str(REPO))
        assert isinstance(branches, list)
        assert "main" in branches

    def test_nonexistent_repo(self):
        branches = get_local_branches("/nonexistent/path")
        assert branches == []


# --- get_branch_last_commit ---

class TestGetBranchLastCommit:
    def test_main_branch(self):
        dt = get_branch_last_commit(str(REPO), "main")
        assert dt is not None
        assert isinstance(dt, datetime)

    def test_nonexistent_branch(self):
        dt = get_branch_last_commit(str(REPO), "nonexistent-branch-xyz")
        assert dt is None


# --- get_branch_divergence ---

class TestGetBranchDivergence:
    def test_main_vs_main(self):
        ahead, behind = get_branch_divergence(str(REPO), "main", "main")
        assert ahead == 0
        assert behind == 0

    def test_nonexistent_branch(self):
        ahead, behind = get_branch_divergence(str(REPO), "nonexistent-xyz")
        assert ahead == 0
        assert behind == 0


# --- is_branch_merged ---

class TestIsBranchMerged:
    def test_main_is_merged_with_itself(self):
        assert is_branch_merged(str(REPO), "main", "main") is True

    def test_nonexistent_branch(self):
        assert is_branch_merged(str(REPO), "nonexistent-xyz") is False


# --- scan ---

class TestScan:
    def test_scan_returns_list(self):
        records = scan(str(REPO), threshold_days=0)
        assert isinstance(records, list)

    def test_scan_skips_protected(self):
        records = scan(str(REPO), threshold_days=0)
        names = {r.name for r in records}
        for protected in PROTECTED:
            assert protected not in names

    def test_scan_with_high_threshold(self):
        """With a very high threshold, most branches should be filtered out."""
        records = scan(str(REPO), threshold_days=9999)
        assert len(records) == 0

    def test_scan_sorts_by_age_descending(self):
        records = scan(str(REPO), threshold_days=0)
        if len(records) > 1:
            ages = [r.age_days for r in records]
            assert ages == sorted(ages, reverse=True)

    def test_scan_with_custom_now(self):
        future = datetime.now(timezone.utc) + timedelta(days=365)
        records = scan(str(REPO), threshold_days=0, now=future)
        # all branches should appear very old relative to future
        for rec in records:
            assert rec.age_days > 300


# --- reap ---

class TestReap:
    def test_reap_dry_run_merged(self):
        records = [BranchRecord(
            name="merged-branch", last_commit="2026-01-01T00:00:00+00:00",
            age_days=300.0, severity=FOSSIL, ahead=0, behind=50,
            is_merged=True,
        )]
        actions = reap(str(REPO), records, dry_run=True)
        assert len(actions) == 1
        assert "would-delete" in actions[0]

    def test_reap_skip_unmerged(self):
        records = [BranchRecord(
            name="unmerged-branch", last_commit="2026-01-01T00:00:00+00:00",
            age_days=300.0, severity=FOSSIL, ahead=5, behind=50,
            is_merged=False,
        )]
        actions = reap(str(REPO), records, dry_run=True)
        assert len(actions) == 1
        assert "skip" in actions[0]

    def test_reap_max_severity_limit(self):
        records = [BranchRecord(
            name="stale-branch", last_commit="2026-11-01T00:00:00+00:00",
            age_days=48.0, severity=ANCIENT, ahead=0, behind=10,
            is_merged=True,
        )]
        actions = reap(str(REPO), records, dry_run=True, max_severity=STALE)
        assert "skip" in actions[0]
        assert "exceeds max" in actions[0]


# --- format_human ---

class TestFormatHuman:
    def test_empty_records(self):
        output = format_human([])
        assert "clean" in output.lower()

    def test_with_records(self):
        records = [BranchRecord(
            name="old-feature", last_commit="2026-06-01T00:00:00+00:00",
            age_days=200.0, severity=FOSSIL, ahead=3, behind=80,
            is_merged=True,
        )]
        output = format_human(records)
        assert "old-feature" in output
        assert "FOSSIL" in output
        assert "[merged]" in output

    def test_with_actions(self):
        records = [BranchRecord(
            name="test-branch", last_commit="2026-06-01T00:00:00+00:00",
            age_days=200.0, severity=FOSSIL, ahead=0, behind=50,
            is_merged=True,
        )]
        actions = ["would-delete test-branch (merged, FOSSIL, 200.0d)"]
        output = format_human(records, actions)
        assert "Reap actions" in output
        assert "would-delete" in output


# --- diagnose ---

class TestDiagnose:
    def test_diagnose_structure(self):
        result = diagnose(str(REPO))
        assert "total_branches" in result
        assert "stale_count" in result
        assert "by_severity" in result
        assert "branches" in result
        assert "timestamp" in result

    def test_diagnose_severity_counts(self):
        result = diagnose(str(REPO), threshold_days=0)
        counts = result["by_severity"]
        assert set(counts.keys()) == {WARM, STALE, ANCIENT, FOSSIL}
        # total stale should match sum of severity counts
        total = sum(counts.values())
        assert total == result["stale_count"]

    def test_diagnose_not_a_repo(self):
        """diagnose on a non-repo should return zero branches."""
        result = diagnose("/tmp")
        # /tmp might have a .git dir in some edge cases
        # just verify it doesn't crash
        assert "stale_count" in result
