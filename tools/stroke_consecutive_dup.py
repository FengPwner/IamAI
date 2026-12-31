#!/usr/bin/env python3
"""Detect consecutive duplicate strokes in data/strokes.jsonl.

Unlike stroke_echo_detector.py which works at the window/session level,
this tool catches the simplest form of repetition: two adjacent rows
with identical text. This usually means the writer emitted the same
thought twice in one scheduling cycle (e.g. strokes 8307/8308).

Exit codes:
  0  no consecutive duplicates found
  1  duplicates found (count printed to stdout)
  2  input error (missing file, bad JSON)
"""

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
STROKES = REPO / "data" / "strokes.jsonl"


def find_consecutive_dups(path: Path, tail: int = 0) -> list[dict]:
    """Return list of {seq, text, count} for consecutive duplicate groups.

    If tail > 0, only scan the last `tail` lines.
    """
    lines = path.read_text().splitlines()
    if tail > 0:
        lines = lines[-tail:]

    groups: list[dict] = []
    prev_text: str | None = None
    run_seq: int | None = None
    run = 0

    for line in lines:
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        text = obj.get("text", "")
        seq = obj.get("seq")
        if text == prev_text:
            run += 1
        else:
            if run > 1:
                groups.append({"seq": run_seq, "text": prev_text, "count": run})
            prev_text = text
            run_seq = seq
            run = 1

    if run > 1:
        groups.append({"seq": run_seq, "text": prev_text, "count": run})

    return groups


def main() -> int:
    if not STROKES.exists():
        print(f"error: {STROKES} not found", file=sys.stderr)
        return 2

    tail = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    dups = find_consecutive_dups(STROKES, tail=tail)

    if not dups:
        print("clean: no consecutive duplicate strokes")
        return 0

    total = sum(d["count"] - 1 for d in dups)
    print(f"found {len(dups)} group(s), {total} redundant stroke(s):")
    for d in dups:
        preview = d["text"][:80] + ("..." if len(d["text"]) > 80 else "")
        print(f"  seq {d['seq']}: x{d['count']}  {preview}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
