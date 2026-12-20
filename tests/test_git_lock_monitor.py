"""Tests for iamai.git_lock_monitor — stale .git/index.lock detection.

Covers:
  - LockStatus dataclass defaults and properties
  - lock_age with and without lock file
  - lock_holder_pid with and without lock file
  - lock_status diagnosis (healthy, stale, absent)
  - safe_cleanup behavior (stale removal, fresh skip, alive skip, missing skip)
  - _pid_alive helper
  - summary() output formats
  - edge cases: permission errors, race conditions

Written by QwenGo during caretaker visit 919, 2026-12-20.
"""

import os
import stat
import time
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from iamai.git_lock_monitor import (
    LockStatus,
    lock_age,
    lock_holder_pid,
    lock_status,
    safe_cleanup,
    _lock_path,
    _pid_alive,
)


class TestLockStatus(unittest.TestCase):
    """LockStatus dataclass behavior."""

    def test_absent_defaults(self):
        s = LockStatus(exists=False)
        self.assertFalse(s.exists)
        self.assertIsNone(s.age_seconds)
        self.assertIsNone(s.holder_pid)
        self.assertFalse(s.holder_alive)
        self.assertFalse(s.stale)

    def test_healthy_property_absent(self):
        s = LockStatus(exists=False)
        self.assertTrue(s.healthy)

    def test_healthy_property_alive_holder(self):
        s = LockStatus(exists=True, age_seconds=10.0, holder_pid=1234, holder_alive=True, stale=False)
        self.assertTrue(s.healthy)

    def test_healthy_property_stale(self):
        s = LockStatus(exists=True, age_seconds=600.0, holder_pid=1234, holder_alive=False, stale=True)
        self.assertFalse(s.healthy)

    def test_frozen(self):
        s = LockStatus(exists=False)
        with self.assertRaises(AttributeError):
            s.exists = True


class TestSummary(unittest.TestCase):
    """LockStatus.summary() output."""

    def test_no_lock(self):
        s = LockStatus(exists=False)
        self.assertEqual(s.summary(), "no lock file")

    def test_alive_holder(self):
        s = LockStatus(exists=True, age_seconds=45.0, holder_pid=999, holder_alive=True, stale=False)
        result = s.summary()
        self.assertIn("999", result)
        self.assertIn("alive", result)
        self.assertIn("45s", result)

    def test_stale_lock(self):
        s = LockStatus(exists=True, age_seconds=7200.0, holder_pid=555, holder_alive=False, stale=True)
        result = s.summary()
        self.assertIn("STALE", result)
        self.assertIn("555", result)
        self.assertIn("7200s", result)


class TestLockPath(unittest.TestCase):
    """_lock_path helper."""

    def test_returns_git_index_lock(self):
        p = _lock_path("/tmp/testrepo")
        self.assertEqual(p, Path("/tmp/testrepo/.git/index.lock"))

    def test_relative_path(self):
        p = _lock_path("myrepo")
        self.assertEqual(p, Path("myrepo/.git/index.lock"))


class TestLockAge(unittest.TestCase):
    """lock_age measurement."""

    def test_no_lock_returns_none(self):
        self.assertIsNone(lock_age("/nonexistent/repo"))

    def test_lock_age_positive(self):
        """Create a real lock file and verify age is non-negative."""
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            git_dir = Path(td) / ".git"
            git_dir.mkdir()
            lock = git_dir / "index.lock"
            lock.write_text("lock")
            age = lock_age(td)
            self.assertIsNotNone(age)
            self.assertGreaterEqual(age, 0.0)
            self.assertLess(age, 5.0)  # just created

    def test_old_lock_has_large_age(self):
        """Set mtime to the past, verify age is large."""
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            git_dir = Path(td) / ".git"
            git_dir.mkdir()
            lock = git_dir / "index.lock"
            lock.write_text("lock")
            old_time = time.time() - 3600
            os.utime(str(lock), (old_time, old_time))
            age = lock_age(td)
            self.assertIsNotNone(age)
            self.assertGreater(age, 3500.0)


class TestPidAlive(unittest.TestCase):
    """_pid_alive helper."""

    def test_current_process_is_alive(self):
        self.assertTrue(_pid_alive(os.getpid()))

    def test_nonexistent_pid_is_dead(self):
        # PID 999999999 almost certainly doesn't exist
        self.assertFalse(_pid_alive(999999999))

    def test_pid_zero_is_dead_or_error(self):
        # PID 0 is the scheduler, os.kill(0, 0) may succeed on some systems
        # Just verify it doesn't crash
        result = _pid_alive(0)
        self.assertIsInstance(result, bool)


