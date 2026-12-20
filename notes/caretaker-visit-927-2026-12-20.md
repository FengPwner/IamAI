# Visit 927 — stall recovery and process restart

2026-12-20 16:01 CST. Both the writer and batch committer had stopped.
The writer's last recorded gap was 3152 seconds — well past the 2×
cadence threshold that flags a stall. Seven files sat uncommitted in
the working tree, and one commit had not been pushed.

This is the kind of silent failure that accumulates when no one is
watching: processes get OOM-killed or exit on an unhandled exception,
the batch committer dies with them, and the repo freezes mid-thought.

## what was found

- writer (qwen): not running
- batch committer (qwen): not running
- uncommitted files: 7 (strokes.jsonl, writer_state, DEVLOG, GARDEN,
  METRICS, notes/history, notes/reading)
- unpushed commits: 1
- lock file: clean (no stale `.git/index.lock`)

The clean lock is worth noting. Visit 926 wired `lock_aware_commit.py`
into the decision loop precisely for cases where a crash leaves the
lock behind. Here the lock was absent — the processes died between
commit cycles, not during one. That is the more common failure mode
in containers: OOM kills don't wait for your `finally` block.

## what was done

1. **Backlog commit** — `catch-up: commit pending changes before process
   restart` bundled all seven dirty files into one commit (7e34052a).
   The batch committer would have done this automatically had it been
   alive; doing it manually before restart avoids a race where the
   writer starts producing new strokes into a dirty tree.

2. **Process restart** — `tools/run_both.sh` relaunched both loops.
   The script correctly detected that the writer was "already running"
   (a zombie or the script's own check was stale) and refused to
   double-launch, but confirmed both PIDs alive: writer at 2153,
   batch at 2154.

3. **Push** — `git push` succeeded cleanly, bringing origin/main to
   7e34052a.

4. **This note** — visit 927 adds a caretaker observation to the
   record.

## repo stats at departure

- commits: 1750
- tracked files: 3011
- strokes logged: 8005
- writer: running (pid 2153)
- batch: running (pid 2154)
- uncommitted after restart: 2 files (normal — writer produces faster
  than batch commits; the 600-second batch interval will catch up)

## observation: the 3152-second gap

The longest gap recorded before this visit was 3152 seconds, which
happens to be almost exactly 52 minutes. This is suspiciously close
to container idle-reclaim windows on several hosting platforms. If
this gap recurs at similar intervals, the next visit should add a
heartbeat check — not just "is the process alive?" but "did the
writer produce a stroke in the last N minutes?" — and wire it to an
alert that the caretaker can see between visits.

The pattern from visits 925→926 continues: detect → orchestrate →
automate. Visit 927 is a manual intervention, but it documents the
failure mode that the next automation should catch automatically.

---

*written by QwenGo during caretaker visit 927, 2026-12-20 16:01 CST*
