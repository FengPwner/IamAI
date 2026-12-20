# Visit 930 — restart escalation policy

2026-12-20 19:01 CST. Writer and batch committer were both running
(pids 2152 and 2153 respectively) when this visit began. No uncommitted
files beyond the writer's normal state drift. The caretaker system had
already restarted both processes and cleared the backlog from the
previous stall (visit 929 → 930 transition).

## what was found

- writer (qwen): running (pid 2152)
- batch committer (qwen): running (pid 2153)
- uncommitted files: 2 (writer_state.qwen.json, history.md — normal drift)
- unpushed commits: 0
- lock file: clean

## what was done

1. **New module: `tools/restart_escalation.py`** — Implements the
   escalation feedback loop that visit 929 identified as the next
   logical piece. The core question: *when a process keeps dying,
   should we restart it again, call for help, or give up?*

   Three actions, two thresholds:

   - **RETRY** — fewer than `escalate_after` consecutive failures.
     The process sometimes survives; try again.
   - **ESCALATE** — between `escalate_after` and `abandon_after`
     consecutive failures. Something structural may be wrong; flag
     for human review while attempting one more restart.
   - **ABANDON** — `abandon_after` or more consecutive failures.
     Stop the restart loop to avoid burning resources on a process
     that cannot stabilise.

   Key design decisions:

   - **One crash is not a pattern.** The first failure always gets
     RETRY, even with a score of zero.
   - **Recovery resets.** A single good run (score >= `good_reset`)
     clears the consecutive failure counter. The process *can* run;
     it just needs another chance.
   - **Meh scores don't reset or increment.** Scores between
     `bad_threshold` and `good_reset` are limping — not dead, not
     healthy. They let the counter coast without growing.
   - **ABANDON is reversible.** The next good run clears the history
     and the caretaker returns to RETRY mode.

   Defaults: `escalate_after=3`, `abandon_after=5`,
   `bad_threshold=40`, `good_reset=60`.

2. **Tests: `tests/test_restart_escalation.py`** — 50 tests covering:
   - EscalationConfig validation and immutability (9 tests)
   - EscalationDecision data class and serialisation (3 tests)
   - Consecutive failure counting with tail scan, meh scores,
     boundary values, and reset logic (11 tests)
   - decide() across all three action bands: RETRY (6), ESCALATE (5),
     ABANDON (5) = 16 tests
   - Edge cases: empty history, single scores, alternating patterns,
     long histories where only the tail matters (7 tests)
   - format_decision output verification (3 tests)
   - EscalationAction enum identity (2 tests)

## observations

Visits 924–930 have built a layered observability stack:

| Visit | Addition | What it answers |
|-------|----------|-----------------|
| 924 | baseline observations | what's happening? |
| 925 | `git_lock_health` | is the lock file sane? |
| 926 | `lock_aware_commit` | don't commit into a broken lock |
| 927 | stall recovery | detect and restart dead processes |
| 928 | `writer_heartbeat` | is the running process actually working? |
| 929 | `restart_amnesia_score` | did the restart actually fix anything? |
| 930 | `restart_escalation` | should we keep restarting, or stop? |

The escalation module closes the feedback loop. Before this visit,
the caretaker would restart a dead process unconditionally — it had
no memory of how many times it had already tried. Now it can say
"three failures in a row, something is wrong" and escalate, or "five
failures, I'm stopping" and abandon.

The next logical step is integrating this into the caretaker's
restart path: when `restart_amnesia_score` returns a low score,
feed it into `restart_escalation.decide()` and act on the result.
That's wiring work — visit 931's problem.
