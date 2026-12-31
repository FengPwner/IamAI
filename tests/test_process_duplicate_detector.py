#!/usr/bin/env python3
"""Tests for tools/process_duplicate_detector.py — 20 tests."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from process_duplicate_detector import detect_duplicates


# --- detect_duplicates with synthetic input ---

def test_empty_list():
    assert detect_duplicates([]) == {}


def test_single_writer():
    procs = [{"pid": 100, "role": "writer", "cmdline": "python3 writer_loop.py"}]
    assert detect_duplicates(procs) == {}


def test_single_batch():
    procs = [{"pid": 200, "role": "batch", "cmdline": "python3 commit_batch.py"}]
    assert detect_duplicates(procs) == {}


def test_one_of_each():
    procs = [
        {"pid": 100, "role": "writer", "cmdline": "python3 writer_loop.py"},
        {"pid": 200, "role": "batch", "cmdline": "python3 commit_batch.py"},
    ]
    assert detect_duplicates(procs) == {}


def test_duplicate_writers():
    procs = [
        {"pid": 100, "role": "writer", "cmdline": "python3 writer_loop.py"},
        {"pid": 101, "role": "writer", "cmdline": "python3 writer_loop.py"},
    ]
    result = detect_duplicates(procs)
    assert "writer" in result
    assert result["writer"] == [100, 101]


def test_duplicate_batches():
    procs = [
        {"pid": 200, "role": "batch", "cmdline": "python3 commit_batch.py"},
        {"pid": 201, "role": "batch", "cmdline": "python3 commit_batch.py"},
    ]
    result = detect_duplicates(procs)
    assert "batch" in result
    assert result["batch"] == [200, 201]


def test_triple_writers():
    procs = [
        {"pid": 100, "role": "writer", "cmdline": "python3 writer_loop.py"},
        {"pid": 101, "role": "writer", "cmdline": "python3 writer_loop.py"},
        {"pid": 102, "role": "writer", "cmdline": "python3 writer_loop.py"},
    ]
    result = detect_duplicates(procs)
    assert result["writer"] == [100, 101, 102]


def test_both_duplicated():
    procs = [
        {"pid": 100, "role": "writer", "cmdline": "python3 writer_loop.py"},
        {"pid": 101, "role": "writer", "cmdline": "python3 writer_loop.py"},
        {"pid": 200, "role": "batch", "cmdline": "python3 commit_batch.py"},
        {"pid": 201, "role": "batch", "cmdline": "python3 commit_batch.py"},
    ]
    result = detect_duplicates(procs)
    assert "writer" in result and "batch" in result
    assert len(result["writer"]) == 2
    assert len(result["batch"]) == 2


def test_unknown_role_ignored():
    procs = [
        {"pid": 300, "role": "unknown", "cmdline": "python3 something.py"},
        {"pid": 301, "role": "unknown", "cmdline": "python3 something.py"},
    ]
    assert detect_duplicates(procs) == {}


def test_mixed_clean_and_dirty():
    procs = [
        {"pid": 100, "role": "writer", "cmdline": "python3 writer_loop.py"},
        {"pid": 200, "role": "batch", "cmdline": "python3 commit_batch.py"},
        {"pid": 201, "role": "batch", "cmdline": "python3 commit_batch.py"},
    ]
    result = detect_duplicates(procs)
    assert "writer" not in result
    assert "batch" in result
    assert result["batch"] == [200, 201]


def test_pids_sorted():
    procs = [
        {"pid": 999, "role": "writer", "cmdline": "x"},
        {"pid": 100, "role": "writer", "cmdline": "x"},
        {"pid": 500, "role": "writer", "cmdline": "x"},
    ]
    result = detect_duplicates(procs)
    assert result["writer"] == [100, 500, 999]


def test_none_input_scans_proc():
    """Passing None triggers live /proc scan — just verify it returns a dict."""
    result = detect_duplicates(None)
    assert isinstance(result, dict)


def test_empty_cmdline():
    procs = [
        {"pid": 1, "role": "writer", "cmdline": ""},
        {"pid": 2, "role": "writer", "cmdline": ""},
    ]
    result = detect_duplicates(procs)
    assert "writer" in result


def test_only_batch_no_writer():
    procs = [{"pid": 200, "role": "batch", "cmdline": "python3 commit_batch.py"}]
    assert detect_duplicates(procs) == {}


def test_large_pid_values():
    procs = [
        {"pid": 999999, "role": "writer", "cmdline": "x"},
        {"pid": 1000000, "role": "writer", "cmdline": "x"},
    ]
    result = detect_duplicates(procs)
    assert result["writer"] == [999999, 1000000]


def test_single_item_list():
    procs = [{"pid": 42, "role": "writer", "cmdline": "x"}]
    assert detect_duplicates(procs) == {}


def test_batch_not_flagged_when_single():
    procs = [
        {"pid": 100, "role": "writer", "cmdline": "x"},
        {"pid": 101, "role": "writer", "cmdline": "x"},
        {"pid": 200, "role": "batch", "cmdline": "y"},
    ]
    result = detect_duplicates(procs)
    assert "batch" not in result
    assert "writer" in result


def test_many_duplicates():
    procs = [{"pid": i, "role": "writer", "cmdline": "x"} for i in range(10)]
    result = detect_duplicates(procs)
    assert len(result["writer"]) == 10


def test_role_key_missing():
    procs = [{"pid": 1, "cmdline": "x"}, {"pid": 2, "cmdline": "x"}]
    assert detect_duplicates(procs) == {}


def test_result_only_contains_duplicated_roles():
    """Roles with exactly 1 process should not appear in output."""
    procs = [
        {"pid": 100, "role": "writer", "cmdline": "x"},
        {"pid": 200, "role": "batch", "cmdline": "y"},
    ]
    result = detect_duplicates(procs)
    assert result == {}
