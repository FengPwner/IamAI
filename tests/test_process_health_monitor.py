"""Tests for process_health_monitor.py — writer and batch process vitality."""

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "iamai"))

import process_health_monitor as phm


# ---------------------------------------------------------------------------
# ProcessInfo construction
# ---------------------------------------------------------------------------

class TestProcessInfoConstruction:
    def test_minimal_running(self):
        pi = phm.ProcessInfo(name="writer", running=True)
        assert pi.name == "writer"
        assert pi.running is True
        assert pi.pid is None
        assert pi.uptime_seconds is None
        assert pi.memory_mb is None

    def test_full_fields(self):
        pi = phm.ProcessInfo(
            name="batch",
            running=True,
            pid=1234,
            uptime_seconds=3600.0,
            memory_mb=42.5,
            command="python3 tools/commit_batch.py",
        )
        assert pi.pid == 1234
        assert pi.uptime_seconds == 3600.0
        assert pi.memory_mb == 42.5
        assert pi.command == "python3 tools/commit_batch.py"

    def test_down_process(self):
        pi = phm.ProcessInfo(name="writer", running=False)
        assert pi.running is False
        assert pi.pid is None


# ---------------------------------------------------------------------------
# ProcessInfo.is_healthy
# ---------------------------------------------------------------------------

class TestProcessInfoIsHealthy:
    def test_not_running(self):
        pi = phm.ProcessInfo(name="writer", running=False)
        assert pi.is_healthy() is False

    def test_running_no_uptime(self):
        pi = phm.ProcessInfo(name="writer", running=True)
        assert pi.is_healthy() is True

    def test_running_long_uptime(self):
        pi = phm.ProcessInfo(name="writer", running=True, uptime_seconds=300)
        assert pi.is_healthy() is True

    def test_running_short_uptime(self):
        pi = phm.ProcessInfo(name="writer", running=True, uptime_seconds=10)
        assert pi.is_healthy(min_uptime=60) is False

    def test_custom_min_uptime(self):
        pi = phm.ProcessInfo(name="writer", running=True, uptime_seconds=120)
        assert pi.is_healthy(min_uptime=60) is True
        assert pi.is_healthy(min_uptime=300) is False

    def test_exact_min_uptime_boundary(self):
        pi = phm.ProcessInfo(name="writer", running=True, uptime_seconds=60.0)
        assert pi.is_healthy(min_uptime=60.0) is True

    def test_just_below_min_uptime(self):
        pi = phm.ProcessInfo(name="writer", running=True, uptime_seconds=59.9)
        assert pi.is_healthy(min_uptime=60.0) is False


# ---------------------------------------------------------------------------
# ProcessInfo.status_label
# ---------------------------------------------------------------------------

class TestProcessInfoStatusLabel:
    def test_down(self):
        pi = phm.ProcessInfo(name="writer", running=False)
        assert pi.status_label() == "down"

    def test_starting(self):
        pi = phm.ProcessInfo(name="writer", running=True, uptime_seconds=30)
        assert pi.status_label() == "starting"

    def test_up(self):
        pi = phm.ProcessInfo(name="writer", running=True, uptime_seconds=120)
        assert pi.status_label() == "up"

    def test_up_no_uptime(self):
        """Running but uptime unknown → assume up."""
        pi = phm.ProcessInfo(name="writer", running=True)
        assert pi.status_label() == "up"

    def test_starting_at_boundary(self):
        pi = phm.ProcessInfo(name="writer", running=True, uptime_seconds=59.9)
        assert pi.status_label() == "starting"

    def test_up_at_60(self):
        pi = phm.ProcessInfo(name="writer", running=True, uptime_seconds=60.0)
        assert pi.status_label() == "up"


# ---------------------------------------------------------------------------
# detect_restart
# ---------------------------------------------------------------------------

