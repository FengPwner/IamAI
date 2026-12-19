#!/usr/bin/env python3
"""test_push_ssh_preflight.py — tests for push_ssh_preflight.py.

Covers: key existence check, permission validation, GIT_SSH_COMMAND parsing,
SSH connection diagnostics, find_repo_root, run_preflight integration, and
edge cases around missing/malformed key files and environment variables.
"""

import os
import stat
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Import the module under test
import sys

sys.path.insert(0, str(Path(__file__).parent))
from push_ssh_preflight import (
    check_git_ssh_command,
    check_key_exists,
    check_key_permissions,
    check_ssh_connection,
    find_repo_root,
    run_preflight,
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
# check_key_exists
# ---------------------------------------------------------------------------


class TestCheckKeyExists:
    def test_key_exists(self, tmp_path):
        """Existing regular file should pass."""
        key = tmp_path / "deploy_key"
        key.write_text("fake-key-content")
        result = check_key_exists(key)
        assert result["pass"] is True
        assert result["check"] == "key_exists"
        assert "exists" in result["detail"]

    def test_key_missing(self, tmp_path):
        """Missing file should fail."""
        key = tmp_path / "nonexistent_key"
        result = check_key_exists(key)
        assert result["pass"] is False
        assert "not found" in result["detail"]

    def test_key_is_directory(self, tmp_path):
        """Directory (not a file) should fail."""
        key = tmp_path / "key_dir"
        key.mkdir()
        result = check_key_exists(key)
        assert result["pass"] is False
        assert "not a regular file" in result["detail"]

    def test_result_includes_path(self, tmp_path):
        """Result should always include the path that was checked."""
        key = tmp_path / "some_key"
        key.write_text("x")
        result = check_key_exists(key)
        assert result["path"] == str(key)


# ---------------------------------------------------------------------------
# check_key_permissions
# ---------------------------------------------------------------------------


class TestCheckKeyPermissions:
    def test_permissions_600(self, tmp_path):
        """Permissions 0600 should pass."""
        key = tmp_path / "deploy_key"
        key.write_text("fake-key")
        os.chmod(key, 0o600)
        result = check_key_permissions(key)
        assert result["pass"] is True
        assert result["mode"] == "0o600"

    def test_permissions_400(self, tmp_path):
        """Permissions 0400 (read-only) should pass — stricter than needed."""
        key = tmp_path / "deploy_key"
        key.write_text("fake-key")
        os.chmod(key, 0o400)
        result = check_key_permissions(key)
        assert result["pass"] is True

    def test_permissions_644(self, tmp_path):
        """Permissions 0644 (group/world readable) should fail."""
        key = tmp_path / "deploy_key"
        key.write_text("fake-key")
        os.chmod(key, 0o644)
        result = check_key_permissions(key)
        assert result["pass"] is False
        assert "too open" in result["detail"]

    def test_permissions_777(self, tmp_path):
        """Permissions 0777 (world writable) should fail."""
        key = tmp_path / "deploy_key"
        key.write_text("fake-key")
        os.chmod(key, 0o777)
        result = check_key_permissions(key)
        assert result["pass"] is False
        assert "too open" in result["detail"]

    def test_missing_key(self, tmp_path):
        """Missing key should fail with clear message."""
        key = tmp_path / "missing_key"
        result = check_key_permissions(key)
        assert result["pass"] is False
        assert "missing" in result["detail"].lower()

    def test_result_has_mode_field(self, tmp_path):
        """Result should include the actual mode when file exists."""
        key = tmp_path / "deploy_key"
        key.write_text("fake-key")
        os.chmod(key, 0o600)
        result = check_key_permissions(key)
        assert "mode" in result

    def test_result_includes_path(self, tmp_path):
        """Result should always include the path checked."""
        key = tmp_path / "deploy_key"
        key.write_text("fake-key")
        os.chmod(key, 0o600)
        result = check_key_permissions(key)
        assert result["path"] == str(key)


# ---------------------------------------------------------------------------
# check_git_ssh_command
# ---------------------------------------------------------------------------


class TestCheckGitSSHCommand:
    def test_not_set(self):
        """Missing GIT_SSH_COMMAND should fail."""
        with patch.dict(os.environ, {}, clear=True):
            # Ensure GIT_SSH_COMMAND is not set
            os.environ.pop("GIT_SSH_COMMAND", None)
            result = check_git_ssh_command()
            assert result["pass"] is False
            assert "not set" in result["detail"]

    def test_set_with_valid_key(self, tmp_path):
        """GIT_SSH_COMMAND with existing -i path should pass."""
        key = tmp_path / "deploy_key"
        key.write_text("fake-key")
        with patch.dict(
            os.environ,
            {"GIT_SSH_COMMAND": f"ssh -i {key} -o StrictHostKeyChecking=no"},
        ):
            result = check_git_ssh_command()
            assert result["pass"] is True
            assert str(key) in result["detail"]

    def test_set_with_missing_key(self, tmp_path):
        """GIT_SSH_COMMAND referencing nonexistent key should fail."""
        missing = tmp_path / "no_such_key"
        with patch.dict(
            os.environ,
            {"GIT_SSH_COMMAND": f"ssh -i {missing} -o StrictHostKeyChecking=no"},
        ):
            result = check_git_ssh_command()
            assert result["pass"] is False
            assert "missing key" in result["detail"]

    def test_set_without_i_flag(self):
        """GIT_SSH_COMMAND without -i should pass (uses default key)."""
        with patch.dict(
            os.environ,
            {"GIT_SSH_COMMAND": "ssh -o StrictHostKeyChecking=no"},
        ):
            result = check_git_ssh_command()
            assert result["pass"] is True
            assert "no -i flag" in result["detail"]

    def test_result_includes_value(self):
        """Result should include the raw GIT_SSH_COMMAND value."""
        with patch.dict(
            os.environ,
            {"GIT_SSH_COMMAND": "ssh -i /tmp/key -o BatchMode=yes"},
        ):
            result = check_git_ssh_command()
            assert result["value"] == "ssh -i /tmp/key -o BatchMode=yes"


# ---------------------------------------------------------------------------
# check_ssh_connection
# ---------------------------------------------------------------------------


class TestCheckSSHConnection:
    def test_successful_auth(self, tmp_path):
        """'successfully authenticated' in stderr should pass."""
        key = tmp_path / "deploy_key"
        key.write_text("fake")
        mock_proc = MagicMock()
        mock_proc.returncode = 1  # GitHub returns 1 even on success
        mock_proc.stdout = ""
        mock_proc.stderr = "Hi FengPwner! You've successfully authenticated, but GitHub does not provide shell access."

        with patch("push_ssh_preflight.subprocess.run", return_value=mock_proc):
            result = check_ssh_connection(key_path=key, timeout=5)
            assert result["pass"] is True
            assert result["authenticated_as"] == "FengPwner"

    def test_permission_denied(self, tmp_path):
        """'Permission denied' should fail with clear message."""
        key = tmp_path / "deploy_key"
        key.write_text("fake")
        mock_proc = MagicMock()
        mock_proc.returncode = 255
        mock_proc.stdout = ""
        mock_proc.stderr = "git@github.com: Permission denied (publickey)."

        with patch("push_ssh_preflight.subprocess.run", return_value=mock_proc):
            result = check_ssh_connection(key_path=key, timeout=5)
            assert result["pass"] is False
            assert "permission denied" in result["detail"].lower()

    def test_timeout(self, tmp_path):
        """Timeout should fail gracefully."""
        import subprocess

        key = tmp_path / "deploy_key"
        key.write_text("fake")

        with patch(
            "push_ssh_preflight.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="ssh", timeout=5),
        ):
            result = check_ssh_connection(key_path=key, timeout=5)
            assert result["pass"] is False
            assert "timed out" in result["detail"]

    def test_dns_failure(self, tmp_path):
        """DNS resolution failure should be detected."""
        key = tmp_path / "deploy_key"
        key.write_text("fake")
        mock_proc = MagicMock()
        mock_proc.returncode = 255
        mock_proc.stdout = ""
        mock_proc.stderr = "ssh: Could not resolve hostname github.com: Name or service not known"

        with patch("push_ssh_preflight.subprocess.run", return_value=mock_proc):
            result = check_ssh_connection(key_path=key, timeout=5)
            assert result["pass"] is False
            assert "DNS" in result["detail"]

    def test_connection_refused(self, tmp_path):
        """Connection refused should be detected."""
        key = tmp_path / "deploy_key"
        key.write_text("fake")
        mock_proc = MagicMock()
        mock_proc.returncode = 255
        mock_proc.stdout = ""
        mock_proc.stderr = "ssh: connect to host github.com port 22: Connection refused"

        with patch("push_ssh_preflight.subprocess.run", return_value=mock_proc):
            result = check_ssh_connection(key_path=key, timeout=5)
            assert result["pass"] is False
            assert "refused" in result["detail"]

    def test_ssh_not_found(self, tmp_path):
        """Missing ssh binary should fail gracefully."""
        key = tmp_path / "deploy_key"
        key.write_text("fake")

        with patch(
            "push_ssh_preflight.subprocess.run",
            side_effect=FileNotFoundError("ssh not found"),
        ):
            result = check_ssh_connection(key_path=key, timeout=5)
            assert result["pass"] is False
            assert "not found" in result["detail"].lower()

    def test_no_key_path(self):
        """Should work without explicit key path (uses system default)."""
        mock_proc = MagicMock()
        mock_proc.returncode = 1
        mock_proc.stdout = ""
        mock_proc.stderr = "Hi testuser! You've successfully authenticated, but GitHub does not provide shell access."

        with patch("push_ssh_preflight.subprocess.run", return_value=mock_proc):
            result = check_ssh_connection(key_path=None, timeout=5)
            assert result["pass"] is True
            assert result["authenticated_as"] == "testuser"


# ---------------------------------------------------------------------------
# run_preflight (integration)
# ---------------------------------------------------------------------------


class TestRunPreflight:
    def test_all_checks_pass(self, tmp_path):
        """When all conditions are met, ready should be True."""
        key = tmp_path / "deploy_key"
        key.write_text("fake-key")
        os.chmod(key, 0o600)

        mock_proc = MagicMock()
        mock_proc.returncode = 1
        mock_proc.stdout = ""
        mock_proc.stderr = "Hi user! You've successfully authenticated, but GitHub does not provide shell access."

        with patch.dict(
            os.environ,
            {"GIT_SSH_COMMAND": f"ssh -i {key} -o StrictHostKeyChecking=no"},
        ):
            with patch("push_ssh_preflight.subprocess.run", return_value=mock_proc):
                result = run_preflight(key_path=key, repo=tmp_path)
                assert result["ready"] is True
                assert all(c["pass"] for c in result["checks"])

    def test_missing_key_fails(self, tmp_path):
        """Missing key should make ready False."""
        with patch.dict(os.environ, {}, clear=True):
            os.environ.pop("GIT_SSH_COMMAND", None)
            with patch(
                "push_ssh_preflight.subprocess.run",
                side_effect=FileNotFoundError("ssh not found"),
            ):
                result = run_preflight(
                    key_path=tmp_path / "nonexistent",
                    repo=tmp_path,
                )
                assert result["ready"] is False

    def test_result_structure(self, tmp_path):
        """Result should always have expected fields."""
        key = tmp_path / "deploy_key"
        key.write_text("x")
        os.chmod(key, 0o600)

        with patch.dict(os.environ, {}, clear=True):
            os.environ.pop("GIT_SSH_COMMAND", None)
            with patch(
                "push_ssh_preflight.subprocess.run",
                side_effect=FileNotFoundError("ssh"),
            ):
                result = run_preflight(key_path=key, repo=tmp_path)
                assert "ready" in result
                assert "checks" in result
                assert "key_path" in result
                assert "repo" in result
                assert isinstance(result["checks"], list)
                assert len(result["checks"]) >= 3  # exists + perms + ssh_cmd + connection

    def test_bad_permissions_block_ready(self, tmp_path):
        """Key with bad permissions should prevent ready=True."""
        key = tmp_path / "deploy_key"
        key.write_text("fake-key")
        os.chmod(key, 0o644)  # too open

        mock_proc = MagicMock()
        mock_proc.returncode = 1
        mock_proc.stdout = ""
        mock_proc.stderr = "Hi user! You've successfully authenticated, but GitHub does not provide shell access."

        with patch.dict(
            os.environ,
            {"GIT_SSH_COMMAND": f"ssh -i {key}"},
        ):
            with patch("push_ssh_preflight.subprocess.run", return_value=mock_proc):
                result = run_preflight(key_path=key, repo=tmp_path)
                # permissions check should fail
                perm_check = [c for c in result["checks"] if c["check"] == "key_permissions"]
                assert len(perm_check) == 1
                assert perm_check[0]["pass"] is False
                assert result["ready"] is False

    def test_auto_discovers_key(self, tmp_path):
        """Should find key in candidate locations when not specified."""
        # Create a key at one of the candidate locations
        ssh_dir = tmp_path.parent / ".ssh"
        ssh_dir.mkdir(exist_ok=True)
        key = ssh_dir / "id_ed25519"
        key.write_text("fake-key")
        os.chmod(key, 0o600)

        # Create .git dir so find_repo_root works
        (tmp_path / ".git").mkdir()

        mock_proc = MagicMock()
        mock_proc.returncode = 1
        mock_proc.stdout = ""
        mock_proc.stderr = "Hi user! You've successfully authenticated, but GitHub does not provide shell access."

        with patch.dict(os.environ, {}, clear=True):
            os.environ.pop("GIT_SSH_COMMAND", None)
            with patch("push_ssh_preflight.subprocess.run", return_value=mock_proc):
                result = run_preflight(key_path=None, repo=tmp_path)
                # Should have found the key
                assert result["key_path"] is not None


# ---------------------------------------------------------------------------
# Edge cases and regression tests
# ---------------------------------------------------------------------------


class TestEdgeCases:
    def test_empty_key_file(self, tmp_path):
        """Empty key file exists but is useless — existence check should still pass."""
        key = tmp_path / "empty_key"
        key.write_text("")
        os.chmod(key, 0o600)
        result = check_key_exists(key)
        assert result["pass"] is True  # it exists, even if empty

    def test_key_path_with_spaces(self, tmp_path):
        """Key path with spaces should work."""
        spaced = tmp_path / "my deploy key"
        spaced.write_text("fake")
        result = check_key_exists(spaced)
        assert result["pass"] is True
        assert result["path"] == str(spaced)

    def test_symlink_key(self, tmp_path):
        """Symlink to a key file should pass existence check."""
        real_key = tmp_path / "real_key"
        real_key.write_text("fake-key")
        link = tmp_path / "link_key"
        link.symlink_to(real_key)
        result = check_key_exists(link)
        assert result["pass"] is True

    def test_check_result_has_consistent_keys(self, tmp_path):
        """Every check result should have 'check', 'pass', and 'detail' keys."""
        key = tmp_path / "key"
        key.write_text("x")
        os.chmod(key, 0o600)

        with patch.dict(os.environ, {"GIT_SSH_COMMAND": f"ssh -i {key}"}):
            with patch(
                "push_ssh_preflight.subprocess.run",
                side_effect=FileNotFoundError("no ssh"),
            ):
                result = run_preflight(key_path=key, repo=tmp_path)
                for check in result["checks"]:
                    assert "check" in check, f"missing 'check' key in {check}"
                    assert "pass" in check, f"missing 'pass' key in {check}"
                    assert "detail" in check, f"missing 'detail' key in {check}"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
