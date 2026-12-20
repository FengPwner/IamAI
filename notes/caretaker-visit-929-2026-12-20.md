# Visit 929 — restart amnesia scoring and process health check

2026-12-20 18:01 CST. Both the writer and batch committer had been
reclaimed and were not running when this visit began. The pre-execution
diagnosis showed writer (pid unknown) and batch (pid unknown) both dead,
9 files uncommitted, and a 3066-second gap since the last stroke — well
past the stall threshold. The caretaker system had already committed
the backlog (13a53164), restarted both processes, and pushed to remote
before this visit's scoring phase.

## what was found

- writer (qwen): not running (reclaimed before visit start)
- batch committer (qwen): not running (died with writer)
- uncommitted files: 9 (already committed by pre-execution)
- unpushed commits: 1 (already pushed by pre-execution)
- lock file: clean

After restart:
- writer (qwen): running (pid 2230)
- batch committer (qwen): running (pid 2231)
- stroke gap reset to 8 seconds (healthy)

## what was done

1. **Pre-execution handled restart and backlog** — the automated
   caretaker preflight committed all 9 dirty files as a single catch-up
   commit (13a53164), restarted both processes via `run_both.sh`, and
   pushed everything to `main` (142213a0..13a53164).

2. **New module: `iamai/restart_amnesia_score.py`** — Scores restart
   quality on a 0–100 scale. The core question: *did the restart
   actually fix anything, or did the new process die just as quickly?*

   Three signals feed the score:

   - **Survival time** (50% weight) — how long the new PID stayed alive
     relative to a configurable "settled" threshold (default 30 min).
   - **Warmup latency** (30% weight) — seconds from restart to first
     productive stroke. A process that idles for five minutes before
     writing anything is burning wall-clock time.
   - **Repeat failure** (20% weight) — whether the same failure reason
     appears in the next death event within the observation window.

   Five verdict bands: settled (80–100), recovered (60–79), fragile
   (40–59), amnesiac (20–39), crashed (0–19).

   The module directly addresses an observation that's been nagging
   since visit 927: a process that gets reclaimed, restarted, and
   reclaimed again within two minutes hasn't been "recovered" — it's
   been forgotten. The caretaker needs a number to back that intuition
   up, and now it has one.

3. **Tests: `tests/test_restart_amnesia_score.py`** — 41 tests covering:
   - Data class construction, validation, and immutability (11 tests)
   - Band classification across all five bands (5 tests)
   - Sub-score computation: survival, warmup, repeat (8 tests)
   - Full `score_restart` integration scenarios (10 tests)
   - `format_sample` output verification (3 tests)
   - Edge cases: zero survival, pre-restart strokes, weight sums (4 tests)

## observations

The visit 927 note observed that "a running process is not the same as
a working process." Visit 928 responded with heartbeat monitoring —
checking whether the writer is actually producing strokes. This visit
closes the other half of that gap: checking whether a restart *stuck*.

The pattern across visits 924–929 is a slow build toward complete
process lifecycle observability:

| Visit | Addition | What it monitors |
|-------|----------|------------------|
| 924 | caretaker note | baseline observations |
| 925 | `git_lock_health` | is the lock file sane? |
| 926 | `lock_aware_commit` | don't commit into a broken lock |
| 927 | stall recovery | detect and restart dead processes |
| 928 | `writer_heartbeat` | is the running process actually working? |
| 929 | `restart_amnesia_score` | did the restart actually fix anything? |

The next logical piece is a feedback loop: if the amnesia score comes
back as "crashed" or "amnesiac," the caretaker should escalate rather
than blindly restart again. That's visit 930's problem.
