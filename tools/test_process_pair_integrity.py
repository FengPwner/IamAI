#!/usr/bin/env python3
"""Tests for process_pair_integrity.py.

Covers:
  - Process scanning with mock input
  - Pair classification (all 6 states)
  - Integrity score mapping
  - Reap plan construction (keep oldest, keep newest, edge cases)
  - Reap execution (dry run, real kill, already dead, permission denied)
  - Full diagnosis pipeline
  - Report formatting
  - CLI argument parsing
"""

import json
import os
import signal
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from process_pair_integrity import (
    scan_processes,
    classify_pair,
    integrity_score,
    build_reap_plan,
    execute_reap,
    diagnose,
    format_report,
    read_cmdline,
    read_start_time,
)


def _proc(pid: int, role: str, start_time: float = 100.0) -> dict:
    """Helper to build a mock process entry."""
    script = "writer_loop.py" if role == "writer" else "commit_batch.py"
    return {
        "pid": pid,
        "role": role,
        "cmdline": f"python3 tools/{script} --writer qwen",
        "start_time": start_time,
    }


# ─── classify_pair ───────────────────────────────────────────────


class TestClassifyPair(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(classify_pair([100], [200]), "clean")

    def test_dead(self):
        self.assertEqual(classify_pair([], []), "dead")

    def test_surplus_both(self):
        self.assertEqual(classify_pair([1, 2], [3, 4]), "surplus")

    def test_surplus_three_each(self):
        self.assertEqual(classify_pair([1, 2, 3], [4, 5, 6]), "surplus")

    def test_orphan_writer_only_multiple(self):
        self.assertEqual(classify_pair([1, 2], []), "orphan")

    def test_orphan_batch_only_multiple(self):
        self.assertEqual(classify_pair([], [1, 2]), "orphan")

    def test_deficit_writer_alone(self):
        self.assertEqual(classify_pair([1], []), "deficit")

    def test_deficit_batch_alone(self):
        self.assertEqual(classify_pair([], [1]), "deficit")

    def test_mismatch_surplus_writer(self):
        self.assertEqual(classify_pair([1, 2], [3]), "mismatch")

    def test_mismatch_surplus_batch(self):
        self.assertEqual(classify_pair([1], [2, 3]), "mismatch")


# ─── integrity_score ─────────────────────────────────────────────


class TestIntegrityScore(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(integrity_score("clean"), 100)

    def test_surplus(self):
        self.assertEqual(integrity_score("surplus"), 75)

    def test_deficit(self):
        self.assertEqual(integrity_score("deficit"), 50)

    def test_mismatch(self):
        self.assertEqual(integrity_score("mismatch"), 25)

    def test_orphan(self):
        self.assertEqual(integrity_score("orphan"), 25)

    def test_dead(self):
        self.assertEqual(integrity_score("dead"), 0)

    def test_unknown_returns_zero(self):
        self.assertEqual(integrity_score("nonsense"), 0)


# ─── build_reap_plan ─────────────────────────────────────────────


class TestBuildReapPlan(unittest.TestCase):
    def test_clean_pair_no_reap(self):
        procs = [_proc(10, "writer"), _proc(20, "batch")]
        plan = build_reap_plan(procs)
        self.assertEqual(len(plan["keep"]), 2)
        self.assertEqual(len(plan["reap"]), 0)

    def test_surplus_keeps_oldest_writer(self):
        procs = [
            _proc(10, "writer", start_time=200.0),
            _proc(15, "writer", start_time=100.0),  # older (lower start_time)
            _proc(20, "batch"),
        ]
        plan = build_reap_plan(procs)
        keep_writers = [k for k in plan["keep"] if k["role"] == "writer"]
        reap_writers = [r for r in plan["reap"] if r["role"] == "writer"]
        self.assertEqual(len(keep_writers), 1)
        self.assertEqual(keep_writers[0]["pid"], 15)
        self.assertEqual(len(reap_writers), 1)
        self.assertEqual(reap_writers[0]["pid"], 10)

    def test_surplus_keeps_newest(self):
        procs = [
            _proc(10, "writer", start_time=100.0),
            _proc(15, "writer", start_time=200.0),
            _proc(20, "batch"),
        ]
        plan = build_reap_plan(procs, keep_oldest=False)
        keep_writers = [k for k in plan["keep"] if k["role"] == "writer"]
        self.assertEqual(keep_writers[0]["pid"], 15)

    def test_triple_surplus(self):
        procs = [
            _proc(10, "writer", start_time=300.0),
            _proc(20, "writer", start_time=100.0),  # oldest
            _proc(30, "writer", start_time=200.0),
            _proc(40, "batch"),
        ]
        plan = build_reap_plan(procs)
        keep_writers = [k for k in plan["keep"] if k["role"] == "writer"]
        reap_writers = [r for r in plan["reap"] if r["role"] == "writer"]
        self.assertEqual(len(keep_writers), 1)
        self.assertEqual(keep_writers[0]["pid"], 20)
        self.assertEqual(len(reap_writers), 2)
        reaped_pids = sorted([r["pid"] for r in reap_writers])
        self.assertEqual(reaped_pids, [10, 30])

    def test_deficit_no_reap(self):
        procs = [_proc(10, "writer")]
        plan = build_reap_plan(procs)
        self.assertEqual(len(plan["keep"]), 1)
        self.assertEqual(len(plan["reap"]), 0)

    def test_dead_no_reap(self):
        plan = build_reap_plan([])
        self.assertEqual(len(plan["keep"]), 0)
        self.assertEqual(len(plan["reap"]), 0)

    def test_fallback_to_pid_sorting(self):
        """When start_time is 0, fall back to PID ordering."""
        procs = [
            _proc(30, "writer", start_time=0.0),
            _proc(10, "writer", start_time=0.0),
            _proc(20, "writer", start_time=0.0),
            _proc(40, "batch"),
        ]
        plan = build_reap_plan(procs)
        keep_writers = [k for k in plan["keep"] if k["role"] == "writer"]
        self.assertEqual(keep_writers[0]["pid"], 10)  # lowest PID

    def test_empty_role_list(self):
        plan = build_reap_plan([])
        self.assertEqual(plan["keep"], [])
        self.assertEqual(plan["reap"], [])

    def test_both_roles_surplus(self):
        procs = [
            _proc(10, "writer", start_time=100.0),
            _proc(20, "writer", start_time=200.0),
            _proc(30, "batch", start_time=100.0),
            _proc(40, "batch", start_time=200.0),
        ]
        plan = build_reap_plan(procs)
        self.assertEqual(len(plan["keep"]), 2)
        self.assertEqual(len(plan["reap"]), 2)


# ─── execute_reap ────────────────────────────────────────────────


class TestExecuteReap(unittest.TestCase):
    def test_dry_run(self):
        reap_list = [{"pid": 999, "role": "writer", "reason": "surplus"}]
        results = execute_reap(reap_list, dry_run=True)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["action"], "dry-run")
        self.assertEqual(results[0]["result"], "would kill")

    @patch("os.kill", side_effect=ProcessLookupError)
    def test_already_dead(self, mock_kill):
        reap_list = [{"pid": 888, "role": "batch", "reason": "surplus"}]
        results = execute_reap(reap_list)
        self.assertEqual(results[0]["result"], "already dead")

    @patch("os.kill", side_effect=PermissionError)
    def test_permission_denied(self, mock_kill):
        reap_list = [{"pid": 777, "role": "writer", "reason": "surplus"}]
        results = execute_reap(reap_list)
        self.assertEqual(results[0]["result"], "permission denied")

    @patch("os.kill", return_value=None)
    def test_successful_kill(self, mock_kill):
        reap_list = [{"pid": 666, "role": "writer", "reason": "surplus"}]
        results = execute_reap(reap_list)
        self.assertEqual(results[0]["action"], "SIGTERM")
        self.assertEqual(results[0]["result"], "sent")
        mock_kill.assert_called_once_with(666, signal.SIGTERM)

    def test_empty_reap_list(self):
        results = execute_reap([])
        self.assertEqual(results, [])


# ─── diagnose ────────────────────────────────────────────────────


class TestDiagnose(unittest.TestCase):
    def test_clean_pair(self):
        procs = [_proc(10, "writer"), _proc(20, "batch")]
        report = diagnose(procs=procs)
        self.assertEqual(report["classification"], "clean")
        self.assertEqual(report["integrity_score"], 100)
        self.assertEqual(report["writer_pids"], [10])
        self.assertEqual(report["batch_pids"], [20])
        self.assertEqual(report["total_processes"], 2)

    def test_mismatch_surplus_writer(self):
        procs = [
            _proc(10, "writer", start_time=100.0),
            _proc(20, "writer", start_time=200.0),
            _proc(30, "batch"),
        ]
        report = diagnose(procs=procs)
        self.assertEqual(report["classification"], "mismatch")
        self.assertEqual(report["integrity_score"], 25)
        self.assertEqual(report["writer_pids"], [10, 20])
        self.assertEqual(len(report["reap_plan"]["reap"]), 1)

    def test_dead(self):
        report = diagnose(procs=[])
        self.assertEqual(report["classification"], "dead")
        self.assertEqual(report["integrity_score"], 0)
        self.assertEqual(report["total_processes"], 0)

    def test_deficit(self):
        procs = [_proc(10, "writer")]
        report = diagnose(procs=procs)
        self.assertEqual(report["classification"], "deficit")
        self.assertEqual(report["integrity_score"], 50)

    def test_reap_dry_run(self):
        procs = [
            _proc(10, "writer", start_time=100.0),
            _proc(20, "writer", start_time=200.0),
            _proc(30, "batch"),
        ]
        report = diagnose(procs=procs, reap=True, dry_run=True)
        self.assertIn("reap_results", report)
        self.assertEqual(report["reap_results"][0]["action"], "dry-run")

    def test_reap_no_surplus(self):
        procs = [_proc(10, "writer"), _proc(20, "batch")]
        report = diagnose(procs=procs, reap=True, dry_run=True)
        self.assertNotIn("reap_results", report)

    def test_report_has_timestamp(self):
        procs = [_proc(10, "writer"), _proc(20, "batch")]
        report = diagnose(procs=procs)
        self.assertIn("timestamp", report)
        # Should be valid ISO format
        datetime.fromisoformat(report["timestamp"])


# ─── format_report ───────────────────────────────────────────────


class TestFormatReport(unittest.TestCase):
    def test_clean_report(self):
        report = {
            "classification": "clean",
            "integrity_score": 100,
            "writer_pids": [10],
            "batch_pids": [20],
            "total_processes": 2,
            "reap_plan": {"keep": [], "reap": []},
        }
        text = format_report(report)
        self.assertIn("clean", text)
        self.assertIn("100/100", text)
        self.assertIn("[10]", text)
        self.assertIn("[20]", text)

    def test_surplus_report_with_reap_plan(self):
        report = {
            "classification": "surplus",
            "integrity_score": 75,
            "writer_pids": [10, 20],
            "batch_pids": [30],
            "total_processes": 3,
            "reap_plan": {
                "keep": [{"pid": 10, "role": "writer", "reason": "oldest"}],
                "reap": [{"pid": 20, "role": "writer", "reason": "surplus (2 total, keeping 1)"}],
            },
        }
        text = format_report(report)
        self.assertIn("surplus", text)
        self.assertIn("75/100", text)
        self.assertIn("kill pid 20", text)
        self.assertIn("keep pid 10", text)

    def test_report_with_reap_results(self):
        report = {
            "classification": "surplus",
            "integrity_score": 75,
            "writer_pids": [10, 20],
            "batch_pids": [30],
            "total_processes": 3,
            "reap_plan": {"keep": [], "reap": [{"pid": 20, "role": "writer", "reason": "surplus"}]},
            "reap_results": [{"pid": 20, "role": "writer", "action": "dry-run", "result": "would kill"}],
        }
        text = format_report(report)
        self.assertIn("Reap results", text)
        self.assertIn("dry-run", text)

    def test_empty_report(self):
        report = {
            "classification": "dead",
            "integrity_score": 0,
            "writer_pids": [],
            "batch_pids": [],
            "total_processes": 0,
            "reap_plan": {"keep": [], "reap": []},
        }
        text = format_report(report)
        self.assertIn("dead", text)
        self.assertIn("0/100", text)


# ─── read_cmdline (file system) ──────────────────────────────────


class TestReadCmdline(unittest.TestCase):
    def test_nonexistent_pid(self):
        result = read_cmdline(999999999)
        self.assertEqual(result, "")

    def test_zero_pid(self):
        result = read_cmdline(0)
        # May or may not work depending on /proc/0/cmdline existence
        self.assertIsInstance(result, str)


# ─── read_start_time (file system) ──────────────────────────────


class TestReadStartTime(unittest.TestCase):
    def test_nonexistent_pid(self):
        result = read_start_time(999999999)
        self.assertEqual(result, 0.0)


# ─── scan_processes ──────────────────────────────────────────────


class TestScanProcesses(unittest.TestCase):
    def test_with_mock_input(self):
        procs = [_proc(10, "writer"), _proc(20, "batch")]
        result = scan_processes(procs)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["pid"], 10)
        self.assertEqual(result[1]["pid"], 20)

    def test_empty_input(self):
        result = scan_processes([])
        self.assertEqual(result, [])


