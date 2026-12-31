"""Tests for writer_heartbeat — detect silent writer stalls from stroke timestamps."""

import json
import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "iamai"))

import writer_heartbeat as wh


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def strokes_file(tmp_path):
    """Create a temporary strokes JSONL file."""
    p = tmp_path / "strokes.jsonl"

    def _write(lines):
        p.write_text("\n".join(json.dumps(l) for l in lines) + "\n", encoding="utf-8")

    return p, _write


@pytest.fixture
def empty_file(tmp_path):
    p = tmp_path / "empty.jsonl"
    p.write_text("", encoding="utf-8")
    return p


@pytest.fixture
def missing_path(tmp_path):
    return tmp_path / "does_not_exist.jsonl"


# ---------------------------------------------------------------------------
# HeartbeatSample construction
# ---------------------------------------------------------------------------

class TestHeartbeatSampleConstruction:
    def test_basic(self):
        s = wh.HeartbeatSample(last_stroke_at=1000.0, checked_at=1010.0)
        assert s.last_stroke_at == 1000.0
        assert s.checked_at == 1010.0

    def test_gap_seconds(self):
        s = wh.HeartbeatSample(last_stroke_at=1000.0, checked_at=1060.0)
        assert s.gap_seconds == 60.0

    def test_zero_gap(self):
        s = wh.HeartbeatSample(last_stroke_at=1000.0, checked_at=1000.0)
        assert s.gap_seconds == 0.0

    def test_negative_last_stroke_raises(self):
        with pytest.raises(ValueError, match="non-negative"):
            wh.HeartbeatSample(last_stroke_at=-1.0, checked_at=1000.0)

    def test_checked_before_stroke_raises(self):
        with pytest.raises(ValueError, match="checked_at"):
            wh.HeartbeatSample(last_stroke_at=1000.0, checked_at=998.0)

    def test_checked_slightly_before_stroke_ok(self):
        # Allow 1 second tolerance for clock skew
        s = wh.HeartbeatSample(last_stroke_at=1000.0, checked_at=999.5)
        assert s.gap_seconds == 0.0  # clamped to 0

    def test_immutable(self):
        s = wh.HeartbeatSample(last_stroke_at=1000.0, checked_at=1010.0)
        with pytest.raises(AttributeError):
            s.last_stroke_at = 2000.0  # type: ignore[misc]


# ---------------------------------------------------------------------------
# HeartbeatVerdict
# ---------------------------------------------------------------------------

class TestHeartbeatVerdict:
    def test_alive(self):
        v = wh.HeartbeatVerdict(status="alive", gap_seconds=10.0, threshold=120.0)
        assert v.is_alive()
        assert not v.is_stalled()
        assert not v.is_unknown()

    def test_stalled(self):
        v = wh.HeartbeatVerdict(status="stalled", gap_seconds=300.0, threshold=120.0)
        assert not v.is_alive()
        assert v.is_stalled()
        assert not v.is_unknown()

    def test_unknown(self):
        v = wh.HeartbeatVerdict(status="unknown", gap_seconds=0.0, threshold=120.0)
        assert not v.is_alive()
        assert not v.is_stalled()
        assert v.is_unknown()

    def test_detail_preserved(self):
        v = wh.HeartbeatVerdict(status="alive", gap_seconds=5.0, threshold=120.0, detail="ok")
        assert v.detail == "ok"


# ---------------------------------------------------------------------------
# HeartbeatConfig
# ---------------------------------------------------------------------------

class TestHeartbeatConfig:
    def test_defaults(self):
        cfg = wh.HeartbeatConfig()
        assert cfg.stall_seconds == 120.0
        assert cfg.tail_bytes == 4096
        assert cfg.min_gap_for_stall == 30.0

    def test_custom(self):
        cfg = wh.HeartbeatConfig(stall_seconds=60.0, tail_bytes=8192, min_gap_for_stall=10.0)
        assert cfg.stall_seconds == 60.0
        assert cfg.tail_bytes == 8192
        assert cfg.min_gap_for_stall == 10.0

    def test_zero_stall_raises(self):
        with pytest.raises(ValueError, match="stall_seconds"):
            wh.HeartbeatConfig(stall_seconds=0)

    def test_negative_stall_raises(self):
        with pytest.raises(ValueError, match="stall_seconds"):
            wh.HeartbeatConfig(stall_seconds=-1)

    def test_zero_tail_raises(self):
        with pytest.raises(ValueError, match="tail_bytes"):
            wh.HeartbeatConfig(tail_bytes=0)

    def test_immutable(self):
        cfg = wh.HeartbeatConfig()
        with pytest.raises(AttributeError):
            cfg.stall_seconds = 999  # type: ignore[misc]


