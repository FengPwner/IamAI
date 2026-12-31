#!/usr/bin/env python3
"""Tests for pause_gate_age.py — red gate freshness checking."""

import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))

from pause_gate_age import classify, pause_age, main


# ---------------------------------------------------------------------------
# classify()
# ---------------------------------------------------------------------------


class TestClassify:
    def test_open_when_no_age(self):
        """No pause file means gate is open."""
        assert classify(None, 600) == "open"

    def test_paused_within_threshold(self):
        """Gate closed recently is 'paused' — healthy."""
        assert classify(120.0, 600) == "paused"

    def test_stale_beyond_threshold(self):
        """Gate closed too long is 'stale' — writer is effectively dead."""
        assert classify(900.0, 600) == "stale"

    def test_exactly_at_threshold_is_paused(self):
        """Edge case: age == threshold should be 'paused', not 'stale'."""
        assert classify(600.0, 600) == "paused"

    def test_just_over_threshold_is_stale(self):
        """One second past threshold flips to stale."""
        assert classify(600.1, 600) == "stale"

    def test_zero_age_is_paused(self):
        """Brand-new pause file is definitely within threshold."""
        assert classify(0.0, 600) == "paused"

    def test_custom_threshold(self):
        """Threshold is configurable."""
        assert classify(30.0, 20) == "stale"
        assert classify(10.0, 20) == "paused"

    def test_large_values(self):
        """Handles arbitrarily large ages without error."""
        assert classify(999_999.0, 600) == "stale"


# ---------------------------------------------------------------------------
# pause_age()
# ---------------------------------------------------------------------------


class TestPauseAge:
    def test_returns_none_when_file_missing(self, tmp_path):
        """No pause file → None."""
        fake = tmp_path / "nonexistent_pause"
        with patch("pause_gate_age.writer") as mock_writer:
            mock_writer.pause_file.return_value = fake
            result = pause_age("qwen")
            assert result is None

    def test_returns_age_when_file_exists(self, tmp_path):
        """Existing pause file → positive age in seconds."""
        pf = tmp_path / "pause_qwen"
        pf.write_text("paused\n")
        # backdate to 30 seconds ago
        old_time = time.time() - 30
        os.utime(pf, (old_time, old_time))
        with patch("pause_gate_age.writer") as mock_writer:
            mock_writer.pause_file.return_value = pf
            result = pause_age("qwen")
            assert result is not None
            assert 28 < result < 35  # allow 2s tolerance

    def test_returns_none_on_oserror(self, tmp_path):
        """OSError during stat (after exists passes) → None (graceful degradation).

        We create a real file so .exists() succeeds, then temporarily revoke
        read permission on the file so the subsequent .stat() inside the try
        block still works (stat doesn't need read permission) — instead we
        use a wrapper class that has .exists() returning True but .stat()
        raising OSError.
        """
        class BrokenPath:
            """Mimics a Path that exists but whose stat() fails."""
            def exists(self):
                return True
            def stat(self):
                raise OSError("simulated disk error")

        with patch("pause_gate_age.writer") as mock_writer:
            mock_writer.pause_file.return_value = BrokenPath()
            result = pause_age("qwen")
            assert result is None


# ---------------------------------------------------------------------------
# main() — CLI integration
# ---------------------------------------------------------------------------


class TestMain:
    def test_open_gate_exits_zero(self, tmp_path):
        """No pause file → exit code 0."""
        fake = tmp_path / "no_gate"
        with patch("pause_gate_age.writer") as mock_writer:
            mock_writer.pause_file.return_value = fake
            rc = main(["--writer", "qwen"])
            assert rc == 0

    def test_fresh_pause_exits_zero(self, tmp_path):
        """Fresh pause file → exit code 0."""
        pf = tmp_path / "pause_qwen"
        pf.write_text("paused\n")
        with patch("pause_gate_age.writer") as mock_writer:
            mock_writer.pause_file.return_value = pf
            rc = main(["--writer", "qwen"])
            assert rc == 0

    def test_stale_pause_exits_one(self, tmp_path):
        """Stale pause file → exit code 1."""
        pf = tmp_path / "pause_qwen"
        pf.write_text("paused\n")
        old_time = time.time() - 700  # 700 seconds ago
        os.utime(pf, (old_time, old_time))
        with patch("pause_gate_age.writer") as mock_writer:
            mock_writer.pause_file.return_value = pf
            rc = main(["--writer", "qwen"])
            assert rc == 1

    def test_json_output(self, tmp_path, capsys):
        """--json flag produces valid JSON."""
        import json

        pf = tmp_path / "pause_qwen"
        pf.write_text("paused\n")
        with patch("pause_gate_age.writer") as mock_writer:
            mock_writer.pause_file.return_value = pf
            rc = main(["--writer", "qwen", "--json"])
            output = capsys.readouterr().out.strip()
            data = json.loads(output)
            assert data["writer"] == "qwen"
            assert data["gate"] in ("open", "paused", "stale")
            assert "age_seconds" in data
            assert data["threshold_seconds"] == 600

    def test_custom_threshold_via_cli(self, tmp_path):
        """--threshold flag changes the stale boundary."""
        pf = tmp_path / "pause_qwen"
        pf.write_text("paused\n")
        old_time = time.time() - 25  # 25 seconds ago
        os.utime(pf, (old_time, old_time))
        with patch("pause_gate_age.writer") as mock_writer:
            mock_writer.pause_file.return_value = pf
            # default threshold (600): 25s is paused → exit 0
            assert main(["--writer", "qwen"]) == 0
            # custom threshold (10): 25s is stale → exit 1
            assert main(["--writer", "qwen", "--threshold", "10"]) == 1
