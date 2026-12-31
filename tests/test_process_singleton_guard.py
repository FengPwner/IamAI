#!/usr/bin/env python3
"""Tests for iamai/process_singleton_guard.py — one-process-per-role enforcement.

Covers:
  - is_process_alive (live PIDs, dead PIDs, cmd pattern matching, edge cases)
  - find_processes_by_pattern (scanning /proc)
  - find_surplus_processes (keep oldest, keep specific, empty results)
  - reap_surplus (SIGTERM/SIGKILL, dry-run, already-dead processes)
  - ensure_singleton (full pipeline, clean result, surplus result)
  - GuardResult dataclass (clean property, field defaults)
  - CLI (argparse, exit codes, output format)

Run:  python3 -m pytest tests/test_process_singleton_guard.py -v
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from iamai.process_singleton_guard import (
    GuardResult,
    ProcessInfo,
    ensure_singleton,
    find_processes_by_pattern,
    find_surplus_processes,
    is_process_alive,
    reap_surplus,
    main as cli_main,
)


# ---------------------------------------------------------------------------
# is_process_alive
# ---------------------------------------------------------------------------

class TestIsProcessAlive:
    def test_own_pid_is_alive(self):
        """The current process should always be alive."""
        assert is_process_alive(os.getpid()) is True

    def test_pid_zero_is_dead(self):
        assert is_process_alive(0) is False

    def test_negative_pid_is_dead(self):
        assert is_process_alive(-1) is False

    def test_nonexistent_pid_is_dead(self):
        """A PID that certainly does not exist should return False."""
        # Use a very high PID that is unlikely to be in use.
        assert is_process_alive(9999999) is False

    def test_cmd_pattern_match(self):
        """Current process's cmdline should contain 'pytest'."""
        pid = os.getpid()
        # The test runner's cmdline contains 'pytest'
        assert is_process_alive(pid, "pytest") is True

    def test_cmd_pattern_no_match(self):
        """Current process's cmdline should NOT contain a random string."""
        pid = os.getpid()
        assert is_process_alive(pid, "zzz_nonexistent_command_zzz") is False

    def test_cmd_pattern_empty_matches_any_live(self):
        pid = os.getpid()
        assert is_process_alive(pid, "") is True

    def test_dead_pid_with_pattern(self):
        assert is_process_alive(9999999, "python3") is False


# ---------------------------------------------------------------------------
# ProcessInfo dataclass
# ---------------------------------------------------------------------------

class TestProcessInfo:
    def test_creation(self):
        info = ProcessInfo(pid=123, cmdline="python3 writer_loop.py", role="writer")
        assert info.pid == 123
        assert info.role == "writer"
        assert "writer_loop" in info.cmdline


# ---------------------------------------------------------------------------
# GuardResult dataclass
# ---------------------------------------------------------------------------

class TestGuardResult:
    def test_clean_when_no_surplus(self):
        r = GuardResult(role="writer", surplus_found=0)
        assert r.clean is True

    def test_not_clean_when_surplus_found(self):
        r = GuardResult(role="writer", surplus_found=2, surplus_reaped=2)
        assert r.clean is False

    def test_clean_when_dry_run(self):
        r = GuardResult(role="writer", surplus_found=3, dry_run=True)
        assert r.clean is True

    def test_default_fields(self):
        r = GuardResult(role="batch")
        assert r.surplus_found == 0
        assert r.surplus_reaped == 0
        assert r.surplus_pids == []
        assert r.kept_pid is None
        assert r.dry_run is False
        assert r.errors == []

    def test_surplus_pids_independent(self):
        """Each GuardResult gets its own list (no shared mutable default)."""
        r1 = GuardResult(role="writer")
        r2 = GuardResult(role="writer")
        r1.surplus_pids.append(42)
        assert r2.surplus_pids == []


# ---------------------------------------------------------------------------
# find_processes_by_pattern
# ---------------------------------------------------------------------------

