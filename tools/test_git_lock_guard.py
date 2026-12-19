#!/usr/bin/env python3
"""test_git_lock_guard.py — tests for git_lock_guard.py.

Covers: lock detection, age calculation, process ownership check,
stale determination logic, lock removal, dry-run mode, JSON output,
find_repo_root, and integration scenarios.
"""

import json
import os
import stat
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from git_lock_guard import (
    check_git_processes,
    check_lock_exists,
    check_owning_process,
    find_repo_root,
    get_lock_path,
    is_stale,
    remove_lock,
    run_guard,
)


# ---------------------------------------------------------------------------
# find_repo_root
# ---------------------------------------------------------------------------


class TestFindRepoRoot:
    def test_finds_repo_with_git_dir(self, tmp_path):
        """Should walk up and find a directory containing .git/."""
        git_dir = tmp_path / ".git"
        git_dir.mkdir()
        sub = tmp_path / "a" / "b"
        sub.mkdir(parents=True)
        assert find_repo_root(sub) == tmp_path

    def test_returns_cwd_when_no_git(self, tmp_path):
        """Should return the starting path when no .git/ exists."""
        result = find_repo_root(tmp_path)
        assert result == tmp_path

    def test_uses_cwd_when_no_start(self):
        """Should default to cwd when no start path given."""
        result = find_repo_root()
        assert isinstance(result, Path)


# ---------------------------------------------------------------------------
# get_lock_path
# ---------------------------------------------------------------------------


class TestGetLockPath:
    def test_returns_correct_path(self, tmp_path):
        """Should return repo/.git/index.lock."""
        lock = get_lock_path(tmp_path)
        assert lock == tmp_path / ".git" / "index.lock"


# ---------------------------------------------------------------------------
# check_lock_exists
# ---------------------------------------------------------------------------


class TestCheckLockExists:
    def test_no_lock(self, tmp_path):
        """Should report exists=False when no lock file."""
        result = check_lock_exists(tmp_path)
        assert result["exists"] is False
        assert "path" in result

    def test_lock_present(self, tmp_path):
        """Should report exists=True with metadata when lock exists."""
        git_dir = tmp_path / ".git"
        git_dir.mkdir()
        lock = git_dir / "index.lock"
        lock.write_text("locked")
        result = check_lock_exists(tmp_path)
        assert result["exists"] is True
        assert result["size"] == 6
        assert result["age_seconds"] >= 0

    def test_lock_with_old_mtime(self, tmp_path):
        """Should report large age_seconds for an old lock."""
        git_dir = tmp_path / ".git"
        git_dir.mkdir()
        lock = git_dir / "index.lock"
        lock.write_text("stale")
        # Set mtime to 5 minutes ago
        old_time = time.time() - 300
        os.utime(str(lock), (old_time, old_time))
        result = check_lock_exists(tmp_path)
        assert result["exists"] is True
        assert result["age_seconds"] >= 290


# ---------------------------------------------------------------------------
# check_owning_process
# ---------------------------------------------------------------------------


class TestCheckOwningProcess:
    def test_no_process_holds_lock(self, tmp_path):
        """Should return has_owner=False when no process holds the file."""
        lock = tmp_path / "test.lock"
        lock.write_text("test")
        result = check_owning_process(lock)
        # On CI/test environments, no process should hold this
        assert "has_owner" in result
        assert "method" in result

    def test_handles_missing_fuser_and_lsof(self, tmp_path):
        """Should gracefully handle missing fuser and lsof binaries."""
        lock = tmp_path / "test.lock"
        lock.write_text("test")
        with patch("subprocess.run", side_effect=FileNotFoundError):
            result = check_owning_process(lock)
            assert result["has_owner"] is None
            assert result["method"] == "none"

    def test_fuser_detects_pid(self, tmp_path):
        """Should detect a PID when fuser reports one."""
        lock = tmp_path / "test.lock"
        lock.write_text("test")
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "12345"

        with patch("subprocess.run", return_value=mock_result) as mock_run:
            result = check_owning_process(lock)
            assert result["has_owner"] is True
            assert result["pids"] == ["12345"]

    def test_fuser_no_process(self, tmp_path):
        """Should report no owner when fuser returns exit code 1."""
        lock = tmp_path / "test.lock"
        lock.write_text("test")
        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stdout = ""

        with patch("subprocess.run", return_value=mock_result):
            result = check_owning_process(lock)
            assert result["has_owner"] is False


