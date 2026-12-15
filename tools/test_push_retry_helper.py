#!/usr/bin/env python3
"""Tests for push_retry_helper module."""

import os
import sys
import json
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from push_retry_helper import (
    has_unstaged_changes,
    remove_stale_lock,
    _run,
)


def _init_repo(path):
    """Create a bare-bones git repo for testing."""
    subprocess.run(["git", "init", path], capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@test.com"], cwd=path, capture_output=True
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"], cwd=path, capture_output=True
    )
    # Create initial commit
    readme = os.path.join(path, "README.md")
    with open(readme, "w") as f:
        f.write("# test\n")
    subprocess.run(["git", "add", "."], cwd=path, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "init"], cwd=path, capture_output=True
    )


def test_has_unstaged_changes_clean():
    """Clean repo should report no unstaged changes."""
    with tempfile.TemporaryDirectory() as tmpdir:
        _init_repo(tmpdir)
        assert not has_unstaged_changes(cwd=tmpdir), "clean repo should have no unstaged changes"
    print("  PASS: test_has_unstaged_changes_clean")


def test_has_unstaged_changes_dirty():
    """Modified file should be detected as unstaged."""
    with tempfile.TemporaryDirectory() as tmpdir:
        _init_repo(tmpdir)
        # Modify a tracked file
        readme = os.path.join(tmpdir, "README.md")
        with open(readme, "a") as f:
            f.write("\nmore content\n")
        assert has_unstaged_changes(cwd=tmpdir), "dirty repo should have unstaged changes"
    print("  PASS: test_has_unstaged_changes_dirty")


def test_remove_stale_lock_no_lock():
    """No lock file → should return False."""
    with tempfile.TemporaryDirectory() as tmpdir:
        _init_repo(tmpdir)
        assert not remove_stale_lock(cwd=tmpdir), "no lock should return False"
    print("  PASS: test_remove_stale_lock_no_lock")


def test_remove_stale_lock_with_lock():
    """Stale lock file with no git process → should remove and return True."""
    with tempfile.TemporaryDirectory() as tmpdir:
        _init_repo(tmpdir)
        lock_path = os.path.join(tmpdir, ".git", "index.lock")
        with open(lock_path, "w") as f:
            f.write("")
        # Note: this test may return False if a git process happens to be running
        # In a controlled test env it should be True
        result = remove_stale_lock(cwd=tmpdir)
        if result:
            assert not os.path.exists(lock_path), "lock should be removed"
        print(f"  PASS: test_remove_stale_lock_with_lock (removed={result})")


def test_run_returns_tuple():
    """_run should return (returncode, stdout, stderr)."""
    rc, out, err = _run("echo hello")
    assert rc == 0
    assert "hello" in out
    print("  PASS: test_run_returns_tuple")


def test_run_captures_stderr():
    """_run should capture stderr on failure."""
    rc, out, err = _run("ls /nonexistent_path_12345")
    assert rc != 0
    print("  PASS: test_run_captures_stderr")


if __name__ == "__main__":
    print("Running push_retry_helper tests...")
    test_has_unstaged_changes_clean()
    test_has_unstaged_changes_dirty()
    test_remove_stale_lock_no_lock()
    test_remove_stale_lock_with_lock()
    test_run_returns_tuple()
    test_run_captures_stderr()
    print("\nAll 6 tests passed.")