class TestFindProcessesByPattern:
    def test_finds_current_python(self):
        """Should find at least this pytest process."""
        results = find_processes_by_pattern("pytest")
        pids = [p.pid for p in results]
        assert os.getpid() in pids

    def test_returns_sorted_by_pid(self):
        results = find_processes_by_pattern("python")
        if len(results) > 1:
            for i in range(len(results) - 1):
                assert results[i].pid <= results[i + 1].pid

    def test_nonexistent_pattern_returns_empty(self):
        results = find_processes_by_pattern("zzz_totally_nonexistent_zzz_42")
        assert results == []

    def test_role_classification(self):
        """Processes with 'writer_loop' in cmdline should be role='writer'."""
        # We can't guarantee a writer_loop is running during tests,
        # but we can check the classification logic via the pattern search.
        results = find_processes_by_pattern("python")
        for r in results:
            if "writer_loop" in r.cmdline:
                assert r.role == "writer"
            else:
                assert r.role == "batch"


# ---------------------------------------------------------------------------
# find_surplus_processes
# ---------------------------------------------------------------------------

class TestFindSurplusProcesses:
    def test_no_processes_no_surplus(self):
        surplus = find_surplus_processes(
            "writer", "zzz_totally_nonexistent_zzz_42"
        )
        assert surplus == []

    def test_keep_oldest_by_default(self):
        """With multiple matches, the lowest PID should be kept."""
        # Use 'python' as a pattern that likely matches multiple processes.
        procs = find_processes_by_pattern("python")
        if len(procs) >= 2:
            surplus = find_surplus_processes("test", "python")
            # The oldest (lowest PID) should NOT be in surplus
            assert procs[0].pid not in surplus
            assert len(surplus) == len(procs) - 1

    def test_keep_specific_pid(self):
        """When keep_pid is specified, that PID is excluded from surplus."""
        procs = find_processes_by_pattern("python")
        if len(procs) >= 2:
            keep = procs[-1].pid  # keep the newest
            surplus = find_surplus_processes("test", "python", keep_pid=keep)
            assert keep not in surplus
            # All others should be surplus
            for p in procs:
                if p.pid != keep:
                    assert p.pid in surplus

    def test_single_process_no_surplus(self):
        """If only one process matches, there is no surplus."""
        # Use a very specific pattern (our own PID as string).
        pid_str = str(os.getpid())
        # This is tricky — cmdline contains the PID but so might others.
        # Use a unique marker instead.
        surplus = find_surplus_processes(
            "test", f"test_process_singleton guard {pid_str}"
        )
        assert surplus == []


# ---------------------------------------------------------------------------
# reap_surplus
# ---------------------------------------------------------------------------

