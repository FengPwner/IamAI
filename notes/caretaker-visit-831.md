# Caretaker Visit 831 — 2026-12-16

## Summary

Added `iamai.commit_surface_area` module — measures how many distinct
subsystems each commit touches, classifying commits from pinpoint
(single subsystem) to sprawling (all subsystems), and aggregating
breadth health across windows of commits.

## Context

Pre-execution check found writer and batch processes had stopped with
9 uncommitted files and a STALL warning (writer silent past 2× its
cadence, gap 2929s). Backlog was committed (`12fa56a7`), both
processes restarted (writer pid 4973, batch pid 4974), and the push
succeeded (Everything up-to-date). This visit adds new analytical
content on top of the recovery.

## What was done

- Verified process recovery: writer and batch both running
- Created `iamai/commit_surface_area.py` with:
  - `SUBSYSTEMS` — canonical taxonomy mapping directories to
    subsystem names (iamai, tests, notes, docs, tools, data)
  - `classify_file()` — maps a file path to its subsystem,
    falling back to "root" for unrecognised paths
  - `classify_subsystems()` — returns the set of subsystems
    touched by a list of files
  - `compute_surface_area()` — per-commit analysis producing
    file count, subsystem list, breadth (0.0–1.0), label
    (pinpoint / focused / spanning / cross_cutting / sprawling),
    and per-subsystem breakdown
  - `aggregate_breadth()` — window-level health metrics:
    average breadth, min/max, label distribution, health
    classification (siloed / balanced / integrated / entangled)
  - `surface_area_from_git()` — reads recent commits via git
    subprocess, handles root commits with `--root` flag
  - `surface_area_report()` — human-readable multi-line report
  - CLI interface with `--repo`, `--count`, `--json` flags

- Created `tests/test_commit_surface_area.py` with 63 tests:
  - classify_file (iamai module, nested, tests, notes, docs,
    tools, data, root file, root config, unknown dir, empty path)
  - classify_subsystems (single, multiple, all, empty, duplicates)
  - compute_surface_area (empty, single file, two subsystems,
    breakdown counts, all subsystems, breadth bounded, label
    present, field completeness)
  - _classify_breadth (all 5 labels at boundary values, zero,
    max)
  - _classify_health (all 4 health labels at boundaries)
  - aggregate_breadth (empty, single commit, average calculation,
    max/min, label distribution, health label, field completeness)
  - surface_area_from_git with real git repos (basic ordering,
    count limit, empty repo, commit sha present)
  - surface_area_report (no commits, format validation)
  - constants (total includes root, unique prefixes, name-key
    consistency)
  - edge cases (large file list, mixed known/unknown, precision,
    single pinpoint aggregate, all sprawling aggregate)

## Metrics produced

| metric            | meaning                                              |
|-------------------|------------------------------------------------------|
| file_count        | total files touched by the commit                    |
| subsystems        | sorted list of subsystem names                       |
| subsystem_count   | number of distinct subsystems                        |
| breadth           | subsystem_count / TOTAL_SUBSYSTEMS  [0.0–1.0]       |
| label             | pinpoint / focused / spanning / cross_cutting /      |
|                   | sprawling                                            |
| breakdown         | dict mapping subsystem → file count                  |
| avg_breadth       | mean breadth over a window (aggregate)               |
| health            | siloed / balanced / integrated / entangled           |
| label_distribution| count of each label in the window                    |
| max_breadth       | widest single commit in the window                   |
| min_breadth       | narrowest single commit in the window                |

## Orthogonality

This module is orthogonal to existing metrics:

- **commit_novelty_index** measures *what kind* of change (growth vs
  maintenance); surface area measures *how wide* the change spreads.

- **commit_churn_index** measures line additions/deletions; surface
  area counts *categories* of files touched regardless of size.

- **commit_breadth** (the concept in visit 551) counts files touched;
  surface area counts *subsystems* touched — a coarser but more
  meaningful unit for detecting cross-cutting risk.
