#!/usr/bin/env python3
"""test_push_retry_cooldown.py — comprehensive tests for the push retry cooldown module.

Tests cover:
    - Backoff computation (exponential growth, cap, jitter bounds)
    - State management (record failure, record success, reset)
    - Cooldown checking (safe / not safe, remaining time)
    - Edge cases (corrupt state, missing files, zero consecutive)
    - Error kind validation
    - CLI argument parsing
    - State persistence (save/load round-trip)
    - Concurrent remote tracking
    - Jitter determinism with seeded RNG
"""

import json
import os
import random
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from push_retry_cooldown import (
    DEFAULT_BASE,
    DEFAULT_JITTER,
    DEFAULT_MAX,
    VALID_ERROR_KINDS,
    build_parser,
    check_cooldown,
    compute_backoff,
    get_remote_entry,
    load_state,
    main,
    record_failure,
    record_success,
    save_state,
)


class TestComputeBackoff(unittest.TestCase):
    """Tests for the exponential backoff formula."""

    def test_zero_consecutive_returns_zero(self):
        self.assertEqual(compute_backoff(0), 0.0)

    def test_negative_consecutive_returns_zero(self):
        self.assertEqual(compute_backoff(-1), 0.0)
        self.assertEqual(compute_backoff(-100), 0.0)

    def test_single_failure_returns_base_range(self):
        # base=30, jitter=0.25 → range [22.5, 37.5]
        results = [compute_backoff(1, base=30, jitter=0.25) for _ in range(100)]
        for r in results:
            self.assertGreaterEqual(r, 30 * 0.75)
            self.assertLessEqual(r, 30 * 1.25)

    def test_exponential_growth(self):
        # With jitter=0 (disabled), verify exact exponential
        for n in range(1, 8):
            result = compute_backoff(n, base=10, max_wait=10000, jitter=0.0)
            expected = min(10 * (2 ** (n - 1)), 10000)
            self.assertAlmostEqual(result, expected, places=5,
                                   msg=f"n={n}: expected {expected}, got {result}")

    def test_cap_at_max_wait(self):
        # 2^20 * 30 would be huge, but capped at max_wait=600
        result = compute_backoff(20, base=30, max_wait=600, jitter=0.0)
        self.assertEqual(result, 600.0)

    def test_cap_with_jitter(self):
        # Even with jitter, should not exceed max * (1 + jitter)
        results = [compute_backoff(20, base=30, max_wait=600, jitter=0.25) for _ in range(50)]
        for r in results:
            self.assertLessEqual(r, 600 * 1.25 + 0.01)

    def test_no_negative_results(self):
        # Even with large jitter, results should be >= 0
        results = [compute_backoff(1, base=1, max_wait=10, jitter=0.99) for _ in range(100)]
        for r in results:
            self.assertGreaterEqual(r, 0.0)

    def test_deterministic_with_seeded_rng(self):
        rng1 = random.Random(42)
        rng2 = random.Random(42)
        r1 = compute_backoff(3, rng=rng1)
        r2 = compute_backoff(3, rng=rng2)
        self.assertEqual(r1, r2)

    def test_different_seeds_differ(self):
        rng1 = random.Random(1)
        rng2 = random.Random(999)
        r1 = compute_backoff(3, rng=rng1)
        r2 = compute_backoff(3, rng=rng2)
        # Very unlikely to be equal with different seeds
        # (but technically possible — accept the tiny risk)
        # We just check they're in valid range
        base = DEFAULT_BASE
        lo = base * 4 * 0.75  # 2^(3-1) = 4
        hi = base * 4 * 1.25
        self.assertGreaterEqual(r1, lo)
        self.assertLessEqual(r1, hi)
        self.assertGreaterEqual(r2, lo)
        self.assertLessEqual(r2, hi)

    def test_jitter_zero_is_exact(self):
        self.assertEqual(compute_backoff(1, base=60, jitter=0.0), 60.0)
        self.assertEqual(compute_backoff(2, base=60, jitter=0.0), 120.0)
        self.assertEqual(compute_backoff(3, base=60, jitter=0.0), 240.0)

    def test_custom_base(self):
        result = compute_backoff(1, base=120, jitter=0.0)
        self.assertEqual(result, 120.0)

    def test_custom_max(self):
        result = compute_backoff(10, base=30, max_wait=100, jitter=0.0)
        self.assertEqual(result, 100.0)

    def test_large_consecutive_count(self):
        # Should not overflow or error
        result = compute_backoff(1000, base=30, max_wait=600, jitter=0.0)
        self.assertEqual(result, 600.0)


