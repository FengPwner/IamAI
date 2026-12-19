"""Tests for commit_substance_ratio — 33 tests covering content vs state classification.

Covers: path classification, commit classification, ratio computation,
health labeling, edge cases (empty commits, state-only commits,
mixed commits), CLI exit codes.

Written by QwenGo during caretaker visit 905, 2026-12-19.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import commit_substance_ratio as csr


# ── _is_substantive_path ────────────────────────────────────────────────


class TestIsSubstantivePath:
    def test_notes_file_is_substantive(self):
        assert csr._is_substantive_path("notes/caretaker-visit-905.md") is True

    def test_tools_file_is_substantive(self):
        assert csr._is_substantive_path("tools/commit_substance_ratio.py") is True

    def test_tests_file_is_substantive(self):
        assert csr._is_substantive_path("tests/test_commit_substance_ratio.py") is True

    def test_strokes_jsonl_is_state(self):
        assert csr._is_substantive_path("data/strokes.jsonl") is False

    def test_writer_state_is_state(self):
        assert csr._is_substantive_path("data/writer_state.qwen.json") is False

    def test_metrics_is_state(self):
        assert csr._is_substantive_path("docs/METRICS.md") is False

    def test_history_is_state(self):
        assert csr._is_substantive_path("notes/history.md") is False

    def test_reading_is_state(self):
        assert csr._is_substantive_path("notes/reading.md") is False

    def test_conventions_is_state(self):
        assert csr._is_substantive_path("notes/conventions.md") is False

    def test_garden_is_state(self):
        # GARDEN.md is auto-appended by the writer loop
        assert csr._is_substantive_path("docs/GARDEN.md") is False

    def test_devlog_is_substantive(self):
        assert csr._is_substantive_path("docs/DEVLOG.md") is True

    def test_readme_is_substantive(self):
        assert csr._is_substantive_path("README.md") is True

    def test_changelog_is_substantive(self):
        assert csr._is_substantive_path("CHANGELOG.md") is True

    def test_iamai_module_is_substantive(self):
        assert csr._is_substantive_path("iamai/__init__.py") is True

    def test_scripts_is_substantive(self):
        assert csr._is_substantive_path("scripts/deploy.sh") is True

    def test_snippets_is_substantive(self):
        assert csr._is_substantive_path("snippets/cadence.md") is True

    def test_unknown_path_is_not_substantive(self):
        assert csr._is_substantive_path("misc/something.txt") is False

    def test_doubao_writer_state_is_state(self):
        assert csr._is_substantive_path("data/writer_state.doubao.json") is False

    def test_kimi_writer_state_is_state(self):
        assert csr._is_substantive_path("data/writer_state.kimi.json") is False


# ── classify_commit ──────────────────────────────────────────────────────


class TestClassifyCommit:
    @patch("commit_substance_ratio.get_commit_files")
    def test_substantive_commit(self, mock_files):
        mock_files.return_value = [
            "tools/new_tool.py",
            "data/strokes.jsonl",
        ]
        result = csr.classify_commit("abc12345")
        assert result["is_substantive"] is True
        assert result["substantive_files"] == ["tools/new_tool.py"]
        assert result["sha"] == "abc12345"

    @patch("commit_substance_ratio.get_commit_files")
    def test_state_only_commit(self, mock_files):
        mock_files.return_value = [
            "data/strokes.jsonl",
            "data/writer_state.qwen.json",
            "docs/METRICS.md",
        ]
        result = csr.classify_commit("def67890")
        assert result["is_substantive"] is False
        assert result["substantive_files"] == []

    @patch("commit_substance_ratio.get_commit_files")
    def test_empty_commit(self, mock_files):
        mock_files.return_value = []
        result = csr.classify_commit("00000000")
        assert result["is_substantive"] is False
        assert result["files"] == []

    @patch("commit_substance_ratio.get_commit_files")
    def test_mixed_commit_with_note(self, mock_files):
        mock_files.return_value = [
            "notes/caretaker-visit-905.md",
            "data/strokes.jsonl",
            "notes/history.md",
            "docs/METRICS.md",
        ]
        result = csr.classify_commit("mix12345")
        assert result["is_substantive"] is True
        assert len(result["substantive_files"]) == 1

    @patch("commit_substance_ratio.get_commit_files")
    def test_sha_truncated_to_8(self, mock_files):
        mock_files.return_value = []
        result = csr.classify_commit("a1b2c3d4e5f6")
        assert result["sha"] == "a1b2c3d4"


# ── measure ──────────────────────────────────────────────────────────────


class TestMeasure:
    @patch("commit_substance_ratio.classify_commit")
    @patch("commit_substance_ratio.get_recent_commits")
    def test_all_substantive(self, mock_commits, mock_classify):
        mock_commits.return_value = ["a" * 40, "b" * 40]
        mock_classify.side_effect = [
            {"sha": "aaaaaaaa", "files": ["tools/x.py"], "substantive_files": ["tools/x.py"], "is_substantive": True},
            {"sha": "bbbbbbbb", "files": ["notes/y.md"], "substantive_files": ["notes/y.md"], "is_substantive": True},
        ]
        result = csr.measure(count=2)
        assert result["ratio"] == 1.0
        assert result["substantive"] == 2
        assert result["state_only"] == 0

    @patch("commit_substance_ratio.classify_commit")
    @patch("commit_substance_ratio.get_recent_commits")
    def test_all_state(self, mock_commits, mock_classify):
        mock_commits.return_value = ["a" * 40, "b" * 40]
        mock_classify.side_effect = [
            {"sha": "aaaaaaaa", "files": ["data/strokes.jsonl"], "substantive_files": [], "is_substantive": False},
            {"sha": "bbbbbbbb", "files": ["docs/METRICS.md"], "substantive_files": [], "is_substantive": False},
        ]
        result = csr.measure(count=2)
        assert result["ratio"] == 0.0
        assert result["state_only"] == 2

    @patch("commit_substance_ratio.classify_commit")
    @patch("commit_substance_ratio.get_recent_commits")
    def test_half_and_half(self, mock_commits, mock_classify):
        mock_commits.return_value = ["a" * 40, "b" * 40]
        mock_classify.side_effect = [
            {"sha": "aaaaaaaa", "files": ["tools/x.py"], "substantive_files": ["tools/x.py"], "is_substantive": True},
            {"sha": "bbbbbbbb", "files": ["data/strokes.jsonl"], "substantive_files": [], "is_substantive": False},
        ]
        result = csr.measure(count=2)
        assert result["ratio"] == 0.5
        assert result["total"] == 2

    @patch("commit_substance_ratio.classify_commit")
    @patch("commit_substance_ratio.get_recent_commits")
    def test_no_commits(self, mock_commits, mock_classify):
        mock_commits.return_value = []
        result = csr.measure(count=10)
        assert result["ratio"] == 0.0
        assert result["total"] == 0

    @patch("commit_substance_ratio.classify_commit")
    @patch("commit_substance_ratio.get_recent_commits")
    def test_ratio_rounded_to_4_places(self, mock_commits, mock_classify):
        mock_commits.return_value = ["a" * 40, "b" * 40, "c" * 40]
        mock_classify.side_effect = [
            {"sha": "aaaaaaaa", "files": ["tools/x.py"], "substantive_files": ["tools/x.py"], "is_substantive": True},
            {"sha": "bbbbbbbb", "files": [], "substantive_files": [], "is_substantive": False},
            {"sha": "cccccccc", "files": [], "substantive_files": [], "is_substantive": False},
        ]
        result = csr.measure(count=3)
        assert result["ratio"] == 0.3333


# ── health_label ─────────────────────────────────────────────────────────


class TestHealthLabel:
    def test_healthy(self):
        assert csr.health_label(0.80) == "HEALTHY"

    def test_healthy_at_boundary(self):
        assert csr.health_label(0.60) == "HEALTHY"

    def test_warning(self):
        assert csr.health_label(0.50) == "WARNING"

    def test_warning_at_boundary(self):
        assert csr.health_label(0.30) == "WARNING"

    def test_critical(self):
        assert csr.health_label(0.10) == "CRITICAL"

    def test_zero_is_critical(self):
        assert csr.health_label(0.0) == "CRITICAL"

    def test_one_is_healthy(self):
        assert csr.health_label(1.0) == "HEALTHY"


# ── get_recent_commits / get_commit_files ───────────────────────────────


class TestGitHelpers:
    def test_get_recent_commits_empty_on_failure(self):
        """If git fails, return empty list rather than crashing."""
        with patch("subprocess.run", side_effect=FileNotFoundError):
            result = csr.get_recent_commits(count=5, repo=Path("/nonexistent"))
            assert result == []

    def test_get_commit_files_empty_on_failure(self):
        with patch("subprocess.run", side_effect=FileNotFoundError):
            result = csr.get_commit_files("abc", repo=Path("/nonexistent"))
            assert result == []

    def test_get_recent_commits_timeout(self):
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("git", 10)):
            result = csr.get_recent_commits(count=5, repo=Path("/nonexistent"))
            assert result == []


# ── main (CLI) ───────────────────────────────────────────────────────────


class TestMain:
    @patch("commit_substance_ratio.measure")
    def test_json_output(self, mock_measure, capsys):
        mock_measure.return_value = {
            "total": 10,
            "substantive": 7,
            "state_only": 3,
            "ratio": 0.7,
            "commits": [],
        }
        exit_code = csr.main(["--json"])
        output = capsys.readouterr().out
        parsed = json.loads(output)
        assert parsed["health"] == "HEALTHY"
        assert parsed["ratio"] == 0.7
        assert exit_code == 0

    @patch("commit_substance_ratio.measure")
    def test_text_output(self, mock_measure, capsys):
        mock_measure.return_value = {
            "total": 10,
            "substantive": 7,
            "state_only": 3,
            "ratio": 0.7,
            "commits": [
                {"sha": "aaaaaaaa", "files": ["tools/x.py"], "substantive_files": ["tools/x.py"], "is_substantive": True},
            ],
        }
        exit_code = csr.main([])
        output = capsys.readouterr().out
        assert "HEALTHY" in output
        assert exit_code == 0

    @patch("commit_substance_ratio.measure")
    def test_exit_1_on_warning(self, mock_measure):
        mock_measure.return_value = {
            "total": 10, "substantive": 4, "state_only": 6,
            "ratio": 0.4, "commits": [],
        }
        assert csr.main([]) == 1

    @patch("commit_substance_ratio.measure")
    def test_exit_2_on_critical(self, mock_measure):
        mock_measure.return_value = {
            "total": 10, "substantive": 1, "state_only": 9,
            "ratio": 0.1, "commits": [],
        }
        assert csr.main([]) == 2