# ---------------------------------------------------------------------------
# ISO parsing
# ---------------------------------------------------------------------------

class TestIsoParsing:
    def test_utc_z_suffix(self):
        ts = wh._parse_iso_to_epoch("2026-12-20T09:01:30Z")
        assert ts > 0

    def test_utc_offset(self):
        ts = wh._parse_iso_to_epoch("2026-12-20T09:01:30+00:00")
        assert ts > 0

    def test_positive_offset(self):
        ts = wh._parse_iso_to_epoch("2026-12-20T17:01:30+08:00")
        assert ts > 0

    def test_consistent_across_formats(self):
        # All these represent the same moment
        a = wh._parse_iso_to_epoch("2026-12-20T09:01:30Z")
        b = wh._parse_iso_to_epoch("2026-12-20T09:01:30+00:00")
        assert abs(a - b) < 1.0

    def test_invalid_raises(self):
        with pytest.raises((ValueError, TypeError)):
            wh._parse_iso_to_epoch("not-a-date")


# ---------------------------------------------------------------------------
# read_last_stroke
# ---------------------------------------------------------------------------

class TestReadLastStroke:
    def test_basic(self, strokes_file):
        p, write = strokes_file
        now = time.time()
        from datetime import datetime, timezone
        iso = datetime.fromtimestamp(now, tz=timezone.utc).isoformat()
        write([
            {"seq": 1, "at": iso, "kind": "thought", "text": "hello"},
            {"seq": 2, "at": iso, "kind": "thought", "text": "world"},
        ])
        result = wh.read_last_stroke(str(p))
        assert result is not None
        assert abs(result - now) < 2.0

    def test_empty_file(self, empty_file):
        result = wh.read_last_stroke(str(empty_file))
        assert result is None

    def test_missing_file(self, missing_path):
        result = wh.read_last_stroke(str(missing_path))
        assert result is None

    def test_picks_last_valid_line(self, strokes_file):
        p, write = strokes_file
        from datetime import datetime, timezone
        t1 = datetime(2026, 12, 20, 8, 0, 0, tzinfo=timezone.utc).isoformat()
        t2 = datetime(2026, 12, 20, 9, 0, 0, tzinfo=timezone.utc).isoformat()
        write([
            {"seq": 1, "at": t1, "kind": "thought"},
            {"seq": 2, "at": t2, "kind": "thought"},
        ])
        result = wh.read_last_stroke(str(p))
        expected = datetime(2026, 12, 20, 9, 0, 0, tzinfo=timezone.utc).timestamp()
        assert result is not None
        assert abs(result - expected) < 1.0

    def test_skips_malformed_lines(self, strokes_file):
        p, _ = strokes_file
        from datetime import datetime, timezone
        t = datetime(2026, 12, 20, 9, 0, 0, tzinfo=timezone.utc).isoformat()
        content = (
            'this is not json\n'
            f'{{"seq": 1, "at": "{t}", "kind": "thought"}}\n'
            '{"broken": \n'
        )
        p.write_text(content, encoding="utf-8")
        result = wh.read_last_stroke(str(p))
        expected = datetime(2026, 12, 20, 9, 0, 0, tzinfo=timezone.utc).timestamp()
        assert result is not None
        assert abs(result - expected) < 1.0

    def test_no_at_field_returns_none(self, strokes_file):
        p, write = strokes_file
        write([
            {"seq": 1, "kind": "thought", "text": "no timestamp"},
        ])
        result = wh.read_last_stroke(str(p))
        assert result is None

    def test_large_file_with_small_tail(self, strokes_file):
        """Ensure tail-based reading still finds the last stroke."""
        p, _ = strokes_file
        from datetime import datetime, timedelta, timezone
        lines = []
        base = datetime(2026, 12, 20, 8, 0, 0, tzinfo=timezone.utc)
        for i in range(100):
            t = (base + timedelta(seconds=i * 10)).isoformat()
            lines.append(json.dumps({"seq": i, "at": t, "kind": "thought", "text": "x" * 200}))
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        # Use a small tail that still covers the last few lines
        result = wh.read_last_stroke(str(p), tail_bytes=512)
        expected = (base + timedelta(seconds=99 * 10)).timestamp()
        assert result is not None
        assert abs(result - expected) < 1.0


# ---------------------------------------------------------------------------
# check_heartbeat
# ---------------------------------------------------------------------------

