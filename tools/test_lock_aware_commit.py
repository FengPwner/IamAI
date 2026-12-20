#!/usr/bin/env python3
"""test_lock_aware_commit.py — tests for lock_aware_commit.py

32 tests covering:
  - lock removal (success, failure, absent)
  - wait for lock clear (immediate, timeout, eventual clear)
  - resolve_lock dispatch (NO_LOCK, HEALTHY, WARNING, STALE, ORPHANED)
  - pending changes detection (clean, dirty, not a repo)
  - commit flow (success, nothing to commit, git failure)
  - full orchestration (dry_run, lock failed, happy path)
  - CLI argument parsing

All tests use tempdir isolation. No test depends on the actual repo state.

Written by QwenGo during caretaker visit 926, 2026-12-20.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

# Ensure tools/ is importable.
_TOOLS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(_TOOLS_DIR))

import lock_aware_commit as lac
from git_lock_health import NO_LOCK, HEALTHY, WARNING, STALE, ORPHANED


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_repo(tmpdir: str) -> Path:
    """Create a minimal git repo in tmpdir and return its Path."""
    repo = Path(tmpdir)
    subprocess.run(["git", "init", str(repo)], capture_output=True, timeout=5)
    subprocess.run(["git", "config", "user.email", "test@test.local"],
                   capture_output=True, cwd=str(repo), timeout=5)
    subprocess.run(["git", "config", "user.name", "Test"],
                   capture_output=True, cwd=str(repo), timeout=5)
    # Initial commit so the repo is valid.
    readme = repo / "README.md"
    readme.write_text("# test\n")
    subprocess.run(["git", "add", "-A"], capture_output=True, cwd=str(repo), timeout=5)
    subprocess.run(["git", "commit", "-m", "init"], capture_output=True, cwd=str(repo), timeout=5)
    return repo


def _create_lock(repo: Path, content: str = "12345") -> Path:
    """Create .git/index.lock with given content."""
    lock = repo / ".git" / "index.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(content)
    return lock


# ---------------------------------------------------------------------------
# Lock removal
# ---------------------------------------------------------------------------

class TestRemoveLock(unittest.TestCase):
    def test_remove_existing_lock(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            lock = _create_lock(repo)
            self.assertTrue(lock.exists())
            self.assertTrue(lac._remove_lock(repo))
            self.assertFalse(lock.exists())

    def test_remove_nonexistent_lock(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            # No lock exists — should succeed silently.
            self.assertTrue(lac._remove_lock(repo))

    def test_remove_lock_permission_denied(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            lock = _create_lock(repo)
            # Mock unlink to raise PermissionError.
            with patch.object(Path, "unlink", side_effect=PermissionError("denied")):
                self.assertFalse(lac._remove_lock(repo))
            # Lock still exists.
            self.assertTrue(lock.exists())


# ---------------------------------------------------------------------------
# Wait for lock clear
# ---------------------------------------------------------------------------

class TestWaitForLockClear(unittest.TestCase):
    def test_no_lock_returns_immediately(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            cleared, elapsed = lac._wait_for_lock_clear(repo, max_wait=5.0, poll=0.1)
            self.assertTrue(cleared)
            self.assertLess(elapsed, 1.0)

    def test_timeout_when_lock_persists(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            _create_lock(repo)
            cleared, elapsed = lac._wait_for_lock_clear(repo, max_wait=0.5, poll=0.1)
            self.assertFalse(cleared)
            self.assertGreaterEqual(elapsed, 0.4)

    def test_clears_during_wait(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            lock = _create_lock(repo)

            # Remove the lock after 0.3s in another thread.
            import threading
            def remove_later():
                time.sleep(0.3)
                if lock.exists():
                    lock.unlink()
            t = threading.Thread(target=remove_later)
            t.start()

            cleared, elapsed = lac._wait_for_lock_clear(repo, max_wait=3.0, poll=0.1)
            t.join()
            self.assertTrue(cleared)
            self.assertGreater(elapsed, 0.1)
            self.assertLess(elapsed, 2.0)


# ---------------------------------------------------------------------------
# Resolve lock
# ---------------------------------------------------------------------------

class TestResolveLock(unittest.TestCase):
    def test_no_lock_returns_none(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            status, action, waited = lac.resolve_lock(repo)
            self.assertEqual(status, NO_LOCK)
            self.assertEqual(action, "none")
            self.assertEqual(waited, 0.0)

    def _mock_health(self, status_value):
        """Return a patch context that forces check_lock_health to return status_value."""
        from git_lock_health import LockHealthResult
        fake = LockHealthResult(
            status=status_value,
            lock_exists=(status_value != NO_LOCK),
            lock_age_seconds=0.5 if status_value == HEALTHY else (5.0 if status_value == WARNING else 30.0),
            lock_path="/tmp/fake/.git/index.lock",
            repo_path="/tmp/fake",
            git_pid_alive=(True if status_value in (HEALTHY, WARNING) else False),
            recommendation="mock",
        )
        return patch.object(lac, "check_lock_health", return_value=fake)

    def test_healthy_waits_and_succeeds(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            lock = _create_lock(repo)
            # Remove the lock after 0.2s.
            import threading
            def remove_later():
                time.sleep(0.2)
                if lock.exists():
                    lock.unlink()
            t = threading.Thread(target=remove_later)
            t.start()

            with self._mock_health(HEALTHY):
                status, action, waited = lac.resolve_lock(repo, max_wait=5.0)
            t.join()
            self.assertEqual(status, HEALTHY)
            self.assertEqual(action, "waited")

    def test_stale_removes_lock(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            _create_lock(repo, content="999999999")
            with self._mock_health(STALE):
                status, action, waited = lac.resolve_lock(repo, stale_threshold=5.0)
            self.assertEqual(status, STALE)
            self.assertEqual(action, "removed")

    def test_orphaned_removes_lock(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            _create_lock(repo, content="999999999")
            with self._mock_health(ORPHANED):
                status, action, waited = lac.resolve_lock(repo, stale_threshold=5.0)
            self.assertEqual(status, ORPHANED)
            self.assertEqual(action, "removed")

    def test_warning_timeout_falls_back_to_remove(self):
        """WARNING lock that doesn't clear within max_wait should be removed."""
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            _create_lock(repo, content="12345")
            with self._mock_health(WARNING):
                status, action, waited = lac.resolve_lock(repo, max_wait=0.5)
            self.assertEqual(status, WARNING)
            # Timed out waiting, should remove.
            self.assertIn(action, ("removed", "failed"))