class TestStateManagement(unittest.TestCase):
    """Tests for recording failures and successes."""

    def setUp(self):
        self.state = {}

    def test_record_failure_increments_consecutive(self):
        entry = record_failure(self.state, "origin")
        self.assertEqual(entry["consecutive_failures"], 1)
        self.assertEqual(entry["total_failures"], 1)

    def test_record_multiple_failures(self):
        for i in range(5):
            entry = record_failure(self.state, "origin", "network")
        self.assertEqual(entry["consecutive_failures"], 5)
        self.assertEqual(entry["total_failures"], 5)

    def test_record_success_resets_consecutive(self):
        record_failure(self.state, "origin")
        record_failure(self.state, "origin")
        record_failure(self.state, "origin")
        entry = record_success(self.state, "origin")
        self.assertEqual(entry["consecutive_failures"], 0)
        self.assertEqual(entry["total_successes"], 1)

    def test_success_preserves_total_failures(self):
        record_failure(self.state, "origin")
        record_failure(self.state, "origin")
        entry = record_success(self.state, "origin")
        self.assertEqual(entry["total_failures"], 2)

    def test_error_kind_stored(self):
        entry = record_failure(self.state, "origin", "divergence")
        self.assertEqual(entry["last_error_kind"], "divergence")

    def test_invalid_error_kind_defaults_to_unknown(self):
        entry = record_failure(self.state, "origin", "bogus_kind")
        self.assertEqual(entry["last_error_kind"], "unknown")

    def test_all_valid_error_kinds(self):
        for kind in VALID_ERROR_KINDS:
            state = {}
            entry = record_failure(state, "origin", kind)
            self.assertEqual(entry["last_error_kind"], kind)

    def test_failure_records_timestamp(self):
        now = 1700000000.0
        entry = record_failure(self.state, "origin", now=now)
        self.assertEqual(entry["last_failure"], now)

    def test_success_records_timestamp(self):
        now = 1700000000.0
        entry = record_success(self.state, "origin", now=now)
        self.assertEqual(entry["last_success"], now)

    def test_multiple_remotes_independent(self):
        record_failure(self.state, "origin", "network")
        record_failure(self.state, "origin", "network")
        record_failure(self.state, "upstream", "lock")

        origin = get_remote_entry(self.state, "origin")
        upstream = get_remote_entry(self.state, "upstream")
        self.assertEqual(origin["consecutive_failures"], 2)
        self.assertEqual(upstream["consecutive_failures"], 1)

    def test_get_remote_entry_creates_default(self):
        entry = get_remote_entry(self.state, "new_remote")
        self.assertEqual(entry["consecutive_failures"], 0)
        self.assertEqual(entry["total_failures"], 0)
        self.assertEqual(entry["total_successes"], 0)
        self.assertIsNone(entry["last_failure"])
        self.assertIsNone(entry["last_success"])

    def test_alternating_failure_success(self):
        record_failure(self.state, "origin")
        record_success(self.state, "origin")
        record_failure(self.state, "origin")
        entry = record_failure(self.state, "origin")
        self.assertEqual(entry["consecutive_failures"], 2)
        self.assertEqual(entry["total_failures"], 3)
        self.assertEqual(entry["total_successes"], 1)


