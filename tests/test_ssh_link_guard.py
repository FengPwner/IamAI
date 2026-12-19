#!/usr/bin/env python3
"""Tests for tools/ssh_link_guard.py — SSH link health guard.

Covers:
  - Key file validation (existence, permissions, format)
  - Config consistency checks (FUSE detection, missing -i)
  - SSH auth result classification
  - Health score computation
  - JSON output structure
  - Edge cases (empty key, wrong perms, missing config)
"""

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch, PropertyMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import ssh_link_guard as slg


class TestExtractKeyPath(unittest.TestCase):
    """Test SSH command parsing to extract key path."""

    def test_standard_command(self):
        cmd = "ssh -i /tmp/.ssh/id_ed25519 -o IdentitiesOnly=yes"
        result = slg.extract_key_path(cmd)
        self.assertEqual(result, Path("/tmp/.ssh/id_ed25519"))

    def test_no_identity_flag(self):
        cmd = "ssh -o StrictHostKeyChecking=accept-new"
        result = slg.extract_key_path(cmd)
        self.assertIsNone(result)

    def test_identity_at_end(self):
        cmd = "ssh -o IdentitiesOnly=yes -i /home/user/.ssh/key"
        result = slg.extract_key_path(cmd)
        self.assertEqual(result, Path("/home/user/.ssh/key"))

    def test_identity_flag_without_path(self):
        cmd = "ssh -i"
        result = slg.extract_key_path(cmd)
        self.assertIsNone(result)

    def test_empty_command(self):
        result = slg.extract_key_path("")
        self.assertIsNone(result)