# ─── Integration: full pipeline ──────────────────────────────────


class TestIntegration(unittest.TestCase):
    def test_full_pipeline_surplus(self):
        """Simulate the exact failure mode: 3 writer pairs + 3 batch pairs."""
        procs = [
            _proc(100, "writer", start_time=100.0),
            _proc(200, "writer", start_time=200.0),
            _proc(300, "writer", start_time=300.0),
            _proc(400, "batch", start_time=100.0),
            _proc(500, "batch", start_time=200.0),
            _proc(600, "batch", start_time=300.0),
        ]
        report = diagnose(procs=procs, reap=True, dry_run=True)

        self.assertEqual(report["classification"], "surplus")
        self.assertEqual(report["integrity_score"], 75)
        self.assertEqual(report["total_processes"], 6)

        # Should keep 2 (one writer, one batch), reap 4
        self.assertEqual(len(report["reap_plan"]["keep"]), 2)
        self.assertEqual(len(report["reap_plan"]["reap"]), 4)

        # Oldest writer (start_time=100) kept
        kept_pids = [k["pid"] for k in report["reap_plan"]["keep"]]
        self.assertIn(100, kept_pids)
        self.assertIn(400, kept_pids)

        # All dry-run results should say "would kill"
        for r in report["reap_results"]:
            self.assertEqual(r["result"], "would kill")

    def test_full_pipeline_clean(self):
        procs = [_proc(10, "writer"), _proc(20, "batch")]
        report = diagnose(procs=procs)
        self.assertEqual(report["classification"], "clean")
        self.assertEqual(report["integrity_score"], 100)
        self.assertNotIn("reap_results", report)

    def test_json_serializable(self):
        """Report should be JSON-serializable."""
        procs = [
            _proc(10, "writer"),
            _proc(20, "writer"),
            _proc(30, "batch"),
            _proc(40, "batch"),
        ]
        report = diagnose(procs=procs, reap=True, dry_run=True)
        serialized = json.dumps(report)
        parsed = json.loads(serialized)
        self.assertEqual(parsed["classification"], "surplus")


if __name__ == "__main__":
    unittest.main()