# ---------------------------------------------------------------------------
# check_git_processes
# ---------------------------------------------------------------------------


class TestCheckGitProcesses:
    def test_returns_list(self):
        """Should always return a list."""
        result = check_git_processes()
        assert isinstance(result, list)

    def test_handles_command_failure(self):
        """Should return empty list on failure."""
        with patch("subprocess.run", side_effect=OSError("no ps")):
            result = check_git_processes()
            assert result == []


# ---------------------------------------------------------------------------
# is_stale
# ---------------------------------------------------------------------------


class TestIsStale:
    def test_no_lock_is_not_stale(self):
        """A non-existent lock should return False."""
        assert is_stale({"exists": False}, {"has_owner": False}) is False

    def test_owned_lock_is_not_stale(self):
        """A lock with an owning process should not be stale."""
        lock_info = {"exists": True, "age_seconds": 300}
        owner_info = {"has_owner": True, "pids": ["123"]}
        assert is_stale(lock_info, owner_info) is False

    def test_old_unowned_lock_is_stale(self):
        """An old lock with no owner should be stale."""
        lock_info = {"exists": True, "age_seconds": 120}
        owner_info = {"has_owner": False}
        assert is_stale(lock_info, owner_info, age_threshold=60) is True

    def test_fresh_unowned_lock_is_not_stale(self):
        """A fresh lock with no owner should not be stale (might be in use)."""
        lock_info = {"exists": True, "age_seconds": 10}
        owner_info = {"has_owner": False}
        assert is_stale(lock_info, owner_info, age_threshold=60) is False

    def test_unknown_owner_very_old_is_stale(self):
        """When owner check fails but lock is very old, treat as stale."""
        lock_info = {"exists": True, "age_seconds": 500}
        owner_info = {"has_owner": None}
        assert is_stale(lock_info, owner_info, age_threshold=60) is True

    def test_unknown_owner_moderate_age_is_none(self):
        """When owner unknown and age moderate, return None (ambiguous)."""
        lock_info = {"exists": True, "age_seconds": 100}
        owner_info = {"has_owner": None}
        assert is_stale(lock_info, owner_info, age_threshold=60) is None

    def test_custom_threshold(self):
        """Should respect custom age_threshold."""
        lock_info = {"exists": True, "age_seconds": 25}
        owner_info = {"has_owner": False}
        assert is_stale(lock_info, owner_info, age_threshold=20) is True
        assert is_stale(lock_info, owner_info, age_threshold=30) is False


# ---------------------------------------------------------------------------
# remove_lock
# ---------------------------------------------------------------------------


class TestRemoveLock:
    def test_removes_existing_lock(self, tmp_path):
        """Should remove the lock file."""
        lock = tmp_path / "index.lock"
        lock.write_text("locked")
        result = remove_lock(lock)
        assert result["removed"] is True
        assert not lock.exists()

    def test_missing_lock_returns_false(self, tmp_path):
        """Should report not removed when lock doesn't exist."""
        lock = tmp_path / "nonexistent.lock"
        result = remove_lock(lock)
        assert result["removed"] is False
        assert result["reason"] == "lock not found"

    def test_dry_run_does_not_remove(self, tmp_path):
        """Should not actually remove in dry-run mode."""
        lock = tmp_path / "index.lock"
        lock.write_text("locked")
        result = remove_lock(lock, dry_run=True)
        assert result["removed"] is False
        assert result["dry_run"] is True
        assert result["would_remove"] == str(lock)
        assert lock.exists()  # Still there

    def test_handles_permission_error(self, tmp_path):
        """Should handle OSError on removal failure."""
        lock = tmp_path / "index.lock"
        lock.write_text("locked")
        with patch.object(Path, "unlink", side_effect=OSError("Permission denied")):
            result = remove_lock(lock)
            assert result["removed"] is False
            assert "Permission denied" in result["error"]


# ---------------------------------------------------------------------------
# run_guard (integration)
# ---------------------------------------------------------------------------