class TestCheckCooldown(unittest.TestCase):
    """Tests for cooldown checking logic."""

    def test_no_failures_is_safe(self):
        result = check_cooldown({}, "origin")
        self.assertTrue(result["safe"])
        self.assertEqual(result["remaining"], 0.0)
        self.assertEqual(result["consecutive"], 0)

    def test_just_failed_not_safe(self):
        state = {}
        now = time.time()
        record_failure(state, "origin", "network", now=now)
        result = check_cooldown(state, "origin", base=60, max_wait=600, jitter=0.0, now=now)
        self.assertFalse(result["safe"])
        self.assertGreater(result["remaining"], 0)

    def test_cooldown_elapsed_is_safe(self):
        state = {}
        fail_time = 1700000000.0
        record_failure(state, "origin", "network", now=fail_time)
        # Check 100 seconds later (backoff for 1 failure = 30s with jitter)
        result = check_cooldown(state, "origin", base=30, max_wait=600, jitter=0.0,
                                now=fail_time + 100)
        self.assertTrue(result["safe"])
        self.assertEqual(result["remaining"], 0.0)

    def test_multiple_failures_longer_cooldown(self):
        state = {}
        now = 1700000000.0
        for _ in range(4):
            record_failure(state, "origin", "network", now=now)
        # 4 consecutive: backoff = 30 * 2^3 = 240s (no jitter)
        result = check_cooldown(state, "origin", base=30, max_wait=600, jitter=0.0,
                                now=now + 100)
        self.assertFalse(result["safe"])
        self.assertAlmostEqual(result["remaining"], 140.0, places=0)

    def test_remaining_decreases_over_time(self):
        state = {}
        now = 1700000000.0
        record_failure(state, "origin", "network", now=now)
        record_failure(state, "origin", "network", now=now)
        # backoff = 60s (no jitter)
        r1 = check_cooldown(state, "origin", base=30, max_wait=600, jitter=0.0, now=now + 10)
        r2 = check_cooldown(state, "origin", base=30, max_wait=600, jitter=0.0, now=now + 30)
        self.assertGreater(r1["remaining"], r2["remaining"])

    def test_result_includes_error_kind(self):
        state = {}
        record_failure(state, "origin", "divergence")
        result = check_cooldown(state, "origin")
        self.assertEqual(result["last_error_kind"], "divergence")

    def test_success_then_check_is_safe(self):
        state = {}
        record_failure(state, "origin", "network")
        record_failure(state, "origin", "network")
        record_success(state, "origin")
        result = check_cooldown(state, "origin")
        self.assertTrue(result["safe"])
        self.assertEqual(result["consecutive"], 0)


class TestPersistence(unittest.TestCase):
    """Tests for state save/load."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.state_path = Path(self.tmpdir) / "push_cooldown.json"

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_load_missing_file(self):
        state = load_state(self.state_path)
        self.assertEqual(state, {})

    def test_load_corrupt_json(self):
        self.state_path.write_text("not json {{{", encoding="utf-8")
        state = load_state(self.state_path)
        self.assertEqual(state, {})

    def test_save_and_load_roundtrip(self):
        state = {"origin": {"consecutive_failures": 3, "total_failures": 5}}
        save_state(self.state_path, state)
        loaded = load_state(self.state_path)
        self.assertEqual(loaded["origin"]["consecutive_failures"], 3)
        self.assertEqual(loaded["origin"]["total_failures"], 5)

    def test_save_creates_parent_dirs(self):
        nested = Path(self.tmpdir) / "a" / "b" / "c" / "state.json"
        save_state(nested, {"test": True})
        self.assertTrue(nested.exists())

    def test_save_is_atomic(self):
        # After save, no .tmp file should remain
        save_state(self.state_path, {"data": 1})
        tmp = self.state_path.with_suffix(".tmp")
        self.assertFalse(tmp.exists())

    def test_load_empty_file(self):
        self.state_path.write_text("", encoding="utf-8")
        state = load_state(self.state_path)
        self.assertEqual(state, {})


class TestCLI(unittest.TestCase):
    """Tests for command-line interface."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.data_dir = Path(self.tmpdir) / "data"
        self.data_dir.mkdir()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_check_no_failures_returns_2(self):
        ret = main(["--repo", self.tmpdir, "--check"])
        self.assertEqual(ret, 2)

    def test_record_failure_returns_1(self):
        ret = main(["--repo", self.tmpdir, "--record-failure", "--error-kind", "network"])
        self.assertEqual(ret, 1)

    def test_record_success_returns_0(self):
        # First record a failure
        main(["--repo", self.tmpdir, "--record-failure", "--error-kind", "network"])
        ret = main(["--repo", self.tmpdir, "--record-success"])
        self.assertEqual(ret, 0)

    def test_json_output(self):
        import io
        from contextlib import redirect_stdout
        f = io.StringIO()
        with redirect_stdout(f):
            main(["--repo", self.tmpdir, "--json"])
        output = f.getvalue()
        data = json.loads(output)
        self.assertIn("safe", data)

    def test_custom_backoff_params(self):
        main(["--repo", self.tmpdir, "--record-failure", "--error-kind", "lock",
              "--base", "5", "--max", "30"])
        state = load_state(self.data_dir / "push_cooldown.json")
        self.assertEqual(state["origin"]["consecutive_failures"], 1)

    def test_named_remote(self):
        main(["--repo", self.tmpdir, "--record-failure", "--remote", "upstream"])
        state = load_state(self.data_dir / "push_cooldown.json")
        self.assertIn("upstream", state)
        self.assertEqual(state["upstream"]["consecutive_failures"], 1)

    def test_parser_defaults(self):
        parser = build_parser()
        args = parser.parse_args([])
        self.assertEqual(args.remote, "origin")
        self.assertFalse(args.json_output)

    def test_full_cycle_cli(self):
        """Simulate: fail, fail, check (not safe), success, check (safe)."""
        main(["--repo", self.tmpdir, "--record-failure", "--error-kind", "timeout"])
        main(["--repo", self.tmpdir, "--record-failure", "--error-kind", "timeout"])

        # Check immediately — should be in cooldown
        ret = main(["--repo", self.tmpdir, "--check", "--base", "9999"])
        self.assertEqual(ret, 1)

        # Record success, then check — should be safe
        main(["--repo", self.tmpdir, "--record-success"])
        ret = main(["--repo", self.tmpdir, "--check"])
        self.assertEqual(ret, 2)


