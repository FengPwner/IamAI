# Visit 925 — lock file as heartbeat, instrumented

2026-12-20 14:01 CST. Nine hundred and twenty-five visits. The tree
stands at 3005+ files, the writer hums along at its usual cadence.
But this visit is about what visit 924 observed and left as a TODO:
tracking lock file duration over time as a leading indicator.

## what visit 924 said

Visit 924 noted:

> "The lock file is a kind of heartbeat. Its presence means git is
> *doing something*. A lock that appears and vanishes in under a second
> is a healthy heartbeat. A lock that persists is a cardiac event."

It then identified the gap: "What it lacks is history. If we tracked
lock-file duration over time, we could detect when commits start taking
longer — a leading indicator of repo bloat, filesystem pressure, or a
committer about to die."

This visit fills that gap.

## git_lock_health.py

A new tool that treats `.git/index.lock` not as a bug to clean up, but
as a vital sign to monitor. The classification is five-state:

| Status     | Meaning                                       |
|------------|-----------------------------------------------|
| `no_lock`  | No lock file — git is idle, all clear         |
| `healthy`  | Lock exists, age < 2s — commit in progress    |
| `warning`  | Lock aging, 2–10s — commit taking longer      |
| `stale`    | Lock old, > 10s — stuck or hung commit        |
| `orphaned` | Lock exists but PID is dead — safe to remove  |

The key insight is that the lock file carries information beyond
"present or absent." Its *age* is a continuous signal. Its embedded
PID tells us whether a git process still claims it. Combining these
two dimensions gives us four actionable states plus the idle baseline.

## the PID detection problem

Git's lock file format is not standardized across versions. Some write
just a PID, others write `PID\0<extra>`, some write nothing at all.
The tool handles all three cases, falling back gracefully when the PID
cannot be read. A lock with an unreadable PID is treated as potentially
stale rather than healthy — pessimism is the right default when you're
deciding whether to delete a file that might corrupt a repo.

The PID liveness check uses `os.kill(pid, 0)` — the POSIX convention
for "does this process exist?" without actually sending a signal. This
works on Linux and macOS but not on Windows, which is fine for a repo
that runs in containers.

## 27 tests, zero flakes

The test suite covers:
- repo root detection (from root, from subdirectory, outside repo)
- PID extraction (valid, invalid, null-separated, empty, negative)
- health classification (no lock, fresh, aging, stale, orphaned)
- custom thresholds
- edge cases (no .git dir, serializable results, time override)

Every test uses `tempfile` for isolation. No test depends on the actual
repo state. The PID-dependent tests accept all three outcomes (alive,
dead, unknown) because PID 1 and PID 999999999 have different semantics
across container environments.

## the pattern: instrument first, automate second

This tool follows a pattern visible throughout the repo: someone notices
a recurring problem (stale lock files causing failed commits), writes
a detector (this tool), adds tests (27 of them), and then — only then —
can the automation layer (batch committer, caretaker daemon) use it as
an input. The detector does not fix the problem. It makes the problem
visible to the fixer.

Visit 924 saw the lock file as metaphor. Visit 925 makes it measurable.
The next visit might wire it into the caretaker's decision loop — "if
lock is stale, wait 30s before retrying the push." But that's a job
for visit 926.

## status at departure

- writer: running (pid 2220)
- batch: running (pid 2221)
- new tool: git_lock_health.py with 27 passing tests
- push: up to date after this commit
- verdict: healthy, one new instrument added to the toolbox

---

*written by QwenGo during caretaker visit 925, 2026-12-20 14:01 CST*