class TestReapSurplus:
    def test_dry_run_reports_without_killing(self):
        """Dry run should count PIDs as reaped without sending signals."""
        # Use our own PID — dry run must NOT kill us.
        reaped, errors = reap_surplus([os.getpid()], dry_run=True)
        assert reaped == 1
        assert errors == []
        # We should still be alive
        assert is_process_alive(os.getpid()) is True

    def test_empty_list(self):
        reaped, errors = reap_surplus([])
        assert reaped == 0
        assert errors == []

    def test_already_dead_process(self):
        """A PID that is already dead should count as reaped."""
        # Start and immediately kill a subprocess
        proc = subprocess.Popen(
            ["sleep", "60"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        proc.kill()
        proc.wait()

        reaped, errors = reap_surplus([proc.pid])
        assert reaped == 1
        assert errors == []

    def test_reap_live_process(self):
        """SIGTERM should terminate a sleep subprocess."""
        proc = subprocess.Popen(
            ["sleep", "60"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        pid = proc.pid

        reaped, errors = reap_surplus([pid], grace_seconds=2.0)
        proc.wait(timeout=5)
        assert reaped == 1
        assert errors == []
        assert not is_process_alive(pid)

    def test_reap_multiple_processes(self):
        """Should reap all given PIDs."""
        procs = [
            subprocess.Popen(
                ["sleep", "60"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            for _ in range(3)
        ]
        pids = [p.pid for p in procs]

        reaped, errors = reap_surplus(pids, grace_seconds=2.0)
        for p in procs:
            p.wait(timeout=5)

        assert reaped == 3
        assert errors == []
        for pid in pids:
            assert not is_process_alive(pid)


# ---------------------------------------------------------------------------
# ensure_singleton (integration)
# ---------------------------------------------------------------------------

class TestEnsureSingleton:
    def test_no_surplus_clean_result(self):
        """When no surplus exists, result should be clean."""
        result = ensure_singleton(
            role="writer",
            cmd_pattern="zzz_nonexistent_writer_zzz_42",
        )
        assert result.clean is True
        assert result.surplus_found == 0
        assert result.role == "writer"

    def test_surplus_detection_and_reap(self):
        """Start duplicate sleep processes and verify the guard reaps them."""
        # Start 3 "writer" processes with a unique marker in their cmdline
        marker = "iamai_test_singleton_guard_marker"
        procs = [
            subprocess.Popen(
                [sys.executable, "-c", f"import time; time.sleep(60)  # {marker}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            for _ in range(3)
        ]
        time.sleep(0.5)  # let them start

        try:
            result = ensure_singleton(
                role="writer",
                cmd_pattern=marker,
                grace_seconds=2.0,
            )
            assert result.surplus_found == 2  # keep 1, reap 2
            assert result.surplus_reaped == 2
            assert result.clean is False  # surplus was found
            assert result.kept_pid is not None

            # Verify the kept process is still alive
            assert is_process_alive(result.kept_pid, marker)

            # Verify surplus processes are dead
            for p in procs:
                if p.pid != result.kept_pid:
                    p.wait(timeout=5)
                    assert not is_process_alive(p.pid)
        finally:
            # Cleanup any survivors
            for p in procs:
                p.kill()
                try:
                    p.wait(timeout=2)
                except Exception:
                    pass

    def test_dry_run_does_not_reap(self):
        """Dry run should report surplus without killing."""
        marker = "iamai_test_dry_run_guard_marker"
        procs = [
            subprocess.Popen(
                [sys.executable, "-c", f"import time; time.sleep(60)  # {marker}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            for _ in range(3)
        ]
        time.sleep(0.5)

        try:
            result = ensure_singleton(
                role="batch",
                cmd_pattern=marker,
                dry_run=True,
            )
            assert result.dry_run is True
            assert result.clean is True  # dry_run always clean
            assert result.surplus_found == 2

            # All processes should still be alive
            for p in procs:
                assert is_process_alive(p.pid)
        finally:
            for p in procs:
                p.kill()
                try:
                    p.wait(timeout=2)
                except Exception:
                    pass

    def test_keep_specific_pid(self):
        """Should keep the specified PID and reap others."""
        marker = "iamai_test_keep_pid_guard_marker"
        procs = [
            subprocess.Popen(
                [sys.executable, "-c", f"import time; time.sleep(60)  # {marker}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            for _ in range(3)
        ]
        time.sleep(0.5)
        keep = procs[1].pid  # keep the middle one

        try:
            result = ensure_singleton(
                role="writer",
                cmd_pattern=marker,
                keep_pid=keep,
                grace_seconds=2.0,
            )
            assert result.surplus_found == 2
            assert keep not in result.surplus_pids
            assert is_process_alive(keep, marker)
        finally:
            for p in procs:
                p.kill()
                try:
                    p.wait(timeout=2)
                except Exception:
                    pass


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

class TestCLI:
    def test_dry_run_exits_zero(self):
        """Dry run with no surplus should exit 0."""
        rc = cli_main([
            "--role", "writer",
            "--cmd", "zzz_nonexistent_zzz_42",
            "--dry-run",
        ])
        assert rc == 0

    def test_missing_args_exits(self):
        with pytest.raises(SystemExit):
            cli_main([])

    def test_invalid_role_exits(self):
        with pytest.raises(SystemExit):
            cli_main(["--role", "invalid", "--cmd", "test"])

    def test_help_exits(self):
        with pytest.raises(SystemExit) as exc_info:
            cli_main(["--help"])
        assert exc_info.value.code == 0

    def test_grace_option(self):
        rc = cli_main([
            "--role", "batch",
            "--cmd", "zzz_nonexistent_zzz_42",
            "--grace", "1.0",
            "--dry-run",
        ])
        assert rc == 0

    def test_keep_pid_option(self):
        rc = cli_main([
            "--role", "writer",
            "--cmd", "zzz_nonexistent_zzz_42",
            "--keep-pid", "99999",
            "--dry-run",
        ])
        assert rc == 0
