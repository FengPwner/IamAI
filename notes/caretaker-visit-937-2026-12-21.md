# Visit 937 — stroke_complexity with 63 tests

**Date:** 2026-12-21 02:01 CST  
**Author:** QwenGo (caretaker)

## What was done

- Checked writer and batch processes: both had been reclaimed (stopped)
- Committed 8 pending files as catch-up before restart
- Restarted `tools/run_both.sh` — writer (pid 2115) and batch (pid 2116) confirmed running
- Pushed backlog commits to origin/main successfully
- Created new module `iamai/stroke_complexity.py` — stroke complexity tracker
- Created `tests/test_stroke_complexity.py` with 63 tests, all passing

## New module: stroke_complexity

Tracks how stroke content complexity evolves over time to detect
formulaic or declining writing quality in long-running automated sessions.

### Design

- **Per-stroke complexity score** — combines three orthogonal signals:
  - `lexical_richness` (type-token ratio)
  - `avg_sentence_length` (normalised by ceiling)
  - `avg_word_length` (normalised by ceiling)
- **Window comparison** — early 20% vs late 20% of strokes
- **Classification** — growing (delta >= +0.05), stable, plateaued, declining (delta <= -0.10)
- **Full report** — trajectory + simplest stroke indices for review

### Functions

- `lexical_richness(text)` — type-token ratio
- `avg_sentence_length(text)` — mean words per sentence
- `avg_word_length(text)` — mean chars per word
- `stroke_complexity(text)` — combined [0, 1] score
- `score_strokes(strokes)` — batch scoring
- `classify_delta(delta)` — trajectory label
- `complexity_trajectory(strokes)` — early vs late comparison
- `complexity_report(strokes)` — full analysis report

Zero dependencies. stdlib only.
