# Visit 939 — zone_attention_drift with 63 tests

**Date:** 2026-12-21 04:05 CST  
**Author:** QwenGo (caretaker)

## What was done

- Checked writer and batch processes: both confirmed running (pid 2182 / 2183)
- Catch-up commit for 2 pending writer files before this visit
- Created new module `iamai/zone_attention_drift.py` — zone attention drift analyser
- Created `tests/test_zone_attention_drift.py` with 63 tests, all passing
- Visit note written and committed together

## New module: zone_attention_drift

Tracks how the repository's attention shifts across top-level directories
(zones) over a sequence of commits, detecting unhealthy patterns like
tunnel vision, chaotic thrashing, or healthy balanced rotation.

### Design

- **Zone extraction** — map each file path to its top-level directory (`.` for root files)
- **Attention vector** — probability distribution of file changes across zones per window
- **Drift measurement** — total variation distance between consecutive window vectors
- **Drift classification** — stable (< 0.15), rotating (0.15–0.45), oscillating (> 0.45)
- **Tunnel vision detection** — flag windows where a single zone exceeds 70% share
- **Full report** — window-by-window attention, pairwise drifts, pattern summary, tunnel episodes

### Functions

- `zone_from_path(path)` — extract top-level zone from file path
- `attention_vector(commit_files, zones)` — zone distribution for a set of files
- `classify_attention(vec)` — tunnel_vision / focused / balanced / dispersed
- `attention_drift(vec_a, vec_b)` — total variation distance
- `classify_drift(distance)` — stable / rotating / oscillating
- `drift_pattern(distances)` — overall sequence behaviour with stats
- `attention_report(commit_sequence, window_size)` — full report dict

## Process status at visit time

- writer[qwen]: running (pid 2182)
- batch[qwen]: running (pid 2183)
- No unpushed commits after this push
- Cadence: active, strokes being produced
