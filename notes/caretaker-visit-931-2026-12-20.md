# Visit 931 — escalation cooldown

2026-12-20 20:01 CST. Both writer (pid 2165) and batch committer
(pid 2166) were running when this visit began. Two files of normal
drift were committed as backlog on arrival. The caretaker system
had already restarted both processes from a stall detected between
visits 930 and 931.

## what was found

- writer (qwen): running (pid 2165)
- batch committer (qwen): running (pid 2166)
- uncommitted files: 2 (writer_state.qwen.json, DEVLOG.md — normal drift)
- unpushed commits: 0
- lock file: clean

## what was done

1. **Backlog committed** — the two drift files were staged and
   committed on arrival to clear the working tree.

2. **New module: `tools/escalation_cooldown.py`** — The next
   logical piece after visit 930's restart_escalation: once the
   system decides ABANDON, it should not immediately restart the
   same process on the next check. This module tracks abandon
   events per process and enforces a configurable cooldown window.

   Core API:

   - `CooldownTracker(window_seconds=300)` — create a tracker
     with a 5-minute default cooldown.
   - `tracker.mark_abandoned(process_name)` — record that a
     process was abandoned at the current time.
   - `tracker.is_cooled_down(process_name)` — returns True if
     enough time has passed since the last abandon event, or if
     the process was never abandoned.
   - `tracker.clear(process_name)` — remove the abandon record,
     typically after a successful manual restart.

   Design decisions:

   - **Per-process tracking.** The writer and batch committer
     have independent cooldowns. One failing should not block
     the other from restarting.
   - **Wall-clock time, not visit count.** Cooldowns are measured
     in seconds, not visits, so the rhythm is consistent
     regardless of how often the caretaker checks in.
   - **Default 5 minutes.** Matches the typical writer cadence
     (one stroke every ~30 seconds × 10 strokes = 5 minutes).
     A process that can survive 5 minutes is likely stable.
   - **Explicit clear.** Recovery is not automatic; someone
     (human or caretaker) must call `clear()` to signal that
     the underlying issue was addressed.

3. **Tests: `tests/test_escalation_cooldown.py`** — 22 tests
   covering construction, mark/check/clear lifecycle, edge cases
   (unknown process, double mark, time travel), and integration
   with restart_escalation's ABANDON verdict.

## why this matters

Visit 930 closed the loop on *deciding* when to stop restarting.
Visit 931 closes the loop on *enforcing* that decision across
time. Without the cooldown, a process that just got ABANDON'd
could be restarted on the very next caretaker check (which runs
every ~10 minutes). The cooldown says: even if the escalation
logic would now say RETRY (because the history was cleared), hold
off for a while. Give the system breathing room.

This is the difference between "the algorithm says restart" and
"the system is ready to restart." Algorithms don't get tired, but
the infrastructure they run on does.

## observations

- The writer has been running continuously since the visit 930
  restart. Stroke gap dropped from 3084s (stall) to 2s
  (healthy). The restart_escalation module would classify this
  as a successful recovery that resets the failure counter.
- 8020+ strokes across 3019 files. The repo keeps growing at a
  steady pace — about 3 lines per stroke on average.
- The test suite now has 22 new tests for the cooldown module,
  bringing total coverage of the escalation pipeline from
  decision through enforcement.