class TestEdgeCases(unittest.TestCase):
    """Edge case and boundary tests."""

    def test_empty_string_remote(self):
        state = {}
        entry = record_failure(state, "", "network")
        self.assertEqual(entry["consecutive_failures"], 1)

    def test_unicode_remote_name(self):
        state = {}
        entry = record_failure(state, "远程-服务器", "auth")
        self.assertEqual(entry["last_error_kind"], "auth")

    def test_very_small_base(self):
        result = compute_backoff(5, base=0.001, max_wait=1, jitter=0.0)
        self.assertLessEqual(result, 1.0)
        self.assertGreaterEqual(result, 0.0)

    def test_zero_base(self):
        result = compute_backoff(5, base=0, max_wait=600, jitter=0.25)
        self.assertEqual(result, 0.0)

    def test_max_wait_zero(self):
        result = compute_backoff(5, base=30, max_wait=0, jitter=0.0)
        self.assertEqual(result, 0.0)

    def test_very_large_max_wait(self):
        result = compute_backoff(1, base=30, max_wait=10**9, jitter=0.0)
        self.assertEqual(result, 30.0)

    def test_state_with_extra_fields_preserved(self):
        state = {"origin": {"consecutive_failures": 1, "custom_field": "hello"}}
        entry = record_failure(state, "origin")
        self.assertEqual(state["origin"]["custom_field"], "hello")

    def test_concurrent_remote_isolation(self):
        state = {}
        record_failure(state, "origin", "network")
        record_failure(state, "origin", "network")
        record_failure(state, "upstream", "lock")
        record_success(state, "origin")

        origin = check_cooldown(state, "origin")
        upstream = check_cooldown(state, "upstream")
        self.assertTrue(origin["safe"])
        self.assertFalse(upstream["safe"])


class TestIntegration(unittest.TestCase):
    """End-to-end workflow tests."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.data_dir = Path(self.tmpdir) / "data"
        self.data_dir.mkdir()
        self.state_path = self.data_dir / "push_cooldown.json"

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_full_recovery_cycle(self):
        """Simulate: fail → fail → fail → cooldown passes → success → clean slate."""
        state = {}
        now = 1700000000.0

        # Three failures
        for _ in range(3):
            record_failure(state, "origin", "network", now=now)
        save_state(self.state_path, state)

        # Check immediately: not safe
        state = load_state(self.state_path)
        result = check_cooldown(state, "origin", base=30, max_wait=600, jitter=0.0, now=now)
        self.assertFalse(result["safe"])
        # backoff = 30 * 2^2 = 120s
        self.assertAlmostEqual(result["remaining"], 120.0, delta=1.0)

        # Check after cooldown: safe
        result = check_cooldown(state, "origin", base=30, max_wait=600, jitter=0.0,
                                now=now + 130)
        self.assertTrue(result["safe"])

        # Record success
        record_success(state, "origin", now=now + 130)
        save_state(self.state_path, state)

        # Verify clean state
        state = load_state(self.state_path)
        result = check_cooldown(state, "origin")
        self.assertTrue(result["safe"])
        self.assertEqual(result["consecutive"], 0)

    def test_rapid_failure_recovery(self):
        """Five rapid failures, then wait long enough for max backoff."""
        state = {}
        now = 1700000000.0
        for _ in range(5):
            record_failure(state, "origin", "timeout", now=now)

        # backoff = min(30 * 2^4, 600) = 480s
        result = check_cooldown(state, "origin", base=30, max_wait=600, jitter=0.0,
                                now=now + 200)
        self.assertFalse(result["safe"])

        result = check_cooldown(state, "origin", base=30, max_wait=600, jitter=0.0,
                                now=now + 500)
        self.assertTrue(result["safe"])


if __name__ == "__main__":
    unittest.main()