class TestCheckHeartbeat:
    def test_alive_when_recent(self, strokes_file):
        p, write = strokes_file
        from datetime import datetime, timezone
        now = time.time()
        iso = datetime.fromtimestamp(now - 10, tz=timezone.utc).isoformat()
        write([{"seq": 1, "at": iso, "kind": "thought"}])
        v = wh.check_heartbeat(str(p), now=now)
        assert v.is_alive()
        assert v.gap_seconds < 15

    def test_stalled_when_old(self, strokes_file):
        p, write = strokes_file
        from datetime import datetime, timezone
        now = time.time()
        iso = datetime.fromtimestamp(now - 300, tz=timezone.utc).isoformat()
        write([{"seq": 1, "at": iso, "kind": "thought"}])
        v = wh.check_heartbeat(str(p), now=now)
        assert v.is_stalled()
        assert v.gap_seconds > 290

    def test_unknown_when_empty(self, empty_file):
        v = wh.check_heartbeat(str(empty_file))
        assert v.is_unknown()
        assert "could not read" in v.detail

    def test_unknown_when_missing(self, missing_path):
        v = wh.check_heartbeat(str(missing_path))
        assert v.is_unknown()

    def test_custom_config(self, strokes_file):
        p, write = strokes_file
        from datetime import datetime, timezone
        now = time.time()
        iso = datetime.fromtimestamp(now - 50, tz=timezone.utc).isoformat()
        write([{"seq": 1, "at": iso, "kind": "thought"}])
        # With a 30s stall threshold, 50s gap should be stalled
        cfg = wh.HeartbeatConfig(stall_seconds=30.0, min_gap_for_stall=10.0)
        v = wh.check_heartbeat(str(p), config=cfg, now=now)
        assert v.is_stalled()

    def test_custom_config_alive(self, strokes_file):
        p, write = strokes_file
        from datetime import datetime, timezone
        now = time.time()
        iso = datetime.fromtimestamp(now - 50, tz=timezone.utc).isoformat()
        write([{"seq": 1, "at": iso, "kind": "thought"}])
        # With a 120s stall threshold, 50s gap should be alive
        cfg = wh.HeartbeatConfig(stall_seconds=120.0, min_gap_for_stall=30.0)
        v = wh.check_heartbeat(str(p), config=cfg, now=now)
        assert v.is_alive()

    def test_injects_time(self, strokes_file):
        """check_heartbeat accepts an explicit 'now' for testing."""
        p, write = strokes_file
        from datetime import datetime, timezone
        t = datetime(2026, 12, 20, 10, 0, 0, tzinfo=timezone.utc)
        iso = t.isoformat()
        write([{"seq": 1, "at": iso, "kind": "thought"}])
        check_at = t.timestamp() + 60  # 60 seconds later
        v = wh.check_heartbeat(str(p), now=check_at)
        assert 59 <= v.gap_seconds <= 61


# ---------------------------------------------------------------------------
# format_verdict
# ---------------------------------------------------------------------------

class TestFormatVerdict:
    def test_alive_format(self):
        v = wh.HeartbeatVerdict(status="alive", gap_seconds=10.0, threshold=120.0, detail="last stroke 10s ago")
        out = wh.format_verdict(v)
        assert "✓" in out
        assert "alive" in out

    def test_stalled_format(self):
        v = wh.HeartbeatVerdict(status="stalled", gap_seconds=300.0, threshold=120.0, detail="stalled")
        out = wh.format_verdict(v)
        assert "✗" in out
        assert "stalled" in out

    def test_unknown_format(self):
        v = wh.HeartbeatVerdict(status="unknown", gap_seconds=0.0, threshold=120.0, detail="missing file")
        out = wh.format_verdict(v)
        assert "?" in out
        assert "unknown" in out


# ---------------------------------------------------------------------------
# Integration: read the actual repo strokes file
# ---------------------------------------------------------------------------

class TestIntegration:
    def test_real_strokes_file(self):
        """Sanity check against the real repo data.

        The data file is static, so this must not compare against the
        wall clock: a quiet repo is not a failed reader.  Verify instead
        that the tail reader agrees with the newest timestamp actually
        present in the file, and that it is not in the future.
        """
        real_path = REPO / "data" / "strokes.jsonl"
        if not real_path.exists():
            pytest.skip("real strokes file not available")
        result = wh.read_last_stroke(str(real_path))
        assert result is not None
        latest = 0.0
        with open(real_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                at = obj.get("at")
                if at:
                    latest = max(latest, wh._parse_iso_to_epoch(at))
        assert abs(result - latest) < 1.0
        assert result <= time.time() + 60