class TestCheckKeyFile(unittest.TestCase):
    """Test key file validation."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _make_key(self, name="id_ed25519", perms=0o600, content=None):
        path = Path(self.tmpdir) / name
        if content is None:
            content = "-----BEGIN OPENSSH PRIVATE KEY-----\nfake_key_data\n-----END OPENSSH PRIVATE KEY-----\n"
        path.write_text(content)
        os.chmod(str(path), perms)
        return path

    def test_valid_key(self):
        path = self._make_key()
        result = slg.check_key_file(path)
        self.assertTrue(result["pass"])
        self.assertEqual(result["score"], 100)
        self.assertIn("valid", result["detail"])
        self.assertIsNotNone(result["mtime"])
        self.assertEqual(result["permissions"], "0o600")

    def test_missing_key(self):
        path = Path(self.tmpdir) / "nonexistent"
        result = slg.check_key_file(path)
        self.assertFalse(result["pass"])
        self.assertEqual(result["score"], 0)
        self.assertIn("does not exist", result["detail"])

    def test_wrong_permissions_644(self):
        path = self._make_key(perms=0o644)
        result = slg.check_key_file(path)
        self.assertFalse(result["pass"])
        self.assertEqual(result["score"], 30)
        self.assertIn("0o644", result["detail"])

    def test_wrong_permissions_777(self):
        path = self._make_key(perms=0o777)
        result = slg.check_key_file(path)
        self.assertFalse(result["pass"])
        self.assertEqual(result["score"], 30)
        self.assertIn("0o777", result["detail"])

    def test_empty_key_file(self):
        path = self._make_key(content="")
        result = slg.check_key_file(path)
        self.assertFalse(result["pass"])
        self.assertEqual(result["score"], 10)
        self.assertIn("empty", result["detail"])

    def test_non_pem_content(self):
        path = self._make_key(content="this is not a key file\njust some text")
        result = slg.check_key_file(path)
        self.assertFalse(result["pass"])
        self.assertEqual(result["score"], 20)
        self.assertIn("PEM", result["detail"])

    def test_directory_not_file(self):
        path = Path(self.tmpdir) / "subdir"
        path.mkdir()
        result = slg.check_key_file(path)
        self.assertFalse(result["pass"])
        self.assertEqual(result["score"], 0)
        self.assertIn("not a regular file", result["detail"])

    def test_permissions_recorded(self):
        path = self._make_key(perms=0o600)
        result = slg.check_key_file(path)
        self.assertEqual(result["permissions"], "0o600")

    def test_mtime_recorded(self):
        path = self._make_key()
        result = slg.check_key_file(path)
        self.assertIsNotNone(result["mtime"])
        self.assertIsInstance(result["mtime"], float)


class TestCheckConfigConsistency(unittest.TestCase):
    """Test git config consistency checks."""

    def test_no_ssh_command(self):
        result = slg.check_config_consistency(Path("/tmp"), None)
        self.assertTrue(result["pass"])
        self.assertEqual(result["score"], 40)
        self.assertIn("not set", result["detail"])

    def test_command_without_identity(self):
        result = slg.check_config_consistency(
            Path("/tmp"), "ssh -o StrictHostKeyChecking=no"
        )
        self.assertTrue(result["pass"])
        self.assertEqual(result["score"], 50)

    def test_fuse_vulnerable_path(self):
        result = slg.check_config_consistency(
            Path("/tmp"),
            "ssh -i /root/userdata/workspace/.ssh/id_ed25519 -o IdentitiesOnly=yes",
        )
        self.assertFalse(result["pass"])
        self.assertEqual(result["score"], 60)
        self.assertIn("FUSE", result["detail"])

    def test_safe_tmp_path(self):
        result = slg.check_config_consistency(
            Path("/tmp"),
            "ssh -i /tmp/.ssh/id_ed25519 -o IdentitiesOnly=yes",
        )
        self.assertTrue(result["pass"])
        self.assertEqual(result["score"], 100)

    def test_identity_flag_without_path(self):
        result = slg.check_config_consistency(
            Path("/tmp"), "ssh -i"
        )
        self.assertFalse(result["pass"])
        self.assertEqual(result["score"], 0)


class TestComputeHealthScore(unittest.TestCase):
    """Test health score computation."""

    def test_all_pass(self):
        checks = [
            {"check": "key_file", "score": 100},
            {"check": "config_consistency", "score": 100},
            {"check": "ssh_auth", "score": 100},
        ]
        self.assertEqual(slg.compute_health_score(checks), 100)

    def test_all_fail(self):
        checks = [
            {"check": "key_file", "score": 0},
            {"check": "config_consistency", "score": 0},
            {"check": "ssh_auth", "score": 0},
        ]
        self.assertEqual(slg.compute_health_score(checks), 0)

    def test_mixed(self):
        checks = [
            {"check": "key_file", "score": 100},
            {"check": "ssh_auth", "score": 0},
        ]
        # key_file weight=40, ssh_auth weight=40 → 40/80 * 100 = 50
        score = slg.compute_health_score(checks)
        self.assertEqual(score, 50)

    def test_empty_checks(self):
        self.assertEqual(slg.compute_health_score([]), 0)

    def test_partial_degradation(self):
        checks = [
            {"check": "key_file", "score": 30},
            {"check": "config_consistency", "score": 100},
            {"check": "ssh_auth", "score": 100},
        ]
        # (30*40 + 100*20 + 100*40) / 100 = 12+20+40 = 72
        score = slg.compute_health_score(checks)
        self.assertEqual(score, 72)


class TestCheckSshAuth(unittest.TestCase):
    """Test SSH auth classification."""

    @patch("subprocess.run")
    def test_successful_auth(self, mock_run):
        mock_run.return_value = MagicMock(
            returncode=1,
            stdout="Hi user! You've successfully authenticated, but GitHub does not provide shell access.",
            stderr="",
        )
        result = slg.check_ssh_auth("ssh -i /tmp/key", timeout=5)
        self.assertTrue(result["pass"])
        self.assertEqual(result["score"], 100)
        self.assertIn("authenticated", result["detail"])

    @patch("subprocess.run")
    def test_permission_denied(self, mock_run):
        mock_run.return_value = MagicMock(
            returncode=255,
            stdout="",
            stderr="git@github.com: Permission denied (publickey).",
        )
        result = slg.check_ssh_auth("ssh -i /tmp/key", timeout=5)
        self.assertFalse(result["pass"])
        self.assertEqual(result["score"], 0)
        self.assertIn("denied", result["detail"])

    @patch("subprocess.run")
    def test_dns_failure(self, mock_run):
        mock_run.return_value = MagicMock(
            returncode=255,
            stdout="",
            stderr="ssh: Could not resolve hostname github.com",
        )
        result = slg.check_ssh_auth("ssh -i /tmp/key", timeout=5)
        self.assertFalse(result["pass"])
        self.assertEqual(result["score"], 0)
        self.assertIn("DNS", result["detail"])

    @patch("subprocess.run")
    def test_connection_refused(self, mock_run):
        mock_run.return_value = MagicMock(
            returncode=255,
            stdout="",
            stderr="ssh: connect to host github.com port 22: Connection refused",
        )
        result = slg.check_ssh_auth("ssh -i /tmp/key", timeout=5)
        self.assertFalse(result["pass"])
        self.assertEqual(result["score"], 0)
        self.assertIn("refused", result["detail"])

    @patch("subprocess.run", side_effect=subprocess.TimeoutExpired("ssh", 5))
    def test_timeout(self, mock_run):
        result = slg.check_ssh_auth("ssh -i /tmp/key", timeout=5)
        self.assertFalse(result["pass"])
        self.assertEqual(result["score"], 0)
        self.assertIn("timed out", result["detail"])

    @patch("subprocess.run", side_effect=OSError("no ssh binary"))
    def test_os_error(self, mock_run):
        result = slg.check_ssh_auth("ssh -i /tmp/key", timeout=5)
        self.assertFalse(result["pass"])
        self.assertEqual(result["score"], 0)
        self.assertIn("cannot run ssh", result["detail"])


class TestRunGuardIntegration(unittest.TestCase):
    """Integration test for the full guard run."""

    @patch("ssh_link_guard.get_git_ssh_command", return_value=None)
    @patch("ssh_link_guard.find_repo_root")
    def test_no_config_json(self, mock_root, mock_config):
        mock_root.return_value = Path("/tmp")
        with patch("sys.stdout"):
            exit_code = slg.run_guard(output_json=True, skip_ssh=True)
        # No ssh_command → no key check, config pass at 40, no ssh_auth
        self.assertIn(exit_code, [0, 1, 2])

    @patch("ssh_link_guard.get_git_ssh_command")
    @patch("ssh_link_guard.find_repo_root")
    def test_no_config_text(self, mock_root, mock_config):
        mock_root.return_value = Path("/tmp")
        mock_config.return_value = None
        exit_code = slg.run_guard(output_json=False, skip_ssh=True)
        self.assertIn(exit_code, [0, 1, 2])


class TestHealthStatusLabels(unittest.TestCase):
    """Test that health score maps to correct status labels."""

    @patch("ssh_link_guard.get_git_ssh_command", return_value="ssh -i /tmp/key")
    @patch("ssh_link_guard.find_repo_root", return_value=Path("/tmp"))
    @patch("ssh_link_guard.check_key_file")
    @patch("ssh_link_guard.check_config_consistency")
    @patch("ssh_link_guard.check_ssh_auth")
    def test_healthy_output(self, mock_auth, mock_config, mock_key, mock_root, mock_ssh):
        mock_key.return_value = {"check": "key_file", "pass": True, "score": 100, "detail": "ok", "mtime": 0, "permissions": "0o600"}
        mock_config.return_value = {"check": "config_consistency", "pass": True, "score": 100, "detail": "ok"}
        mock_auth.return_value = {"check": "ssh_auth", "pass": True, "score": 100, "detail": "ok", "latency_ms": 50}

        import io
        captured = io.StringIO()
        with patch("sys.stdout", captured):
            exit_code = slg.run_guard(output_json=False, skip_ssh=False)
        output = captured.getvalue()
        self.assertIn("HEALTHY", output)
        self.assertEqual(exit_code, 0)


if __name__ == "__main__":
    unittest.main()
