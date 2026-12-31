"""Tests for tools/git_preflight_surgery.py — pre-surgery git checks.

Caretaker visit 950 identified a cascade failure pattern: stale index.lock,
stale rebase-merge, corrupt index, detached HEAD, and push rejection each
compounding the next. This module tests that the preflight tool detects
and resolves each layer in the correct order.
"""

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"
PREFLIGHT = TOOLS_DIR / "git_preflight_surgery.py"


def _make_repo(tmp_path: Path) -> Path:
    """Create a minimal git repo with an initial commit."""
    repo = tmp_path / "test_repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, capture_output=True, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@test.local"],
        cwd=repo, capture_output=True, check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=repo, capture_output=True, check=True,
    )
    (repo / "file.txt").write_text("hello\n")
    subprocess.run(["git", "add", "."], cwd=repo, capture_output=True, check=True)
    subprocess.run(
        ["git", "commit", "-m", "initial"],
        cwd=repo, capture_output=True, check=True,
    )
    return repo


def _create_stale_lock(repo: Path, age: float = 200) -> Path:
    """Create a stale .git/index.lock."""
    lock = repo / ".git" / "index.lock"
    lock.write_text("")
    now = time.time()
    os.utime(lock, (now - age, now - age))
    return lock


def _create_stale_rebase(repo: Path) -> Path:
    """Create a stale .git/rebase-merge/ with empty todo."""
    rebase_dir = repo / ".git" / "rebase-merge"
    rebase_dir.mkdir(parents=True)
    (rebase_dir / "git-rebase-todo").write_text("")
    return rebase_dir


def _corrupt_index(repo: Path) -> None:
    """Write a truncated index file."""
    index = repo / ".git" / "index"
    index.write_bytes(b"DIRC\x00\x00\x00\x02\x00\x00")


def _detach_head(repo: Path) -> None:
    """Detach HEAD from the current branch."""
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo, capture_output=True, text=True, check=True,
    )
    sha = result.stdout.strip()
    subprocess.run(
        ["git", "checkout", sha],
        cwd=repo, capture_output=True, check=True,
    )


# ---------------------------------------------------------------------------
# import the module under test
# ---------------------------------------------------------------------------

import sys
sys.path.insert(0, str(TOOLS_DIR))

from git_preflight_surgery import (
    SurgeryReport,
    check_lock,
    check_rebase_state,
    check_index,
    check_head,
    preflight,
    REPO,
)


# ---------------------------------------------------------------------------
# SurgeryReport
# ---------------------------------------------------------------------------


class TestSurgeryReport:
    def test_empty_is_ok(self):
        r = SurgeryReport()
        assert r.ok is True
        assert r.to_dict()["ok"] is True

    def test_findings_stay_ok(self):
        r = SurgeryReport()
        r.found("something interesting")
        assert r.ok is True
        assert len(r.to_dict()["findings"]) == 1

    def test_errors_break_ok(self):
        r = SurgeryReport()
        r.failed("something bad")
        assert r.ok is False
        assert len(r.to_dict()["errors"]) == 1

    def test_actions_tracked(self):
        r = SurgeryReport()
        r.did("fixed something")
        assert r.ok is True
        assert len(r.to_dict()["actions"]) == 1

    def test_to_dict_structure(self):
        r = SurgeryReport()
        r.found("f1")
        r.did("a1")
        r.failed("e1")
        d = r.to_dict()
        assert "ok" in d
        assert "findings" in d
        assert "actions" in d
        assert "errors" in d


# ---------------------------------------------------------------------------
# check_lock
# ---------------------------------------------------------------------------


class TestCheckLock:
    def test_no_lock(self, tmp_path):
        repo = _make_repo(tmp_path)
        r = SurgeryReport()
        # Monkey-patch REPO for this test
        import git_preflight_surgery as gps
        original = gps.REPO
        gps.REPO = repo
        try:
            check_lock(r)
            assert r.ok is True
            assert len(r.findings) == 0
        finally:
            gps.REPO = original

    def test_stale_lock_detected(self, tmp_path):
        repo = _make_repo(tmp_path)
        lock = _create_stale_lock(repo, age=200)

        import git_preflight_surgery as gps
        original = gps.REPO
        gps.REPO = repo
        try:
            r = SurgeryReport()
            check_lock(r, dry_run=True)
            assert any("stale index.lock" in f for f in r.findings)
            assert lock.exists()  # dry-run does not remove
        finally:
            gps.REPO = original

    def test_stale_lock_removed(self, tmp_path):
        repo = _make_repo(tmp_path)
        lock = _create_stale_lock(repo, age=200)

        import git_preflight_surgery as gps
        original = gps.REPO
        gps.REPO = repo
        try:
            r = SurgeryReport()
            check_lock(r, dry_run=False)
            assert not lock.exists()
            assert any("removed" in a for a in r.actions)
        finally:
            gps.REPO = original

    def test_fresh_lock_not_removed(self, tmp_path):
        repo = _make_repo(tmp_path)
        lock = _create_stale_lock(repo, age=10)  # only 10s old

        import git_preflight_surgery as gps
        original = gps.REPO
        gps.REPO = repo
        try:
            r = SurgeryReport()
            check_lock(r, dry_run=False)
            assert lock.exists()  # fresh lock should not be removed
            assert any("fresh" in f for f in r.findings)
        finally:
            gps.REPO = original