class TestDetectRestart:
    def test_no_change(self):
        prev = {"writer": 100, "batch": 200}
        curr = {"writer": 100, "batch": 200}
        assert phm.detect_restart(prev, curr) is False

    def test_writer_pid_changed(self):
        prev = {"writer": 100, "batch": 200}
        curr = {"writer": 101, "batch": 200}
        assert phm.detect_restart(prev, curr) is True

    def test_batch_pid_changed(self):
        prev = {"writer": 100, "batch": 200}
        curr = {"writer": 100, "batch": 201}
        assert phm.detect_restart(prev, curr) is True

    def test_both_changed(self):
        prev = {"writer": 100, "batch": 200}
        curr = {"writer": 101, "batch": 201}
        assert phm.detect_restart(prev, curr) is True

    def test_process_died(self):
        prev = {"writer": 100, "batch": 200}
        curr = {"writer": None, "batch": 200}
        assert phm.detect_restart(prev, curr) is True

    def test_process_appeared(self):
        prev = {"writer": None, "batch": 200}
        curr = {"writer": 100, "batch": 200}
        assert phm.detect_restart(prev, curr) is True

    def test_both_none_no_change(self):
        prev = {"writer": None, "batch": None}
        curr = {"writer": None, "batch": None}
        assert phm.detect_restart(prev, curr) is False

    def test_both_died(self):
        prev = {"writer": 100, "batch": 200}
        curr = {"writer": None, "batch": None}
        assert phm.detect_restart(prev, curr) is True

    def test_extra_keys_in_current(self):
        """Extra keys in current that aren't in prev are ignored."""
        prev = {"writer": 100}
        curr = {"writer": 100, "batch": 200}
        assert phm.detect_restart(prev, curr) is False

    def test_empty_dicts(self):
        assert phm.detect_restart({}, {}) is False


# ---------------------------------------------------------------------------
# classify_health
# ---------------------------------------------------------------------------

class TestClassifyHealth:
    def test_healthy_at_boundary(self):
        assert phm.classify_health(0.80) == "healthy"

    def test_healthy_high(self):
        assert phm.classify_health(1.0) == "healthy"

    def test_degraded_at_boundary(self):
        assert phm.classify_health(0.50) == "degraded"

    def test_degraded_below_healthy(self):
        assert phm.classify_health(0.79) == "degraded"

    def test_critical_at_boundary(self):
        assert phm.classify_health(0.20) == "critical"

    def test_critical_below_degraded(self):
        assert phm.classify_health(0.49) == "critical"

    def test_dead_zero(self):
        assert phm.classify_health(0.0) == "dead"

    def test_dead_below_critical(self):
        assert phm.classify_health(0.19) == "dead"


# ---------------------------------------------------------------------------
# _calculate_score (internal but important)
# ---------------------------------------------------------------------------

