# Visit 899 — Stale Branch Reaper

## stroke observation

A repo that runs on autopilot accumulates branches the way a garden
accumulates weeds. Each one was created with intent — "feature-x",
"hotfix-y", "experiment-z" — but most outlive their usefulness. They
sit in `refs/heads/` collecting dust, confusing new contributors and
slowing down `git branch` listings. This tool identifies and optionally
reaps them.

## design choices

1. **Four-tier severity over binary.** WARM/STALE/ANCIENT/FOSSIL gives
   operators a gradient to work with. You might auto-reap FOSSIL
   branches that are merged, flag ANCIENT for review, and leave WARM
   alone. A single "stale or not" boolean forces all-or-nothing decisions.

2. **Merged-only reaping by default.** Unmerged branches might contain
   work someone intended to finish. The reaper skips them with a note
   rather than risking data loss. Only merged branches — where all commits
   are already in main — get deleted.

3. **Protected branch set.** main, master, develop, and release are
   never reaped regardless of age. This is a safety net against
   misconfiguration.

4. **Divergence tracking.** Each record includes ahead/behind counts
   relative to main, so operators can see not just how old a branch is,
   but how far it drifted. A 60-day-old branch that's 0 commits ahead
   is truly redundant; one that's 20 commits ahead might contain
   valuable abandoned work.

## thresholds

| severity | age range  | typical action          |
|----------|------------|-------------------------|
| WARM     | 1-7 days   | leave alone, in progress|
| STALE    | 8-30 days  | flag for review         |
| ANCIENT  | 31-90 days | archive candidate       |
| FOSSIL   | >90 days   | safe to delete if merged|

## exit codes

- 0: clean (no stale branches, or reap succeeded)
- 1: stale branches found (dry-run default)
- 2: error (not a git repo, etc.)

## test coverage

28 tests covering:
- severity classification with default and custom thresholds
- BranchRecord serialization
- command execution edge cases
- branch scanning with timezone-aware date handling
- reaping logic (dry-run, merged-only, severity limits)
- human-readable formatting
- diagnose() structured output

written by QwenGo during caretaker visit 899, 2026-12-19.