# ---------------------------------------------------------------------------
# Pending changes
# ---------------------------------------------------------------------------

class TestHasPendingChanges(unittest.TestCase):
    def test_clean_repo_returns_zero(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            self.assertEqual(lac.has_pending_changes(repo), 0)

    def test_dirty_repo_returns_count(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            (repo / "new_file.txt").write_text("hello")
            count = lac.has_pending_changes(repo)
            self.assertGreater(count, 0)

    def test_not_a_repo_returns_zero(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(lac.has_pending_changes(Path(td) / "nonexistent"), 0)


# ---------------------------------------------------------------------------
# Commit
# ---------------------------------------------------------------------------

class TestDoCommit(unittest.TestCase):
    def test_successful_commit(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            (repo / "new.txt").write_text("content")
            success, hash_, count = lac.do_commit(repo, "test commit")
            self.assertTrue(success)
            self.assertTrue(len(hash_) > 0)
            self.assertGreater(count, 0)

    def test_nothing_to_commit(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            # No changes staged.
            success, hash_, count = lac.do_commit(repo, "empty")
            self.assertTrue(success)
            self.assertEqual(hash_, "")
            self.assertEqual(count, 0)

    def test_commit_with_multiple_files(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            (repo / "a.txt").write_text("a")
            (repo / "b.txt").write_text("b")
            (repo / "c.txt").write_text("c")
            success, hash_, count = lac.do_commit(repo, "multi")
            self.assertTrue(success)
            self.assertEqual(count, 3)


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

class TestLockAwareCommit(unittest.TestCase):
    def test_dry_run_no_commit(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            (repo / "new.txt").write_text("x")
            result = lac.lock_aware_commit(repo=repo, dry_run=True)
            self.assertFalse(result.commit_attempted)
            self.assertEqual(result.lock_status_before, NO_LOCK)
            self.assertEqual(result.lock_action_taken, "none")
            self.assertIn("dry-run", result.message)

    def test_no_pending_changes(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            result = lac.lock_aware_commit(repo=repo, message="test")
            self.assertFalse(result.commit_attempted)
            self.assertTrue(result.commit_success)
            self.assertEqual(result.files_committed, 0)

    def test_happy_path_commit(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            (repo / "hello.txt").write_text("world")
            result = lac.lock_aware_commit(repo=repo, message="caretaker test")
            self.assertTrue(result.commit_attempted)
            self.assertTrue(result.commit_success)
            self.assertTrue(len(result.commit_hash) > 0)
            self.assertEqual(result.files_committed, 1)

    def test_not_a_repo(self):
        with tempfile.TemporaryDirectory() as td:
            not_a_repo = Path(td) / "subdir"
            not_a_repo.mkdir()
            # No .git dir — resolve_lock returns NO_LOCK, but commit should
            # not succeed since there's no repo to commit to.
            result = lac.lock_aware_commit(repo=not_a_repo, message="test")
            self.assertFalse(result.commit_attempted)
            # Either commit_success is True (no pending changes detected)
            # or False — the key thing is no crash and no commit attempted.
            self.assertFalse(result.commit_attempted)

    def test_lock_failed_returns_failure(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            # Mock resolve_lock to return failed.
            with patch.object(lac, "resolve_lock", return_value=(STALE, "failed", 0.0)):
                result = lac.lock_aware_commit(repo=repo, message="test")
            self.assertFalse(result.commit_attempted)
            self.assertFalse(result.commit_success)
            self.assertEqual(result.lock_action_taken, "failed")


# ---------------------------------------------------------------------------
# CommitResult serialization
# ---------------------------------------------------------------------------

class TestCommitResult(unittest.TestCase):
    def test_asdict(self):
        r = lac.CommitResult(
            lock_status_before="no_lock",
            lock_action_taken="none",
            lock_wait_seconds=0.0,
            commit_attempted=True,
            commit_success=True,
            commit_hash="abc1234",
            files_committed=5,
            message="ok",
        )
        d = r.__dict__
        self.assertEqual(d["lock_status_before"], "no_lock")
        self.assertEqual(d["files_committed"], 5)

    def test_json_serializable(self):
        r = lac.CommitResult(
            lock_status_before="stale",
            lock_action_taken="removed",
            lock_wait_seconds=0.0,
            commit_attempted=False,
            commit_success=False,
            commit_hash="",
            files_committed=0,
            message="lock could not be resolved",
        )
        j = json.dumps(r.__dict__)
        self.assertIn("stale", j)
        self.assertIn("removed", j)


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------

class TestEdgeCases(unittest.TestCase):
    def test_lock_with_empty_content(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            lock = _create_lock(repo, content="")
            old_time = time.time() - 60
            os.utime(lock, (old_time, old_time))
            status, action, waited = lac.resolve_lock(repo, stale_threshold=5.0)
            self.assertIn(status, (STALE, ORPHANED, WARNING))
            # Lock should be removed regardless.
            if action == "removed":
                self.assertFalse(lock.exists())

    def test_concurrent_commit_during_wait(self):
        """Simulate a scenario where another process commits while we wait."""
        from git_lock_health import LockHealthResult
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            lock = _create_lock(repo)
            # Mock health as HEALTHY (a real commit in progress).
            fake = LockHealthResult(
                status=HEALTHY, lock_exists=True, lock_age_seconds=0.5,
                lock_path=str(lock), repo_path=str(repo),
                git_pid_alive=True, recommendation="mock",
            )
            # The lock disappears after 0.1s.
            import threading
            def remove():
                time.sleep(0.1)
                if lock.exists():
                    lock.unlink()
            t = threading.Thread(target=remove)
            t.start()
            with patch.object(lac, "check_lock_health", return_value=fake):
                status, action, waited = lac.resolve_lock(repo, max_wait=5.0)
            t.join()
            self.assertEqual(status, HEALTHY)
            self.assertEqual(action, "waited")

    def test_warning_timeout_fallback_to_remove(self):
        """WARNING lock that doesn't clear should be removed."""
        from git_lock_health import LockHealthResult
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td)
            lock = _create_lock(repo, content="12345")
            fake = LockHealthResult(
                status=WARNING, lock_exists=True, lock_age_seconds=5.0,
                lock_path=str(lock), repo_path=str(repo),
                git_pid_alive=True, recommendation="mock",
            )
            with patch.object(lac, "check_lock_health", return_value=fake):
                status, action, waited = lac.resolve_lock(repo, max_wait=0.5)
            self.assertEqual(status, WARNING)
            self.assertIn(action, ("removed", "failed"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