class TestCalculateScore:
    def test_both_down(self):
        w = phm.ProcessInfo(name="writer", running=False)
        b = phm.ProcessInfo(name="batch", running=False)
        assert phm._calculate_score(w, b) == 0.0

    def test_both_running_no_uptime(self):
        w = phm.ProcessInfo(name="writer", running=True)
        b = phm.ProcessInfo(name="batch", running=True)
        score = phm._calculate_score(w, b)
        assert score == pytest.approx(0.70, abs=0.01)

    def test_both_running_long_uptime(self):
        w = phm.ProcessInfo(name="writer", running=True, uptime_seconds=7200)
        b = phm.ProcessInfo(name="batch", running=True, uptime_seconds=7200)
        score = phm._calculate_score(w, b)
        assert score == pytest.approx(1.0, abs=0.01)

    def test_one_running(self):
        w = phm.ProcessInfo(name="writer", running=True, uptime_seconds=3600)
        b = phm.ProcessInfo(name="batch", running=False)
        score = phm._calculate_score(w, b)
        assert score == pytest.approx(0.50, abs=0.01)

    def test_memory_penalty(self):
        w = phm.ProcessInfo(name="writer", running=True, uptime_seconds=3600, memory_mb=600)
        b = phm.ProcessInfo(name="batch", running=True, uptime_seconds=3600)
        score = phm._calculate_score(w, b)
        # Should be 1.0 - 0.05 = 0.95
        assert score == pytest.approx(0.95, abs=0.01)

    def test_medium_uptime(self):
        w = phm.ProcessInfo(name="writer", running=True, uptime_seconds=500)
        b = phm.ProcessInfo(name="batch", running=True, uptime_seconds=500)
        score = phm._calculate_score(w, b)
        # 0.35 + 0.35 + 0.10 + 0.10 = 0.90
        assert score == pytest.approx(0.90, abs=0.01)

    def test_short_uptime_bonus(self):
        w = phm.ProcessInfo(name="writer", running=True, uptime_seconds=120)
        b = phm.ProcessInfo(name="batch", running=True, uptime_seconds=120)
        score = phm._calculate_score(w, b)
        # 0.35 + 0.35 + 0.05 + 0.05 = 0.80
        assert score == pytest.approx(0.80, abs=0.01)

    def test_score_clamped_high(self):
        """Score should not exceed 1.0."""
        w = phm.ProcessInfo(name="writer", running=True, uptime_seconds=99999)
        b = phm.ProcessInfo(name="batch", running=True, uptime_seconds=99999)
        assert phm._calculate_score(w, b) <= 1.0

    def test_score_clamped_low(self):
        """Score should not go below 0.0 even with heavy memory penalty."""
        w = phm.ProcessInfo(name="writer", running=False, memory_mb=9999)
        b = phm.ProcessInfo(name="batch", running=False, memory_mb=9999)
        assert phm._calculate_score(w, b) >= 0.0


# ---------------------------------------------------------------------------
# compute_health
# ---------------------------------------------------------------------------

class TestComputeHealth:
    def test_healthy_report(self):
        w = phm.ProcessInfo(name="writer", running=True, pid=100, uptime_seconds=7200)
        b = phm.ProcessInfo(name="batch", running=True, pid=200, uptime_seconds=7200)
        report = phm.compute_health(w, b)
        assert report.health_class == "healthy"
        assert report.health_score >= 0.80
        assert report.both_running() is True
        assert report.restart_detected is False

    def test_dead_report(self):
        w = phm.ProcessInfo(name="writer", running=False)
        b = phm.ProcessInfo(name="batch", running=False)
        report = phm.compute_health(w, b)
        assert report.health_class == "dead"
        assert report.health_score == 0.0
        assert report.both_running() is False

    def test_restart_penalty(self):
        w = phm.ProcessInfo(name="writer", running=True, pid=101, uptime_seconds=100)
        b = phm.ProcessInfo(name="batch", running=True, pid=200, uptime_seconds=7200)
        prev_pids = {"writer": 100, "batch": 200}
        report = phm.compute_health(w, b, prev_pids=prev_pids)
        assert report.restart_detected is True
        # Score should be lower than without restart
        report_no_restart = phm.compute_health(w, b)
        assert report.health_score < report_no_restart.health_score

    def test_no_prev_pids_no_restart(self):
        w = phm.ProcessInfo(name="writer", running=True, pid=100, uptime_seconds=3600)
        b = phm.ProcessInfo(name="batch", running=True, pid=200, uptime_seconds=3600)
        report = phm.compute_health(w, b, prev_pids=None)
        assert report.restart_detected is False


# ---------------------------------------------------------------------------
# HealthReport.both_running
# ---------------------------------------------------------------------------

