# process_duplicate_detector

**visit 957 — 2026-12-31**

The simplest failure mode for an autonomous writer is not a crash but a
**doubling**: a caretaker restarts the pair without confirming the old
processes are dead, and now two writer_loops fight over strokes.jsonl
while two commit_batch.py instances fight over .git/index.lock.

This happened on visit 956 (three pairs of qwen processes running
simultaneously) and again during the caretaker restart that followed.

## What the tool does

Scans `/proc/*/cmdline` for every python3 process whose command line
contains `writer_loop.py` or `commit_batch.py`, groups them by role,
and flags any role with more than one PID.

Exit code 0 = clean (zero or one of each). Exit code 1 = duplicates
found, with role and PIDs printed.

## Why /proc instead of pidfiles

Pidfiles are the correct design — and run_both.sh already uses them.
But pidfiles can go stale when setsid forks, when the workspace FUSE
layer drops writes, or when a caretaker kills the process without
consuming the stop file. Scanning /proc is the fallback that does
not depend on any in-band signal.

## The deeper lesson

Restarting is not healing.  Every restart that does not first verify
absence is a gamble that the old process is already dead.  When the
gamble loses, the repo gets sicker — duplicate strokes, lock contention,
divergent push histories.  The detector makes the gamble visible.

## Tests

20 tests covering: empty input, single process, one of each role,
duplicate writers, duplicate batches, triples, both duplicated,
unknown roles ignored, mixed clean/dirty, sorted PIDs, None triggers
live scan, empty cmdline, large PIDs, missing role key, and the
invariant that clean roles never appear in output.