# ---------------------------------------------------------------------------
# check_rebase_state
# ---------------------------------------------------------------------------


class TestCheckRebaseState:
    def test_no_rebase_dir(self, tmp_path):
        repo = _make_repo(tmp_path)

        import git_preflight_surgery as gps
        original = gps.REPO
        gps.REPO = repo
        try:
            r = SurgeryReport()
            check_rebase_state(r)
            assert r.ok is True
            assert len(r.findings) == 0
        finally:
            gps.REPO = original

    def test_stale_rebase_detected(self, tmp_path):
        repo = _make_repo(tmp_path)
        rebase_dir = _create_stale_rebase(repo)

        import git_preflight_surgery as gps
        original = gps.REPO
        gps.REPO = repo
        try:
            r = SurgeryReport()
            check_rebase_state(r, dry_run=True)
            assert any("stale rebase-merge" in f for f in r.findings)
            assert rebase_dir.exists()  # dry-run does not remove
        finally:
            gps.REPO = original

    def test_stale_rebase_removed(self, tmp_path):
        repo = _make_repo(tmp_path)
        rebase_dir = _create_stale_rebase(repo)

        import git_preflight_surgery as gps
        original = gps.REPO
        gps.REPO = repo
        try:
            r = SurgeryReport()
            check_rebase_state(r, dry_run=False)
            assert not rebase_dir.exists()
            assert any("removed" in a for a in r.actions)
        finally:
            gps.REPO = original


# ---------------------------------------------------------------------------
# check_index
# ---------------------------------------------------------------------------


class TestCheckIndex:
    def test_healthy_index(self, tmp_path):
        repo = _make_repo(tmp_path)

        import git_preflight_surgery as gps
        original = gps.REPO
        gps.REPO = repo
        try:
            r = SurgeryReport()
            check_index(r)
            assert r.ok is True
        finally:
            gps.REPO = original

    def test_corrupt_index_detected(self, tmp_path):
        repo = _make_repo(tmp_path)
        _corrupt_index(repo)

        import git_preflight_surgery as gps
        original = gps.REPO
        gps.REPO = repo
        try:
            r = SurgeryReport()
            check_index(r, dry_run=True)
            assert any("corrupt index" in f for f in r.findings)
        finally:
            gps.REPO = original


# ---------------------------------------------------------------------------
# check_head
# ---------------------------------------------------------------------------


class TestCheckHead:
    def test_attached_head(self, tmp_path):
        repo = _make_repo(tmp_path)

        import git_preflight_surgery as gps
        original = gps.REPO
        gps.REPO = repo
        try:
            r = SurgeryReport()
            check_head(r)
            assert r.ok is True
            assert len(r.findings) == 0
        finally:
            gps.REPO = original

    def test_detached_head_detected(self, tmp_path):
        repo = _make_repo(tmp_path)
        _detach_head(repo)

        import git_preflight_surgery as gps
        original = gps.REPO
        gps.REPO = repo
        try:
            r = SurgeryReport()
            check_head(r, dry_run=True)
            assert any("detached" in f for f in r.findings)
        finally:
            gps.REPO = original

    def test_detached_head_reattached(self, tmp_path):
        repo = _make_repo(tmp_path)
        _detach_head(repo)

        import git_preflight_surgery as gps
        original = gps.REPO
        gps.REPO = repo
        try:
            r = SurgeryReport()
            check_head(r, dry_run=False)
            assert any("reattached" in a for a in r.actions)
            # Verify HEAD is now attached
            result = subprocess.run(
                ["git", "symbolic-ref", "HEAD"],
                cwd=repo, capture_output=True, text=True,
            )
            assert result.returncode == 0
        finally:
            gps.REPO = original


# ---------------------------------------------------------------------------
# preflight integration
# ---------------------------------------------------------------------------


class TestPreflight:
    def test_clean_repo_passes(self, tmp_path):
        repo = _make_repo(tmp_path)

        import git_preflight_surgery as gps
        original = gps.REPO
        gps.REPO = repo
        try:
            r = preflight(dry_run=False)
            assert r.ok is True
        finally:
            gps.REPO = original

    def test_multiple_issues_detected(self, tmp_path):
        repo = _make_repo(tmp_path)
        _create_stale_lock(repo, age=200)
        _create_stale_rebase(repo)

        import git_preflight_surgery as gps
        original = gps.REPO
        gps.REPO = repo
        try:
            r = preflight(dry_run=True)
            assert len(r.findings) >= 2
        finally:
            gps.REPO = original

    def test_dry_run_no_side_effects(self, tmp_path):
        repo = _make_repo(tmp_path)
        lock = _create_stale_lock(repo, age=200)
        rebase_dir = _create_stale_rebase(repo)

        import git_preflight_surgery as gps
        original = gps.REPO
        gps.REPO = repo
        try:
            r = preflight(dry_run=True)
            assert lock.exists()
            assert rebase_dir.exists()
        finally:
            gps.REPO = original