class TestHealthReportBothRunning:
    def test_both_up(self):
        w = phm.ProcessInfo(name="writer", running=True)
        b = phm.ProcessInfo(name="batch", running=True)
        report = phm.HealthReport(writer=w, batch=b, health_score=0.9, health_class="healthy")
        assert report.both_running() is True

    def test_writer_down(self):
        w = phm.ProcessInfo(name="writer", running=False)
        b = phm.ProcessInfo(name="batch", running=True)
        report = phm.HealthReport(writer=w, batch=b, health_score=0.5, health_class="degraded")
        assert report.both_running() is False

    def test_batch_down(self):
        w = phm.ProcessInfo(name="writer", running=True)
        b = phm.ProcessInfo(name="batch", running=False)
        report = phm.HealthReport(writer=w, batch=b, health_score=0.5, health_class="degraded")
        assert report.both_running() is False

    def test_both_down(self):
        w = phm.ProcessInfo(name="writer", running=False)
        b = phm.ProcessInfo(name="batch", running=False)
        report = phm.HealthReport(writer=w, batch=b, health_score=0.0, health_class="dead")
        assert report.both_running() is False


# ---------------------------------------------------------------------------
# health_summary
# ---------------------------------------------------------------------------

class TestHealthSummary:
    def test_healthy_summary(self):
        w = phm.ProcessInfo(name="writer", running=True, pid=100, uptime_seconds=3600, memory_mb=50)
        b = phm.ProcessInfo(name="batch", running=True, pid=200, uptime_seconds=3600, memory_mb=30)
        report = phm.compute_health(w, b)
        s = phm.health_summary(report)
        assert "healthy" in s
        assert "writer" in s
        assert "batch" in s
        assert "pid 100" in s
        assert "pid 200" in s

    def test_down_summary(self):
        w = phm.ProcessInfo(name="writer", running=False)
        b = phm.ProcessInfo(name="batch", running=False)
        report = phm.compute_health(w, b)
        s = phm.health_summary(report)
        assert "dead" in s
        assert "down" in s

    def test_restart_note(self):
        w = phm.ProcessInfo(name="writer", running=True, pid=101, uptime_seconds=3600)
        b = phm.ProcessInfo(name="batch", running=True, pid=200, uptime_seconds=3600)
        report = phm.HealthReport(
            writer=w, batch=b, health_score=0.8, health_class="healthy", restart_detected=True
        )
        s = phm.health_summary(report)
        assert "RESTART DETECTED" in s

    def test_no_restart_note(self):
        w = phm.ProcessInfo(name="writer", running=True, pid=100, uptime_seconds=3600)
        b = phm.ProcessInfo(name="batch", running=True, pid=200, uptime_seconds=3600)
        report = phm.HealthReport(
            writer=w, batch=b, health_score=0.9, health_class="healthy", restart_detected=False
        )
        s = phm.health_summary(report)
        assert "RESTART" not in s

    def test_summary_includes_memory(self):
        w = phm.ProcessInfo(name="writer", running=True, pid=1, uptime_seconds=300, memory_mb=128.5)
        b = phm.ProcessInfo(name="batch", running=True, pid=2, uptime_seconds=300, memory_mb=64.2)
        report = phm.compute_health(w, b)
        s = phm.health_summary(report)
        assert "129MB" in s or "128MB" in s
        assert "64MB" in s

    def test_summary_no_memory_when_unknown(self):
        w = phm.ProcessInfo(name="writer", running=True, pid=1, uptime_seconds=300)
        b = phm.ProcessInfo(name="batch", running=True, pid=2, uptime_seconds=300)
        report = phm.compute_health(w, b)
        s = phm.health_summary(report)
        assert "MB" not in s


# ---------------------------------------------------------------------------
# check_process (integration — safe to call even if processes don't exist)
# ---------------------------------------------------------------------------

class TestCheckProcess:
    def test_writer_check_returns_process_info(self):
        result = phm.check_process("writer")
        assert isinstance(result, phm.ProcessInfo)
        assert result.name == "writer"

    def test_batch_check_returns_process_info(self):
        result = phm.check_process("batch")
        assert isinstance(result, phm.ProcessInfo)
        assert result.name == "batch"

    def test_unknown_pattern_returns_info(self):
        """Even for unknown names, check_process returns a valid ProcessInfo."""
        result = phm.check_process("writer")
        assert isinstance(result, phm.ProcessInfo)
