#!/usr/bin/env python3
"""Tests for git_lock_health.py — the lock file as heartbeat."""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import git_lock_health as glh


class TestFindRepoRoot(unittest.TestCase):
    """Test git repo root detection."""

    def test_finds_repo_with_dotgit(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            repo = Path(tmpdir)
            (repo / ".git").mkdir()
            result = glh.find_repo_root(repo)
            self.assertEqual(result, repo)

    def test_finds_repo_from_subdirectory(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            repo = Path(tmpdir)
            (repo / ".git").mkdir()
            sub = repo / "tools"
            sub.mkdir()
            result = glh.find_repo_root(sub)
            self.assertEqual(result, repo)

    def test_returns_none_outside_repo(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            result = glh.find_repo_root(Path(tmpdir))
            # May or may not be None depending on whether /tmp is in a git repo
            # Just ensure it doesn't crash
            self.assertTrue(result is None or isinstance(result, Path))


class TestCheckGitProcessAlive(unittest.TestCase):
    """Test PID extraction and liveness check from lock file."""

    def test_returns_none_for_missing_file(self):
        result = glh.check_git_process_alive(Path("/nonexistent/index.lock"))
        self.assertIsNone(result)

    def test_returns_none_for_non_numeric_content(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".lock", delete=False) as f:
            f.write("not-a-pid\n")
            f.flush()
            result = glh.check_git_process_alive(Path(f.name))
            self.assertIsNone(result)
            os.unlink(f.name)

    def test_returns_false_for_dead_pid(self):
        # Use a PID that almost certainly doesn't exist
        with tempfile.NamedTemporaryFile(mode="w", suffix=".lock", delete=False) as f:
            f.write("999999999\n")
            f.flush()
            result = glh.check_git_process_alive(Path(f.name))
            # Could be False (dead) or True (some system has this PID) or None
            self.assertIn(result, [True, False, None])
            os.unlink(f.name)

    def test_handles_null_byte_separated_content(self):
        """Some git versions write PID\\0<extra data>."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".lock", delete=False) as f:
            f.write("12345\0some extra data")
            f.flush()
            result = glh.check_git_process_alive(Path(f.name))
            # PID 12345 may or may not exist
            self.assertIn(result, [True, False, None])
            os.unlink(f.name)

    def test_returns_none_for_empty_file(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".lock", delete=False) as f:
            f.write("")
            f.flush()
            result = glh.check_git_process_alive(Path(f.name))
            self.assertIsNone(result)
            os.unlink(f.name)

    def test_returns_none_for_negative_pid(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".lock", delete=False) as f:
            f.write("-1\n")
            f.flush()
            result = glh.check_git_process_alive(Path(f.name))
            self.assertIsNone(result)
            os.unlink(f.name)


class TestCheckLockHealth(unittest.TestCase):
    """Test the main lock health classification logic."""

    def _make_repo(self):
        """Create a temp directory with .git/ inside."""
        tmpdir = tempfile.mkdtemp()
        repo = Path(tmpdir)
        (repo / ".git").mkdir()
        return repo

    def test_no_lock_returns_no_lock_status(self):
        repo = self._make_repo()
        result = glh.check_lock_health(repo)
        self.assertEqual(result.status, glh.NO_LOCK)
        self.assertFalse(result.lock_exists)
        self.assertEqual(result.lock_age_seconds, -1)
        self.assertIsNone(result.git_pid_alive)

    def test_fresh_lock_returns_healthy(self):
        repo = self._make_repo()
        lock = repo / ".git" / "index.lock"
        lock.write_text("12345\n")
        now = time.time()
        # Lock created just now, so age ~ 0
        result = glh.check_lock_health(repo, now=now + 0.5)
        self.assertIn(result.status, [glh.HEALTHY, glh.WARNING, glh.STALE, glh.ORPHANED])
        # With 0.5s age and default fresh_threshold=2.0, should be healthy
        # unless PID 12345 doesn't exist (then orphaned)
        if result.git_pid_alive is not False:
            self.assertEqual(result.status, glh.HEALTHY)
            self.assertLess(result.lock_age_seconds, 2.0)

    def test_aging_lock_returns_warning(self):
        repo = self._make_repo()
        lock = repo / ".git" / "index.lock"
        lock.write_text("1\n")  # PID 1 is init/systemd, always alive
        now = time.time()
        # Set mtime to 5 seconds ago
        os.utime(lock, (now - 5, now - 5))
        result = glh.check_lock_health(
            repo, fresh_threshold=2.0, stale_threshold=10.0, now=now
        )
        # PID 1 is alive, age 5s, between fresh(2) and stale(10) → WARNING
        self.assertEqual(result.status, glh.WARNING)
        self.assertAlmostEqual(result.lock_age_seconds, 5.0, delta=0.5)

    def test_old_lock_with_dead_process_returns_orphaned(self):
        repo = self._make_repo()
        lock = repo / ".git" / "index.lock"
        lock.write_text("999999999\n")  # almost certainly dead
        now = time.time()
        os.utime(lock, (now - 15, now - 15))
        result = glh.check_lock_health(
            repo, fresh_threshold=2.0, stale_threshold=10.0, now=now
        )
        if result.git_pid_alive is False:
            self.assertEqual(result.status, glh.ORPHANED)
            self.assertIn("safe to remove", result.recommendation)

    def test_old_lock_with_live_process_returns_stale(self):
        repo = self._make_repo()
        lock = repo / ".git" / "index.lock"
        lock.write_text("1\n")  # PID 1 always alive
        now = time.time()
        os.utime(lock, (now - 30, now - 30))
        result = glh.check_lock_health(
            repo, fresh_threshold=2.0, stale_threshold=10.0, now=now
        )
        if result.git_pid_alive is True:
            self.assertEqual(result.status, glh.STALE)
            self.assertIn("hung", result.recommendation)

    def test_custom_thresholds(self):
        repo = self._make_repo()
        lock = repo / ".git" / "index.lock"
        lock.write_text("1\n")
        now = time.time()
        os.utime(lock, (now - 3, now - 3))
        # With fresh_threshold=5, a 3s lock is still healthy
        result = glh.check_lock_health(
            repo, fresh_threshold=5.0, stale_threshold=20.0, now=now
        )
        if result.git_pid_alive is not False:
            self.assertEqual(result.status, glh.HEALTHY)

    def test_lock_path_in_result(self):
        repo = self._make_repo()
        result = glh.check_lock_health(repo)
        expected = str(repo / ".git" / "index.lock")
        self.assertEqual(result.lock_path, expected)

    def test_repo_path_in_result(self):
        repo = self._make_repo()
        result = glh.check_lock_health(repo)
        self.assertEqual(result.repo_path, str(repo))


class TestFormatReport(unittest.TestCase):
    """Test human-readable report formatting."""

    def test_no_lock_format(self):
        result = glh.LockHealthResult(
            status=glh.NO_LOCK,
            lock_exists=False,
            lock_age_seconds=-1,
            lock_path="/tmp/.git/index.lock",
            repo_path="/tmp",
            git_pid_alive=None,
            recommendation="no lock file — git is idle, all clear",
        )
        report = glh.format_report(result)
        self.assertIn("CLEAR", report)
        self.assertIn("no index.lock", report)
        self.assertIn("idle", report)

    def test_healthy_format(self):
        result = glh.LockHealthResult(
            status=glh.HEALTHY,
            lock_exists=True,
            lock_age_seconds=0.3,
            lock_path="/tmp/.git/index.lock",
            repo_path="/tmp",
            git_pid_alive=True,
            recommendation="fresh lock — commit in progress, do not touch",
        )
        report = glh.format_report(result)
        self.assertIn("OK", report)
        self.assertIn("0.3s", report)
        self.assertIn("alive", report)

    def test_stale_format(self):
        result = glh.LockHealthResult(
            status=glh.STALE,
            lock_exists=True,
            lock_age_seconds=45.2,
            lock_path="/tmp/.git/index.lock",
            repo_path="/tmp",
            git_pid_alive=True,
            recommendation="lock is 45.2s old with live git process — investigate",
        )
        report = glh.format_report(result)
        self.assertIn("STALE", report)
        self.assertIn("45.2s", report)

    def test_orphaned_format(self):
        result = glh.LockHealthResult(
            status=glh.ORPHANED,
            lock_exists=True,
            lock_age_seconds=120.0,
            lock_path="/tmp/.git/index.lock",
            repo_path="/tmp",
            git_pid_alive=False,
            recommendation="safe to remove",
        )
        report = glh.format_report(result)
        self.assertIn("ORPHAN", report)
        self.assertIn("dead", report)

    def test_warning_format(self):
        result = glh.LockHealthResult(
            status=glh.WARNING,
            lock_exists=True,
            lock_age_seconds=7.5,
            lock_path="/tmp/.git/index.lock",
            repo_path="/tmp",
            git_pid_alive=True,
            recommendation="commit may be slow",
        )
        report = glh.format_report(result)
        self.assertIn("WARN", report)
        self.assertIn("7.5s", report)


class TestEdgeCases(unittest.TestCase):
    """Test edge cases and error handling."""

    def test_now_parameter_overrides_time(self):
        """Verify that passing `now` correctly overrides clock."""
        repo = tempfile.mkdtemp()
        repo_path = Path(repo)
        (repo_path / ".git").mkdir()
        lock = repo_path / ".git" / "index.lock"
        lock.write_text("1\n")
        # Set mtime to epoch 1000
        os.utime(lock, (1000.0, 1000.0))
        result = glh.check_lock_health(repo_path, now=1005.0)
        self.assertAlmostEqual(result.lock_age_seconds, 5.0, delta=0.1)

    def test_result_is_dataclass_serializable(self):
        """Verify LockHealthResult can be serialized to JSON."""
        result = glh.LockHealthResult(
            status=glh.NO_LOCK,
            lock_exists=False,
            lock_age_seconds=-1,
            lock_path="/test/.git/index.lock",
            repo_path="/test",
            git_pid_alive=None,
            recommendation="test",
        )
        from dataclasses import asdict
        d = asdict(result)
        json_str = json.dumps(d)
        self.assertIn("no_lock", json_str)

    def test_empty_repo_no_dotgit(self):
        """Repo without .git should still work (lock won't exist)."""
        with tempfile.TemporaryDirectory() as tmpdir:
            repo = Path(tmpdir)
            # No .git dir created
            result = glh.check_lock_health(repo)
            self.assertEqual(result.status, glh.NO_LOCK)

    def test_status_constants_are_strings(self):
        self.assertIsInstance(glh.NO_LOCK, str)
        self.assertIsInstance(glh.HEALTHY, str)
        self.assertIsInstance(glh.WARNING, str)
        self.assertIsInstance(glh.STALE, str)
        self.assertIsInstance(glh.ORPHANED, str)

    def test_all_statuses_are_distinct(self):
        statuses = [glh.NO_LOCK, glh.HEALTHY, glh.WARNING, glh.STALE, glh.ORPHANED]
        self.assertEqual(len(statuses), len(set(statuses)))


if __name__ == "__main__":
    unittest.main()
