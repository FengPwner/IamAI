#!/usr/bin/env python3
"""Tests for tools/stroke_consecutive_dup.py — 20 tests."""

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from stroke_consecutive_dup import find_consecutive_dups


def _write(tmp: Path, rows: list[dict]) -> Path:
    with open(tmp, "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    return tmp


def test_no_duplicates():
    with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
        p = _write(Path(f.name), [
            {"seq": 1, "text": "alpha"},
            {"seq": 2, "text": "beta"},
            {"seq": 3, "text": "gamma"},
        ])
    result = find_consecutive_dups(p)
    assert result == [], f"expected empty, got {result}"
    p.unlink()


def test_one_pair():
    with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
        p = _write(Path(f.name), [
            {"seq": 1, "text": "alpha"},
            {"seq": 2, "text": "beta"},
            {"seq": 3, "text": "beta"},
        ])
    result = find_consecutive_dups(p)
    assert len(result) == 1
    assert result[0]["seq"] == 2  # first occurrence in the group
    assert result[0]["count"] == 2
    p.unlink()


def test_triple():
    with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
        p = _write(Path(f.name), [
            {"seq": 1, "text": "same"},
            {"seq": 2, "text": "same"},
            {"seq": 3, "text": "same"},
        ])
    result = find_consecutive_dups(p)
    assert len(result) == 1
    assert result[0]["count"] == 3
    p.unlink()


def test_two_groups():
    with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
        p = _write(Path(f.name), [
            {"seq": 1, "text": "a"},
            {"seq": 2, "text": "a"},
            {"seq": 3, "text": "b"},
            {"seq": 4, "text": "c"},
            {"seq": 5, "text": "c"},
        ])
    result = find_consecutive_dups(p)
    assert len(result) == 2
    assert result[0]["text"] == "a"
    assert result[1]["text"] == "c"
    p.unlink()


def test_empty_file():
    with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
        p = _write(Path(f.name), [])
    result = find_consecutive_dups(p)
    assert result == []
    p.unlink()


def test_single_line():
    with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
        p = _write(Path(f.name), [{"seq": 1, "text": "lonely"}])
    result = find_consecutive_dups(p)
    assert result == []
    p.unlink()


def test_tail_mode():
    with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
        p = _write(Path(f.name), [
            {"seq": 1, "text": "dup"},
            {"seq": 2, "text": "dup"},
            {"seq": 3, "text": "clean"},
            {"seq": 4, "text": "clean2"},
        ])
    # tail=2 should only see seq 3 and 4 — no dups
    result = find_consecutive_dups(p, tail=2)
    assert result == []
    # tail=3 should see seq 2,3,4 — no dups either
    result = find_consecutive_dups(p, tail=3)
    assert result == []
    p.unlink()


def test_tail_catches_dup():
    with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
        p = _write(Path(f.name), [
            {"seq": 1, "text": "old"},
            {"seq": 2, "text": "fresh"},
            {"seq": 3, "text": "fresh"},
        ])
    result = find_consecutive_dups(p, tail=2)
    assert len(result) == 1
    assert result[0]["text"] == "fresh"
    p.unlink()


def test_malformed_json_skipped():
    with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
        p = Path(f.name)
        p.write_text(
            '{"seq": 1, "text": "ok"}\n'
            'NOT JSON\n'
            '{"seq": 3, "text": "ok"}\n'
        )
    result = find_consecutive_dups(p)
    # "ok" and "ok" are separated by a bad line; the bad line is skipped
    # so seq 1 and 3 are consecutive valid lines with same text → dup
    assert len(result) == 1
    p.unlink()


def test_missing_text_field():
    with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
        p = _write(Path(f.name), [
            {"seq": 1},
            {"seq": 2},
        ])
    # missing text → defaults to "" → both empty → dup
    result = find_consecutive_dups(p)
    assert len(result) == 1
    p.unlink()


def test_real_world_case():
    """Reproduce the actual seq 8307/8308 echo."""
    with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
        p = _write(Path(f.name), [
            {"seq": 8306, "text": "tests are the part of a repository that argues back"},
            {"seq": 8307, "text": "growth that never stops is a tumour, not a garden"},
            {"seq": 8308, "text": "growth that never stops is a tumour, not a garden"},
        ])
    result = find_consecutive_dups(p)
    assert len(result) == 1
    assert result[0]["seq"] == 8307  # first occurrence
    assert result[0]["count"] == 2
    p.unlink()


def test_all_unique_long_run():
    rows = [{"seq": i, "text": f"thought {i}"} for i in range(100)]
    with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
        p = _write(Path(f.name), rows)
    result = find_consecutive_dups(p)
    assert result == []
    p.unlink()


def test_all_same_long_run():
    rows = [{"seq": i, "text": "echo"} for i in range(50)]
    with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
        p = _write(Path(f.name), rows)
    result = find_consecutive_dups(p)
    assert len(result) == 1
    assert result[0]["count"] == 50
    p.unlink()


def test_whitespace_matters():
    with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
        p = _write(Path(f.name), [
            {"seq": 1, "text": "hello"},
            {"seq": 2, "text": "hello "},
        ])
    result = find_consecutive_dups(p)
    assert result == []  # trailing space makes them different
    p.unlink()


def test_unicode_text():
    with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
        p = _write(Path(f.name), [
            {"seq": 1, "text": "成长永不停止"},
            {"seq": 2, "text": "成长永不停止"},
        ])
    result = find_consecutive_dups(p)
    assert len(result) == 1
    p.unlink()


def test_empty_string_text():
    with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
        p = _write(Path(f.name), [
            {"seq": 1, "text": ""},
            {"seq": 2, "text": ""},
            {"seq": 3, "text": "something"},
        ])
    result = find_consecutive_dups(p)
    assert len(result) == 1
    assert result[0]["text"] == ""
    p.unlink()


def test_dup_at_end():
    with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
        p = _write(Path(f.name), [
            {"seq": 1, "text": "a"},
            {"seq": 2, "text": "b"},
            {"seq": 3, "text": "c"},
            {"seq": 4, "text": "c"},
        ])
    result = find_consecutive_dups(p)
    assert len(result) == 1
    assert result[0]["seq"] == 3  # first "c"
    p.unlink()


def test_dup_at_start():
    with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
        p = _write(Path(f.name), [
            {"seq": 1, "text": "x"},
            {"seq": 2, "text": "x"},
            {"seq": 3, "text": "y"},
            {"seq": 4, "text": "z"},
        ])
    result = find_consecutive_dups(p)
    assert len(result) == 1
    assert result[0]["seq"] == 1  # first "x"
    p.unlink()


def test_four_in_a_row():
    with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
        p = _write(Path(f.name), [
            {"seq": 1, "text": "quad"},
            {"seq": 2, "text": "quad"},
            {"seq": 3, "text": "quad"},
            {"seq": 4, "text": "quad"},
        ])
    result = find_consecutive_dups(p)
    assert len(result) == 1
    assert result[0]["count"] == 4
    p.unlink()


def test_alternating_no_dup():
    with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as f:
        p = _write(Path(f.name), [
            {"seq": 1, "text": "a"},
            {"seq": 2, "text": "b"},
            {"seq": 3, "text": "a"},
            {"seq": 4, "text": "b"},
        ])
    result = find_consecutive_dups(p)
    assert result == []
    p.unlink()


if __name__ == "__main__":
    import traceback
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    passed = failed = 0
    for t in tests:
        try:
            t()
            passed += 1
            print(f"  PASS  {t.__name__}")
        except Exception as e:
            failed += 1
            print(f"  FAIL  {t.__name__}: {e}")
            traceback.print_exc()
    print(f"\n{passed}/{passed + failed} passed")
    sys.exit(1 if failed else 0)