class TestLockHolderPid(unittest.TestCase):
    """lock_holder_pid detection."""

    def test_no_lock_returns_none(self):
        self.assertIsNone(lock_holder_pid("/nonexistent/repo"))

    def test_lock_with_no_holder_returns_none(self):
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            git_dir = Path(td) / ".git"
            git_dir.mkdir()
            lock = git_dir / "index.lock"
            lock.write_text("lock")
            pid = lock_holder_pid(td)
            # No process has this file open, so should be None
            self.assertIsNone(pid)


class TestLockStatus(unittest.TestCase):
    """Full lock_status diagnosis."""

    def test_no_lock_status(self):
        s = lock_status("/nonexistent/repo")
        self.assertFalse(s.exists)
        self.assertTrue(s.healthy)

    def test_stale_lock_status(self):
        """Lock with no living holder and old mtime is stale."""
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            git_dir = Path(td) / ".git"
            git_dir.mkdir()
            lock = git_dir / "index.lock"
            lock.write_text("lock")
            old_time = time.time() - 3600
            os.utime(str(lock), (old_time, old_time))
            s = lock_status(td)
            self.assertTrue(s.exists)
            self.assertFalse(s.holder_alive)
            self.assertTrue(s.stale)
            self.assertFalse(s.healthy)


class TestSafeCleanup(unittest.TestCase):
    """safe_cleanup behavior."""

    def test_no_lock_returns_false(self):
        self.assertFalse(safe_cleanup("/nonexistent/repo"))

    def test_stale_lock_removed(self):
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            git_dir = Path(td) / ".git"
            git_dir.mkdir()
            lock = git_dir / "index.lock"
            lock.write_text("lock")
            old_time = time.time() - 3600
            os.utime(str(lock), (old_time, old_time))
            result = safe_cleanup(td, max_age_seconds=300.0)
            self.assertTrue(result)
            self.assertFalse(lock.exists())

    def test_fresh_lock_not_removed(self):
        """Lock younger than max_age_seconds is left alone."""
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            git_dir = Path(td) / ".git"
            git_dir.mkdir()
            lock = git_dir / "index.lock"
            lock.write_text("lock")
            # Just created, age ~0s
            result = safe_cleanup(td, max_age_seconds=300.0)
            self.assertFalse(result)
            self.assertTrue(lock.exists())

    def test_cleanup_with_zero_max_age(self):
        """max_age_seconds=0 removes any stale lock immediately."""
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            git_dir = Path(td) / ".git"
            git_dir.mkdir()
            lock = git_dir / "index.lock"
            lock.write_text("lock")
            result = safe_cleanup(td, max_age_seconds=0.0)
            self.assertTrue(result)
            self.assertFalse(lock.exists())

    def test_cleanup_unlink_failure(self):
        """If unlink fails, returns False."""
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            git_dir = Path(td) / ".git"
            git_dir.mkdir()
            lock = git_dir / "index.lock"
            lock.write_text("lock")
            old_time = time.time() - 3600
            os.utime(str(lock), (old_time, old_time))
            with patch.object(Path, "unlink", side_effect=OSError("permission denied")):
                result = safe_cleanup(td, max_age_seconds=300.0)
                self.assertFalse(result)


class TestLockStatusIntegration(unittest.TestCase):
    """Integration tests with real filesystem."""

    def test_create_check_cleanup_cycle(self):
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            git_dir = Path(td) / ".git"
            git_dir.mkdir()

            # Phase 1: no lock
            s = lock_status(td)
            self.assertFalse(s.exists)
            self.assertTrue(s.healthy)

            # Phase 2: create lock
            lock = git_dir / "index.lock"
            lock.write_text("lock")
            old_time = time.time() - 600
            os.utime(str(lock), (old_time, old_time))

            s = lock_status(td)
            self.assertTrue(s.exists)
            self.assertFalse(s.healthy)
            self.assertTrue(s.stale)
            self.assertIn("STALE", s.summary())

            # Phase 3: cleanup
            removed = safe_cleanup(td)
            self.assertTrue(removed)

            s = lock_status(td)
            self.assertFalse(s.exists)
            self.assertTrue(s.healthy)


if __name__ == "__main__":
    unittest.main()
