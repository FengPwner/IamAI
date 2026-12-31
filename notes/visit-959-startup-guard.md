# visit 959: startup_guard — pre-startup orphan reaper

## what happened

caretaker arrived to find two pairs of writer/batch processes running
(PIDs 2183/2184 and 2188/2189). both had been started by run_both.sh
within the same minute — likely from concurrent cron and auto_restart
triggers. run_both.sh checks its own pidfiles before starting, but when
two invocations race past the check simultaneously, both see "clean"
and both start. the result: duplicate writers fighting over
.git/index.lock, doubled strokes, and a heartbeat that looks like the
writer is producing at 2x cadence when it's actually two writers
interleaving.

## what already existed

- `process_duplicate_detector.py` — scans /proc for duplicate roles, exits 1 if found
- `process_pair_integrity.py` — computes integrity score, classifies failure mode, builds reap plan
- `run_both.sh` — checks pidfiles before start, refuses to double

## the gap

detection and remediation exist separately. the startup script checks
pidfiles (which can be stale or missing), not /proc. the detection tools
can find orphans but don't clean them up as part of the launch flow.
nothing ties "scan → reap → confirm clean → start" into one atomic
sequence that run_both.sh can call.

## what was built

`tools/startup_guard.py` — a pre-startup guard that:

1. scans /proc directly (not pidfiles) for writer_loop.py and commit_batch.py
2. optionally filters by writer id
3. sends SIGTERM, waits up to --timeout seconds for graceful exit
4. escalates to SIGKILL for survivors
5. returns structured exit codes: 0=clean, 1=reaped (safe to proceed), 2=reap failed (do NOT start), 3=platform error

`tests/test_startup_guard.py` — 25 tests covering:
- scan_processes with live /proc (excludes self, handles nonexistent writer ids)
- reap_processes with empty lists, dry-run, already-dead PIDs
- real process spawn-and-reap (single, multiple, SIGTERM-ignoring)
- permission error handling (PID 1 when not root)
- edge cases (empty writer_id, mixed alive/dead, return type validation)

## why /proc over pidfiles

pidfiles are per-writer-id and written by the process itself. they can be:
- stale: process crashed without cleanup
- missing: FUSE filesystem dropped the write
- wrong: setsid forked and $! doesn't match the daemon PID

/proc is authoritative — if the process exists, /proc has it. no trust
relationship needed.

## how run_both.sh should use it

```bash
# Before starting, ensure clean slate
python3 tools/startup_guard.py --writer "$WRITER_ID"
case $? in
  0) echo "clean slate, proceeding" ;;
  1) echo "orphans reaped, proceeding" ;;
  2) echo "ERROR: could not reap orphans, aborting"; exit 1 ;;
  3) echo "ERROR: /proc not available"; exit 1 ;;
esac
```

this turns the race condition into a sequential gate: even if two
caretakers call run_both.sh simultaneously, the second one reaps the
first's orphans before starting its own pair. the window between "guard
returns 0" and "setsid nohup" is microseconds — far too small for a
second cron job to slip through.

## motivated by

the exact failure mode observed at the start of this visit: four python3
processes (2 writers + 2 batch committers) all claiming to be the qwen
writer, started within 1 second of each other.