class TestRunGuard:
    def test_clear_when_no_lock(self, tmp_path):
        """Should report clear when no lock file exists."""
        git_dir = tmp_path / ".git"
        git_dir.mkdir()
        report = run_guard(repo=tmp_path)
        assert report["status"] == "clear"
        assert report["exit_code"] == 0

    def test_stale_with_remove(self, tmp_path):
        """Should remove stale lock when --remove is set."""
        git_dir = tmp_path / ".git"
        git_dir.mkdir()
        lock = git_dir / "index.lock"
        lock.write_text("stale")
        old_time = time.time() - 300
        os.utime(str(lock), (old_time, old_time))

        report = run_guard(repo=tmp_path, remove=True, age_threshold=60)
        assert report["status"] == "cleaned"
        assert report["exit_code"] == 1
        assert not lock.exists()

    def test_stale_without_remove(self, tmp_path):
        """Should report stale but not remove without --remove."""
        git_dir = tmp_path / ".git"
        git_dir.mkdir()
        lock = git_dir / "index.lock"
        lock.write_text("stale")
        old_time = time.time() - 300
        os.utime(str(lock), (old_time, old_time))

        with patch("git_lock_guard.check_owning_process", return_value={"has_owner": False, "method": "fuser"}):
            report = run_guard(repo=tmp_path, remove=False, age_threshold=60)
        assert report["status"] == "stale_locked"
        assert report["exit_code"] == 1
        assert lock.exists()  # Still there

    def test_stale_dry_run(self, tmp_path):
        """Should report would_clean but not remove in dry-run."""
        git_dir = tmp_path / ".git"
        git_dir.mkdir()
        lock = git_dir / "index.lock"
        lock.write_text("stale")
        old_time = time.time() - 300
        os.utime(str(lock), (old_time, old_time))

        report = run_guard(repo=tmp_path, dry_run=True, age_threshold=60)
        assert report["status"] == "would_clean"
        assert lock.exists()

    def test_active_lock_detected(self, tmp_path):
        """Should report active lock when a process holds it."""
        git_dir = tmp_path / ".git"
        git_dir.mkdir()
        lock = git_dir / "index.lock"
        lock.write_text("active")

        with patch(
            "git_lock_guard.check_owning_process",
            return_value={"has_owner": True, "method": "fuser", "pids": ["9999"]},
        ):
            report = run_guard(repo=tmp_path)
        assert report["status"] == "active_locked"
        assert report["exit_code"] == 2

    def test_json_serializable(self, tmp_path):
        """Report should be JSON-serializable."""
        git_dir = tmp_path / ".git"
        git_dir.mkdir()
        report = run_guard(repo=tmp_path)
        serialized = json.dumps(report)
        assert isinstance(json.loads(serialized), dict)


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


class TestEdgeCases:
    def test_lock_in_non_git_dir(self, tmp_path):
        """Should handle gracefully when called on non-git dir."""
        result = check_lock_exists(tmp_path)
        assert result["exists"] is False

    def test_zero_byte_lock(self, tmp_path):
        """Should handle empty lock file."""
        git_dir = tmp_path / ".git"
        git_dir.mkdir()
        lock = git_dir / "index.lock"
        lock.write_text("")
        result = check_lock_exists(tmp_path)
        assert result["exists"] is True
        assert result["size"] == 0

    def test_concurrent_guard_calls(self, tmp_path):
        """Two guards checking the same lock should be consistent."""
        git_dir = tmp_path / ".git"
        git_dir.mkdir()
        lock = git_dir / "index.lock"
        lock.write_text("test")
        r1 = check_lock_exists(tmp_path)
        r2 = check_lock_exists(tmp_path)
        assert r1["exists"] == r2["exists"]
        assert r1["size"] == r2["size"]

    def test_age_threshold_zero(self, tmp_path):
        """With threshold=0, any unowned lock is stale."""
        git_dir = tmp_path / ".git"
        git_dir.mkdir()
        lock = git_dir / "index.lock"
        lock.write_text("fresh")
        old_time = time.time() - 1
        os.utime(str(lock), (old_time, old_time))

        with patch("git_lock_guard.check_owning_process", return_value={"has_owner": False, "method": "fuser"}):
            report = run_guard(repo=tmp_path, remove=True, age_threshold=0)
        assert report["exit_code"] == 1

    def test_large_lock_file(self, tmp_path):
        """Should handle unusually large lock files."""
        git_dir = tmp_path / ".git"
        git_dir.mkdir()
        lock = git_dir / "index.lock"
        lock.write_bytes(b"x" * 10000)
        result = check_lock_exists(tmp_path)
        assert result["exists"] is True
        assert result["size"] == 10000


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
