"""Tests for iamai.caretaker_briefing — visit 917 contribution.

The caretaker briefing module generates a structured status report when
a caretaker arrives. These tests verify:

    - Briefing dataclass defaults and derived properties
    - summary() output formatting under various states
    - Internal helper functions (git wrappers, process checks, gap calc)
    - brief() integration with mocked subprocess calls

Covers edge cases like missing state files, crashed processes, and
push lag warnings.

Written by QwenGo during caretaker visit 917, 2026-12-20.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import fields
from pathlib import Path
from unittest.mock import MagicMock, patch, PropertyMock

import pytest

from iamai.caretaker_briefing import (
    Briefing,
    _count_commits_since,
    _count_uncommitted,
    _longest_gap_from_state,
    _process_alive,
    _push_lag,
    brief,
)


# ---------------------------------------------------------------------------
# Briefing dataclass defaults
# ---------------------------------------------------------------------------


class TestBriefingDefaults:
    def test_default_strokes(self):
        b = Briefing()
        assert b.strokes_since_visit == 0

    def test_default_commits(self):
        b = Briefing()
        assert b.commits_since_visit == 0

    def test_default_writer_dead(self):
        b = Briefing()
        assert b.writer_alive is False

    def test_default_batch_dead(self):
        b = Briefing()
        assert b.batch_alive is False

    def test_default_no_uncommitted(self):
        b = Briefing()
        assert b.uncommitted_files == 0

    def test_default_no_push_lag(self):
        b = Briefing()
        assert b.push_lag == 0

    def test_default_no_stall(self):
        b = Briefing()
        assert b.stall_detected is False

    def test_default_cadence(self):
        b = Briefing()
        assert b.cadence_seconds == 15.0

    def test_default_warnings_empty(self):
        b = Briefing()
        assert b.warnings == []

    def test_default_duration(self):
        b = Briefing()
        assert b.duration_seconds == 0.0


# ---------------------------------------------------------------------------
# Briefing.healthy property
# ---------------------------------------------------------------------------


class TestBriefingHealthy:
    def test_all_green_is_healthy(self):
        b = Briefing(
            writer_alive=True,
            batch_alive=True,
            uncommitted_files=0,
            stall_detected=False,
            push_lag=0,
        )
        assert b.healthy is True

    def test_writer_down_not_healthy(self):
        b = Briefing(
            writer_alive=False,
            batch_alive=True,
            uncommitted_files=0,
            stall_detected=False,
            push_lag=0,
        )
        assert b.healthy is False

    def test_batch_down_not_healthy(self):
        b = Briefing(
            writer_alive=True,
            batch_alive=False,
            uncommitted_files=0,
            stall_detected=False,
            push_lag=0,
        )
        assert b.healthy is False

    def test_uncommitted_not_healthy(self):
        b = Briefing(
            writer_alive=True,
            batch_alive=True,
            uncommitted_files=5,
            stall_detected=False,
            push_lag=0,
        )
        assert b.healthy is False

    def test_stall_not_healthy(self):
        b = Briefing(
            writer_alive=True,
            batch_alive=True,
            uncommitted_files=0,
            stall_detected=True,
            push_lag=0,
        )
        assert b.healthy is False

    def test_push_lag_not_healthy(self):
        b = Briefing(
            writer_alive=True,
            batch_alive=True,
            uncommitted_files=0,
            stall_detected=False,
            push_lag=3,
        )
        assert b.healthy is False

    def test_everything_broken_not_healthy(self):
        b = Briefing(
            writer_alive=False,
            batch_alive=False,
            uncommitted_files=20,
            stall_detected=True,
            push_lag=10,
        )
        assert b.healthy is False


# ---------------------------------------------------------------------------
# Briefing.summary()
# ---------------------------------------------------------------------------


class TestBriefingSummary:
    def test_healthy_summary_contains_healthy(self):
        b = Briefing(
            writer_alive=True,
            batch_alive=True,
            uncommitted_files=0,
            stall_detected=False,
            push_lag=0,
            strokes_since_visit=10,
            commits_since_visit=3,
        )
        s = b.summary()
        assert "HEALTHY" in s

    def test_degraded_summary_contains_attention(self):
        b = Briefing(
            writer_alive=False,
            batch_alive=True,
            uncommitted_files=0,
            stall_detected=False,
            push_lag=0,
        )
        s = b.summary()
        assert "NEEDS ATTENTION" in s

    def test_summary_mentions_writer_status(self):
        b = Briefing(writer_alive=True, batch_alive=True)
        s = b.summary()
        assert "writer up" in s

    def test_summary_mentions_writer_down(self):
        b = Briefing(writer_alive=False, batch_alive=True)
        s = b.summary()
        assert "writer DOWN" in s

    def test_summary_mentions_batch_down(self):
        b = Briefing(writer_alive=True, batch_alive=False)
        s = b.summary()
        assert "batch DOWN" in s

    def test_summary_includes_stroke_count(self):
        b = Briefing(strokes_since_visit=42, commits_since_visit=5)
        s = b.summary()
        assert "42 strokes" in s

    def test_summary_includes_commit_count(self):
        b = Briefing(strokes_since_visit=42, commits_since_visit=5)
        s = b.summary()
        assert "5 commits" in s

    def test_summary_tree_clean(self):
        b = Briefing(uncommitted_files=0)
        s = b.summary()
        assert "tree clean" in s

    def test_summary_uncommitted_count(self):
        b = Briefing(uncommitted_files=7)
        s = b.summary()
        assert "7 uncommitted files" in s

    def test_summary_push_current(self):
        b = Briefing(push_lag=0)
        s = b.summary()
        assert "push current" in s

    def test_summary_push_lag(self):
        b = Briefing(push_lag=4)
        s = b.summary()
        assert "4 commits ahead of origin" in s

    def test_summary_stall_detected(self):
        b = Briefing(
            stall_detected=True,
            longest_gap_seconds=3115.0,
            cadence_seconds=15.0,
        )
        s = b.summary()
        assert "STALL" in s
        assert "3115s" in s

    def test_summary_includes_warnings(self):
        b = Briefing(warnings=["disk almost full", "ssh key expired"])
        s = b.summary()
        assert "WARNING: disk almost full" in s
        assert "WARNING: ssh key expired" in s

    def test_summary_no_stall_when_not_detected(self):
        b = Briefing(stall_detected=False)
        s = b.summary()
        assert "STALL" not in s


# ---------------------------------------------------------------------------
# _count_commits_since
# ---------------------------------------------------------------------------


class TestCountCommitsSince:
    def test_with_valid_since(self, tmp_path):
        repo = tmp_path
        with patch("iamai.caretaker_briefing._git") as mock_git:
            mock_git.return_value = MagicMock(
                returncode=0, stdout="5\n"
            )
            result = _count_commits_since(repo, "abc1234")
            assert result == 5
            mock_git.assert_called_once_with(
                repo, "rev-list", "--count", "abc1234..HEAD"
            )

    def test_since_commit_not_found_falls_back(self, tmp_path):
        repo = tmp_path
        with patch("iamai.caretaker_briefing._git") as mock_git:
            # first call fails (since_commit not found), second succeeds
            mock_git.side_effect = [
                MagicMock(returncode=1, stdout=""),
                MagicMock(returncode=0, stdout="100\n"),
            ]
            result = _count_commits_since(repo, "nonexistent")
            assert result == 100

    def test_no_since_commit_uses_total(self, tmp_path):
        repo = tmp_path
        with patch("iamai.caretaker_briefing._git") as mock_git:
            mock_git.return_value = MagicMock(returncode=0, stdout="200\n")
            result = _count_commits_since(repo, None)
            assert result == 200
            mock_git.assert_called_once_with(
                repo, "rev-list", "--count", "HEAD"
            )

    def test_git_failure_returns_zero(self, tmp_path):
        repo = tmp_path
        with patch("iamai.caretaker_briefing._git") as mock_git:
            mock_git.return_value = MagicMock(returncode=128, stdout="")
            result = _count_commits_since(repo, None)
            assert result == 0


# ---------------------------------------------------------------------------
# _count_uncommitted
# ---------------------------------------------------------------------------


class TestCountUncommitted:
    def test_clean_tree(self, tmp_path):
        with patch("iamai.caretaker_briefing._git") as mock_git:
            mock_git.return_value = MagicMock(returncode=0, stdout="")
            result = _count_uncommitted(tmp_path)
            assert result == 0

    def test_modified_files(self, tmp_path):
        with patch("iamai.caretaker_briefing._git") as mock_git:
            mock_git.return_value = MagicMock(
                returncode=0,
                stdout=" M data/strokes.jsonl\n M data/writer_state.json\n",
            )
            result = _count_uncommitted(tmp_path)
            assert result == 2

    def test_staged_and_unstaged(self, tmp_path):
        with patch("iamai.caretaker_briefing._git") as mock_git:
            mock_git.return_value = MagicMock(
                returncode=0,
                stdout="M  notes/foo.md\n M notes/bar.md\n?? new_file.md\n",
            )
            result = _count_uncommitted(tmp_path)
            assert result == 3

    def test_git_failure_returns_zero(self, tmp_path):
        with patch("iamai.caretaker_briefing._git") as mock_git:
            mock_git.return_value = MagicMock(returncode=128, stdout="")
            result = _count_uncommitted(tmp_path)
            assert result == 0


# ---------------------------------------------------------------------------
# _push_lag
# ---------------------------------------------------------------------------


class TestPushLag:
    def test_no_lag(self, tmp_path):
        with patch("iamai.caretaker_briefing._git") as mock_git:
            mock_git.return_value = MagicMock(returncode=0, stdout="0\n")
            result = _push_lag(tmp_path)
            assert result == 0

    def test_three_ahead(self, tmp_path):
        with patch("iamai.caretaker_briefing._git") as mock_git:
            mock_git.return_value = MagicMock(returncode=0, stdout="3\n")
            result = _push_lag(tmp_path)
            assert result == 3

    def test_git_failure_returns_zero(self, tmp_path):
        with patch("iamai.caretaker_briefing._git") as mock_git:
            mock_git.return_value = MagicMock(returncode=128, stdout="")
            result = _push_lag(tmp_path)
            assert result == 0

    def test_uses_origin_main(self, tmp_path):
        with patch("iamai.caretaker_briefing._git") as mock_git:
            mock_git.return_value = MagicMock(returncode=0, stdout="0\n")
            _push_lag(tmp_path)
            mock_git.assert_called_once_with(
                tmp_path, "rev-list", "--count", "origin/main..HEAD"
            )


# ---------------------------------------------------------------------------
# _process_alive
# ---------------------------------------------------------------------------


class TestProcessAlive:
    def test_process_found(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            result = _process_alive("", "writer_loop.*qwen")
            assert result is True

    def test_process_not_found(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=1)
            result = _process_alive("", "writer_loop.*qwen")
            assert result is False

    def test_pgrep_not_installed(self):
        with patch("subprocess.run", side_effect=FileNotFoundError):
            result = _process_alive("", "writer_loop.*qwen")
            assert result is False

    def test_timeout_returns_false(self):
        with patch(
            "subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="pgrep", timeout=5),
        ):
            result = _process_alive("", "writer_loop.*qwen")
            assert result is False


# ---------------------------------------------------------------------------
# _longest_gap_from_state
# ---------------------------------------------------------------------------


class TestLongestGapFromState:
    def test_no_state_file(self, tmp_path):
        result = _longest_gap_from_state(tmp_path, "qwen")
        assert result == 0.0

    def test_empty_history(self, tmp_path):
        state_dir = tmp_path / "data"
        state_dir.mkdir()
        state_file = state_dir / "writer_state.qwen.json"
        state_file.write_text(json.dumps({"history": []}))
        result = _longest_gap_from_state(tmp_path, "qwen")
        assert result == 0.0

    def test_single_entry(self, tmp_path):
        state_dir = tmp_path / "data"
        state_dir.mkdir()
        state_file = state_dir / "writer_state.qwen.json"
        state_file.write_text(json.dumps({
            "history": [{"timestamp": 1000}]
        }))
        result = _longest_gap_from_state(tmp_path, "qwen")
        assert result == 0.0

    def test_two_entries_with_gap(self, tmp_path):
        state_dir = tmp_path / "data"
        state_dir.mkdir()
        state_file = state_dir / "writer_state.qwen.json"
        state_file.write_text(json.dumps({
            "history": [
                {"timestamp": 1000},
                {"timestamp": 1015},
            ]
        }))
        result = _longest_gap_from_state(tmp_path, "qwen")
        assert result == 15.0

    def test_multiple_entries_finds_max(self, tmp_path):
        state_dir = tmp_path / "data"
        state_dir.mkdir()
        state_file = state_dir / "writer_state.qwen.json"
        state_file.write_text(json.dumps({
            "history": [
                {"timestamp": 1000},
                {"timestamp": 1015},  # gap 15
                {"timestamp": 1020},  # gap 5
                {"timestamp": 1100},  # gap 80
                {"timestamp": 1110},  # gap 10
            ]
        }))
        result = _longest_gap_from_state(tmp_path, "qwen")
        assert result == 80.0

    def test_invalid_json_returns_zero(self, tmp_path):
        state_dir = tmp_path / "data"
        state_dir.mkdir()
        state_file = state_dir / "writer_state.qwen.json"
        state_file.write_text("not valid json{{{")
        result = _longest_gap_from_state(tmp_path, "qwen")
        assert result == 0.0

    def test_missing_timestamps_skipped(self, tmp_path):
        """Entries without a timestamp are treated as 0 (falsy), so the
        `if t_prev and t_curr` guard skips those pairs entirely."""
        state_dir = tmp_path / "data"
        state_dir.mkdir()
        state_file = state_dir / "writer_state.qwen.json"
        state_file.write_text(json.dumps({
            "history": [
                {"timestamp": 1000},
                {"no_timestamp": True},
                {"timestamp": 1050},
            ]
        }))
        # pair [0]→[1]: t_prev=1000, t_curr=0 (missing) → skipped
        # pair [1]→[2]: t_prev=0 (missing), t_curr=1050 → skipped
        # all pairs skipped → max_gap stays 0
        result = _longest_gap_from_state(tmp_path, "qwen")
        assert result == 0.0

    def test_mixed_valid_and_invalid(self, tmp_path):
        """Valid timestamps around an invalid one still produce gaps."""
        state_dir = tmp_path / "data"
        state_dir.mkdir()
        state_file = state_dir / "writer_state.qwen.json"
        state_file.write_text(json.dumps({
            "history": [
                {"timestamp": 1000},
                {"timestamp": 1020},
                {"no_timestamp": True},
                {"timestamp": 1100},
            ]
        }))
        # pair [0]→[1]: 1000→1020 gap=20 (valid)
        # pair [1]→[2]: 1020→0 skipped
        # pair [2]→[3]: 0→1100 skipped
        result = _longest_gap_from_state(tmp_path, "qwen")
        assert result == 20.0

    def test_out_of_order_timestamps_uses_abs(self, tmp_path):
        state_dir = tmp_path / "data"
        state_dir.mkdir()
        state_file = state_dir / "writer_state.qwen.json"
        state_file.write_text(json.dumps({
            "history": [
                {"timestamp": 1100},
                {"timestamp": 1000},  # earlier than previous
            ]
        }))
        result = _longest_gap_from_state(tmp_path, "qwen")
        assert result == 100.0


# ---------------------------------------------------------------------------
# brief() integration (fully mocked)
# ---------------------------------------------------------------------------


class TestBriefIntegration:
    def _mock_git(self, *args, **kwargs):
        """Return canned responses based on the git subcommand."""
        cmd = args[1] if len(args) > 1 else ""
        if cmd == "rev-list":
            return MagicMock(returncode=0, stdout="0\n")
        if cmd == "status":
            return MagicMock(returncode=0, stdout="")
        if cmd == "remote":
            return MagicMock(returncode=0, stdout="https://github.com/FengPwner/IamAI.git")
        return MagicMock(returncode=0, stdout="")

    @patch("iamai.caretaker_briefing._process_alive", return_value=True)
    @patch("iamai.caretaker_briefing._git")
    @patch("iamai.caretaker_briefing._longest_gap_from_state", return_value=7.0)
    def test_healthy_brief(self, mock_gap, mock_git, mock_alive, tmp_path):
        mock_git.side_effect = self._mock_git

        b = brief(repo_path=tmp_path, since_commit="abc1234")

        assert b.writer_alive is True
        assert b.batch_alive is True
        assert b.strokes_since_visit >= 0
        assert b.longest_gap_seconds == 7.0
        assert b.stall_detected is False
        assert b.healthy is True
        assert b.duration_seconds >= 0

    @patch("iamai.caretaker_briefing._process_alive", return_value=False)
    @patch("iamai.caretaker_briefing._git")
    @patch("iamai.caretaker_briefing._longest_gap_from_state", return_value=500.0)
    def test_degraded_brief(self, mock_gap, mock_git, mock_alive, tmp_path):
        mock_git.side_effect = self._mock_git

        b = brief(repo_path=tmp_path, since_commit=None, cadence=15.0)

        assert b.writer_alive is False
        assert b.batch_alive is False
        assert b.stall_detected is True  # 500 > 2*15
        assert b.healthy is False
        assert len(b.warnings) >= 2  # writer + batch warnings

    @patch("iamai.caretaker_briefing._process_alive", return_value=True)
    @patch("iamai.caretaker_briefing._git")
    @patch("iamai.caretaker_briefing._longest_gap_from_state", return_value=0.0)
    def test_push_lag_warning(self, mock_gap, mock_git, mock_alive, tmp_path):
        def git_with_lag(*args, **kwargs):
            cmd = args[1] if len(args) > 1 else ""
            if cmd == "rev-list" and "origin/main" in str(args):
                return MagicMock(returncode=0, stdout="5\n")
            return self._mock_git(*args, **kwargs)

        mock_git.side_effect = git_with_lag

        b = brief(repo_path=tmp_path)
        assert b.push_lag == 5
        assert any("push lag" in w for w in b.warnings)

    @patch("iamai.caretaker_briefing._process_alive", return_value=True)
    @patch("iamai.caretaker_briefing._git")
    @patch("iamai.caretaker_briefing._longest_gap_from_state", return_value=0.0)
    def test_custom_cadence(self, mock_gap, mock_git, mock_alive, tmp_path):
        mock_git.side_effect = self._mock_git

        b = brief(repo_path=tmp_path, cadence=60.0)
        assert b.cadence_seconds == 60.0

    @patch("iamai.caretaker_briefing._process_alive", return_value=True)
    @patch("iamai.caretaker_briefing._git")
    @patch("iamai.caretaker_briefing._longest_gap_from_state", return_value=0.0)
    def test_custom_writer_id(self, mock_gap, mock_git, mock_alive, tmp_path):
        mock_git.side_effect = self._mock_git

        b = brief(repo_path=tmp_path, writer_id="doubao")
        # Verify pgrep was called with doubao pattern
        assert mock_alive.call_count >= 1
        # The process_alive calls should include the writer_id in the pattern
        calls = [str(c) for c in mock_alive.call_args_list]
        assert any("doubao" in c for c in calls)

    @patch("iamai.caretaker_briefing._process_alive", return_value=True)
    @patch("iamai.caretaker_briefing._git")
    @patch("iamai.caretaker_briefing._longest_gap_from_state", return_value=0.0)
    def test_duration_is_nonnegative(self, mock_gap, mock_git, mock_alive, tmp_path):
        mock_git.side_effect = self._mock_git

        b = brief(repo_path=tmp_path)
        assert b.duration_seconds >= 0

    @patch("iamai.caretaker_briefing._process_alive", return_value=True)
    @patch("iamai.caretaker_briefing._git")
    @patch("iamai.caretaker_briefing._longest_gap_from_state", return_value=31.0)
    def test_stall_threshold_boundary(self, mock_gap, mock_git, mock_alive, tmp_path):
        """31s gap with 15s cadence → threshold is 30s → stall detected."""
        mock_git.side_effect = self._mock_git

        b = brief(repo_path=tmp_path, cadence=15.0)
        assert b.stall_detected is True  # 31 > 30

    @patch("iamai.caretaker_briefing._process_alive", return_value=True)
    @patch("iamai.caretaker_briefing._git")
    @patch("iamai.caretaker_briefing._longest_gap_from_state", return_value=29.0)
    def test_no_stall_below_threshold(self, mock_gap, mock_git, mock_alive, tmp_path):
        """29s gap with 15s cadence → threshold is 30s → no stall."""
        mock_git.side_effect = self._mock_git

        b = brief(repo_path=tmp_path, cadence=15.0)
        assert b.stall_detected is False


# ---------------------------------------------------------------------------
# Briefing.summary() determinism
# ---------------------------------------------------------------------------


class TestSummaryDeterminism:
    def test_same_input_same_output(self):
        b = Briefing(
            writer_alive=True,
            batch_alive=True,
            strokes_since_visit=10,
            commits_since_visit=3,
            uncommitted_files=0,
            push_lag=0,
            stall_detected=False,
        )
        s1 = b.summary()
        s2 = b.summary()
        assert s1 == s2

    def test_summary_is_string(self):
        b = Briefing()
        assert isinstance(b.summary(), str)

    def test_summary_not_empty(self):
        b = Briefing()
        assert len(b.summary()) > 0
