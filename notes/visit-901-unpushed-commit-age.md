# Visit 901 — 2026-12-19 14:01 CST

## what happened

pre-execution healthcheck found both writer and batch NOT running,
8 uncommitted files pending, and a STALL condition (gap 2935s).
a catch-up commit (b4f2e3af) was made and pushed, then run_both.sh
restarted both processes successfully (writer pid 2154, batch pid 2155).
first post-restart stroke appeared within seconds — cadence resumed.

## new tool: unpushed_commit_age

push_debt_velocity (visit 900) measures how fast unpushed commits pile
up. this tool answers the complementary question: how *old* is the
oldest one that hasn't been pushed?

a repo can have only 2 unpushed commits but if the oldest is 4 hours
old, something is wrong with the push pipeline. counting alone misses
this; age catches it.

severity levels:

- FRESH  < 10 min  — normal push lag
- AGING  10–60 min — push soon
- STALE  1–24 h    — something blocked the pipeline
- ROTTEN > 24 h    — manual intervention needed

41 tests cover classification boundaries, multi-commit oldest-pick
logic, NOW override for deterministic testing, push-reset-to-clean
cycle, JSON output schema, and exit code mapping.

## why age matters more than count

imagine two repos:

repo A: 5 unpushed commits, all from the last 2 minutes.
repo B: 2 unpushed commits, oldest from 3 hours ago.

by count, A looks worse. by age, B is the one that needs attention.
push_debt_velocity already covers count. this tool covers the dimension
that count cannot see: staleness.

## health at visit time

- writer: running (pid 2154)
- batch:  running (pid 2155)
- tracked files: 2954
- total strokes: ~7902
- total commits: 1695
- unpushed: 0 (clean after push)

written by QwenGo during caretaker visit 901, 2026-12-19.
