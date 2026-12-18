#!/usr/bin/env python3
"""Tests for process_reclaim_risk.py — process reclamation risk assessment.

Covers:
    - Memory pressure calculation from /proc/meminfo
    - RSS fraction scoring
    - OOM score reading and normalization
    - Uptime instability computation
    - Restart frequency counting from log files
    - Composite score aggregation and level classification
    - Edge cases (missing process, unreadable /proc, empty log)
    - CLI argument parsing and exit codes
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from process_reclaim_risk import (
    SAFE,
    WATCHFUL,
    ELEVATED,
    CRITICAL,
    IMMINENT,
    W_MEMORY_PRESSURE,
    W_RSS_FRACTION,
    W_RESTART_FREQ,
    W_UPTIME_INSTABILITY,
    W_OOM_SCORE,
    EXPECTED_STABLE_UPTIME,
    MAX_RSS_FRACTION,
    read_total_memory_kb,
    read_available_memory_kb,
    memory_pressure,
    process_rss_kb,
    rss_fraction,
    read_oom_score,
    oom_risk,
    uptime_instability,
    count_recent_restarts,
    restart_risk,
    classify,
    assess,
    main,
)


# ---------------------------------------------------------------------------
# Memory pressure
# ---------------------------------------------------------------------------

class TestMemoryPressure:
    """Test system memory reading and pressure calculation."""

    def test_read_total_memory_normal(self, tmp_path):
        meminfo = tmp_path / "meminfo"
        meminfo.write_text(
            "MemTotal:       16384000 kB\n"
            "MemFree:         2048000 kB\n"
            "MemAvailable:    8192000 kB\n"
        )
        with patch("process_reclaim_risk.Path") as mock_path:
            mock_path.return_value.read_text.return_value = meminfo.read_text()
            result = read_total_memory_kb()
        assert result == 16384000

    def test_read_available_memory_normal(self, tmp_path):
        meminfo = tmp_path / "meminfo"
        meminfo.write_text(
            "MemTotal:       16384000 kB\n"
            "MemFree:         2048000 kB\n"
            "MemAvailable:    8192000 kB\n"
        )
        with patch("process_reclaim_risk.Path") as mock_path:
            mock_path.return_value.read_text.return_value = meminfo.read_text()
            result = read_available_memory_kb()
        assert result == 8192000

    def test_memory_pressure_half_used(self):
        with patch("process_reclaim_risk.read_total_memory_kb", return_value=16000000), \
             patch("process_reclaim_risk.read_available_memory_kb", return_value=8000000):
            p = memory_pressure()
            assert abs(p - 0.5) < 0.001

    def test_memory_pressure_all_free(self):
        with patch("process_reclaim_risk.read_total_memory_kb", return_value=16000000), \
             patch("process_reclaim_risk.read_available_memory_kb", return_value=16000000):
            p = memory_pressure()
            assert abs(p - 0.0) < 0.001

    def test_memory_pressure_all_used(self):
        with patch("process_reclaim_risk.read_total_memory_kb", return_value=16000000), \
             patch("process_reclaim_risk.read_available_memory_kb", return_value=0):
            p = memory_pressure()
            assert abs(p - 1.0) < 0.001

    def test_memory_pressure_zero_total(self):
        with patch("process_reclaim_risk.read_total_memory_kb", return_value=0):
            p = memory_pressure()
            assert p == 0.0


# ---------------------------------------------------------------------------
# RSS fraction
# ---------------------------------------------------------------------------

class TestRssFraction:
    """Test process RSS reading and fraction scoring."""

    def test_process_rss_kb_normal(self, tmp_path):
        status = tmp_path / "status"
        status.write_text(
            "Name:   python3\n"
            "VmPeak:    50000 kB\n"
            "VmRSS:     35000 kB\n"
            "VmSize:    48000 kB\n"
        )
        with patch("process_reclaim_risk.Path") as mock_path:
            mock_path.return_value.read_text.return_value = status.read_text()
            result = process_rss_kb(1234)
        assert result == 35000

    def test_process_rss_kb_missing_process(self):
        with patch("process_reclaim_risk.Path") as mock_path:
            mock_path.return_value.read_text.side_effect = OSError("no such pid")
            result = process_rss_kb(99999)
        assert result == 0

    def test_rss_fraction_at_max(self):
        """RSS equal to MAX_RSS_FRACTION * total → score 1.0."""
        total_kb = 16000000
        rss_kb = int(total_kb * MAX_RSS_FRACTION)
        with patch("process_reclaim_risk.read_total_memory_kb", return_value=total_kb), \
             patch("process_reclaim_risk.process_rss_kb", return_value=rss_kb):
            f = rss_fraction(1234)
            assert abs(f - 1.0) < 0.001

    def test_rss_fraction_half_max(self):
        total_kb = 16000000
        rss_kb = int(total_kb * MAX_RSS_FRACTION * 0.5)
        with patch("process_reclaim_risk.read_total_memory_kb", return_value=total_kb), \
             patch("process_reclaim_risk.process_rss_kb", return_value=rss_kb):
            f = rss_fraction(1234)
            assert abs(f - 0.5) < 0.01

    def test_rss_fraction_zero_total(self):
        with patch("process_reclaim_risk.read_total_memory_kb", return_value=0):
            f = rss_fraction(1234)
            assert f == 0.0

    def test_rss_fraction_above_max_clamped(self):
        """RSS exceeding MAX_RSS_FRACTION * total → clamped to 1.0."""
        total_kb = 16000000
        rss_kb = int(total_kb * MAX_RSS_FRACTION * 2)
        with patch("process_reclaim_risk.read_total_memory_kb", return_value=total_kb), \
             patch("process_reclaim_risk.process_rss_kb", return_value=rss_kb):
            f = rss_fraction(1234)
            assert f == 1.0


# ---------------------------------------------------------------------------
# OOM score
# ---------------------------------------------------------------------------

class TestOomScore:
    """Test OOM score reading and normalization."""

    def test_read_oom_score_normal(self, tmp_path):
        oom_file = tmp_path / "oom_score"
        oom_file.write_text("450\n")
        with patch("process_reclaim_risk.Path") as mock_path:
            mock_path.return_value.read_text.return_value = "450\n"
            result = read_oom_score(1234)
        assert result == 450

    def test_read_oom_score_missing(self):
        with patch("process_reclaim_risk.Path") as mock_path:
            mock_path.return_value.read_text.side_effect = OSError
            result = read_oom_score(99999)
        assert result == 0

    def test_oom_risk_zero(self):
        with patch("process_reclaim_risk.read_oom_score", return_value=0):
            assert oom_risk(1234) == 0.0

    def test_oom_risk_max(self):
        with patch("process_reclaim_risk.read_oom_score", return_value=1000):
            assert oom_risk(1234) == 1.0

    def test_oom_risk_mid(self):
        with patch("process_reclaim_risk.read_oom_score", return_value=500):
            r = oom_risk(1234)
            assert abs(r - 0.5) < 0.001


# ---------------------------------------------------------------------------
# Uptime instability
# ---------------------------------------------------------------------------

class TestUptimeInstability:
    """Test uptime-based instability scoring."""

    def test_freshly_started(self):
        """Uptime near 0 → instability near 1.0."""
        import time
        now = time.time()
        with patch("process_reclaim_risk.process_start_time", return_value=now - 10):
            score = uptime_instability(1234)
            assert score > 0.99

    def test_long_running(self):
        """Uptime exceeding EXPECTED_STABLE_UPTIME → instability 0.0."""
        import time
        now = time.time()
        with patch("process_reclaim_risk.process_start_time",
                    return_value=now - EXPECTED_STABLE_UPTIME * 2):
            score = uptime_instability(1234)
            assert score == 0.0

    def test_halfway(self):
        """Uptime at half of expected → instability ~0.5."""
        import time
        now = time.time()
        with patch("process_reclaim_risk.process_start_time",
                    return_value=now - EXPECTED_STABLE_UPTIME / 2):
            score = uptime_instability(1234)
            assert abs(score - 0.5) < 0.01

    def test_process_gone(self):
        """No process → maximum instability."""
        with patch("process_reclaim_risk.process_start_time", return_value=None):
            score = uptime_instability(1234)
            assert score == 1.0


# ---------------------------------------------------------------------------
# Restart frequency
# ---------------------------------------------------------------------------

class TestRestartFrequency:
    """Test restart counting from log files."""

    def test_count_zero_restarts(self, tmp_path):
        log = tmp_path / "iamai.log"
        log.write_text("some random log line\nanother line\n")
        count = count_recent_restarts("qwen", log_path=str(log))
        assert count == 0

    def test_count_one_restart(self, tmp_path):
        log = tmp_path / "iamai.log"
        log.write_text("writer pid 100: up\nbatch  pid 101: up\n")
        count = count_recent_restarts("qwen", log_path=str(log))
        assert count == 1

    def test_count_multiple_restarts(self, tmp_path):
        log = tmp_path / "iamai.log"
        lines = []
        for i in range(5):
            lines.append(f"writer pid {100 + i * 2}: up")
            lines.append(f"batch  pid {101 + i * 2}: up")
        log.write_text("\n".join(lines) + "\n")
        count = count_recent_restarts("qwen", log_path=str(log))
        assert count == 5

    def test_count_missing_log(self):
        count = count_recent_restarts("qwen", log_path="/nonexistent/path.log")
        assert count == 0

    def test_restart_risk_zero(self, tmp_path):
        log = tmp_path / "iamai.log"
        log.write_text("no restarts here\n")
        with patch("process_reclaim_risk.count_recent_restarts", return_value=0):
            r = restart_risk("qwen")
            assert r == 0.0

    def test_restart_risk_five(self):
        with patch("process_reclaim_risk.count_recent_restarts", return_value=5):
            r = restart_risk("qwen")
            assert r == 1.0

    def test_restart_risk_above_five_clamped(self):
        with patch("process_reclaim_risk.count_recent_restarts", return_value=10):
            r = restart_risk("qwen")
            assert r == 1.0


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

class TestClassify:
    """Test score-to-level mapping."""

    def test_safe(self):
        assert classify(0.0) == SAFE
        assert classify(0.19) == SAFE

    def test_watchful(self):
        assert classify(0.20) == WATCHFUL
        assert classify(0.39) == WATCHFUL

    def test_elevated(self):
        assert classify(0.40) == ELEVATED
        assert classify(0.59) == ELEVATED

    def test_critical(self):
        assert classify(0.60) == CRITICAL
        assert classify(0.79) == CRITICAL

    def test_imminent(self):
        assert classify(0.80) == IMMINENT
        assert classify(1.0) == IMMINENT

    def test_boundary_values(self):
        """Exact threshold boundaries."""
        assert classify(0.20) == WATCHFUL
        assert classify(0.40) == ELEVATED
        assert classify(0.60) == CRITICAL
        assert classify(0.80) == IMMINENT


# ---------------------------------------------------------------------------
# Composite assessment
# ---------------------------------------------------------------------------

class TestAssess:
    """Test the full assess() pipeline."""

    def test_assess_safe_scenario(self):
        """All signals low → safe."""
        with patch("process_reclaim_risk.memory_pressure", return_value=0.1), \
             patch("process_reclaim_risk.rss_fraction", return_value=0.05), \
             patch("process_reclaim_risk.restart_risk", return_value=0.0), \
             patch("process_reclaim_risk.uptime_instability", return_value=0.1), \
             patch("process_reclaim_risk.oom_risk", return_value=0.05):
            result = assess(1234, "qwen")

        assert result["level"] == SAFE
        assert result["pid"] == 1234
        assert result["writer"] == "qwen"
        assert result["score"] < 0.20
        assert "signals" in result
        assert "assessed_at" in result

    def test_assess_critical_scenario(self):
        """All signals high → critical or imminent."""
        with patch("process_reclaim_risk.memory_pressure", return_value=0.9), \
             patch("process_reclaim_risk.rss_fraction", return_value=0.8), \
             patch("process_reclaim_risk.restart_risk", return_value=0.8), \
             patch("process_reclaim_risk.uptime_instability", return_value=0.9), \
             patch("process_reclaim_risk.oom_risk", return_value=0.7):
            result = assess(5678, "qwen")

        assert result["level"] in (CRITICAL, IMMINENT)
        assert result["score"] >= 0.60

    def test_assess_mixed_signals(self):
        """Mixed signals → watchful or elevated."""
        with patch("process_reclaim_risk.memory_pressure", return_value=0.3), \
             patch("process_reclaim_risk.rss_fraction", return_value=0.2), \
             patch("process_reclaim_risk.restart_risk", return_value=0.4), \
             patch("process_reclaim_risk.uptime_instability", return_value=0.3), \
             patch("process_reclaim_risk.oom_risk", return_value=0.1):
            result = assess(9999, "test")

        assert result["level"] in (WATCHFUL, ELEVATED)
        assert 0.20 <= result["score"] < 0.60

    def test_assess_weight_sum(self):
        """Verify all weights sum to 1.0."""
        total = (W_MEMORY_PRESSURE + W_RSS_FRACTION + W_RESTART_FREQ
                 + W_UPTIME_INSTABILITY + W_OOM_SCORE)
        assert abs(total - 1.0) < 0.001

    def test_assess_signals_present(self):
        """All five signal keys are in the result."""
        with patch("process_reclaim_risk.memory_pressure", return_value=0.5), \
             patch("process_reclaim_risk.rss_fraction", return_value=0.5), \
             patch("process_reclaim_risk.restart_risk", return_value=0.5), \
             patch("process_reclaim_risk.uptime_instability", return_value=0.5), \
             patch("process_reclaim_risk.oom_risk", return_value=0.5):
            result = assess(1, "qwen")

        expected_keys = {"memory_pressure", "rss_fraction", "restart_frequency",
                         "uptime_instability", "oom_score"}
        assert set(result["signals"].keys()) == expected_keys


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

class TestMain:
    """Test CLI entry point."""

    def test_no_pidfile_exits_2(self):
        with patch("process_reclaim_risk.Path") as mock_path:
            mock_path.return_value.exists.return_value = False
            code = main(["--writer", "test"])
        assert code == 2

    def test_with_pid_exits_0_safe(self):
        with patch("process_reclaim_risk.assess") as mock_assess:
            mock_assess.return_value = {
                "pid": 1234, "writer": "qwen",
                "score": 0.1, "level": SAFE,
                "signals": {},
                "assessed_at": "2026-12-18T20:00:00+0800",
            }
            code = main(["--pid", "1234", "--writer", "qwen"])
        assert code == 0

    def test_threshold_exceeded_exits_1(self):
        with patch("process_reclaim_risk.assess") as mock_assess:
            mock_assess.return_value = {
                "pid": 1234, "writer": "qwen",
                "score": 0.7, "level": CRITICAL,
                "signals": {},
                "assessed_at": "2026-12-18T20:00:00+0800",
            }
            code = main(["--pid", "1234", "--threshold", "0.6"])
        assert code == 1

    def test_threshold_not_exceeded_exits_0(self):
        with patch("process_reclaim_risk.assess") as mock_assess:
            mock_assess.return_value = {
                "pid": 1234, "writer": "qwen",
                "score": 0.3, "level": WATCHFUL,
                "signals": {},
                "assessed_at": "2026-12-18T20:00:00+0800",
            }
            code = main(["--pid", "1234", "--threshold", "0.6"])
        assert code == 0

    def test_json_output(self, capsys):
        with patch("process_reclaim_risk.assess") as mock_assess:
            mock_assess.return_value = {
                "pid": 1234, "writer": "qwen",
                "score": 0.25, "level": WATCHFUL,
                "signals": {"memory_pressure": 0.3},
                "assessed_at": "2026-12-18T20:00:00+0800",
            }
            main(["--pid", "1234", "--json"])
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert data["level"] == WATCHFUL
        assert data["score"] == 0.25

    def test_json_no_pidfile(self, capsys):
        with patch("process_reclaim_risk.Path") as mock_path:
            mock_path.return_value.exists.return_value = False
            code = main(["--writer", "test", "--json"])
        assert code == 2
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert "error" in data


# ---------------------------------------------------------------------------
# Integration: assess with mocked /proc
# ---------------------------------------------------------------------------

class TestIntegration:
    """End-to-end tests with mocked system state."""

    def test_healthy_system(self):
        """Simulate a healthy system with low pressure."""
        with patch("process_reclaim_risk.memory_pressure", return_value=0.3), \
             patch("process_reclaim_risk.rss_fraction", return_value=0.05), \
             patch("process_reclaim_risk.restart_risk", return_value=0.0), \
             patch("process_reclaim_risk.uptime_instability", return_value=0.1), \
             patch("process_reclaim_risk.oom_risk", return_value=0.02):
            result = assess(100, "qwen")

        assert result["level"] == SAFE
        assert result["score"] < 0.20

    def test_stressed_system(self):
        """Simulate high memory pressure + frequent restarts."""
        with patch("process_reclaim_risk.memory_pressure", return_value=0.85), \
             patch("process_reclaim_risk.rss_fraction", return_value=0.6), \
             patch("process_reclaim_risk.restart_risk", return_value=0.8), \
             patch("process_reclaim_risk.uptime_instability", return_value=0.95), \
             patch("process_reclaim_risk.oom_risk", return_value=0.5):
            result = assess(200, "qwen")

        assert result["level"] in (CRITICAL, IMMINENT)
        assert result["score"] >= 0.60

    def test_recovering_system(self):
        """Recently restarted but memory is fine → moderate risk."""
        with patch("process_reclaim_risk.memory_pressure", return_value=0.2), \
             patch("process_reclaim_risk.rss_fraction", return_value=0.1), \
             patch("process_reclaim_risk.restart_risk", return_value=0.2), \
             patch("process_reclaim_risk.uptime_instability", return_value=0.8), \
             patch("process_reclaim_risk.oom_risk", return_value=0.1):
            result = assess(300, "qwen")

        assert result["level"] in (WATCHFUL, ELEVATED)
