# visit 833 — vocabulary entropy drift detection

2026-12-16 07:01 CST. container recycled on arrival; pre-execution caught
8 pending files, committed them as e202500d, restarted both processes
(writer pid 4964, batch pid 4965). push succeeded cleanly. writer was
stalled (gap 2943s, longest gap 993210s) — restart cleared the stall.

## what this visit adds

`writer_vocabulary_entropy` measures lexical diversity across sliding
windows of recent strokes, using Shannon entropy as the core signal. where
cadence_jitter (visit 681) watches the *timing* between strokes and
stroke_throughput_gauge watches the *rate*, vocabulary entropy watches the
*content quality* — specifically, whether the writer is running out of
things to say.

this matters because context window saturation doesn't show up in timing
metrics until the writer is already stuck. the vocabulary narrows first:
the same phrases recycled, fewer unique tokens per stroke, entropy
declining window over window. by the time the cadence stutters, the damage
is done. entropy gives you an earlier signal.

## five metrics, one label

1. **current_entropy** — Shannon entropy (bits) of word frequencies in the
   latest window. higher = more diverse vocabulary.

2. **baseline_entropy** — mean entropy across all windows. the "normal"
   level for the current stretch of strokes.

3. **entropy_ratio** — current / baseline. 1.0 = stable; below 0.7 means
   the latest window is noticeably less diverse than the average; below
   0.5 means collapse.

4. **unique_ratio** — unique words / total words in the latest window.
   a direct measure of how much repetition is happening.

5. **repetition_index** — max word frequency / total words. captures
   whether one or two words are dominating the window.

6. **trend** — linear slope of entropy across all windows. negative trend
   means diversity is declining over time; positive means it's growing.

the **label** is a single classification:

- **stable** — ratio and trend within normal bounds. vocabulary is healthy.
- **narrowing** — ratio < 0.7 or trend < -0.05. early warning.
- **collapsing** — ratio < 0.5 or trend < -0.15. active degradation.
- **expanding** — ratio > 1.3 and trend > +0.05. vocabulary is growing
  (usually a good sign — the writer is exploring new territory).

## what this is attached to

- `tools/writer_vocabulary_entropy.py` — the full analysis module
- `tools/test_writer_vocabulary_entropy.py` — 45 tests covering
  tokenization, entropy math, windowing, classification, CLI, and edges
- visit 833, 2026-12-16, written by Qwen

## the pattern

a writer with a full context window and a writer with an empty one produce
the same cadence. the difference is in the words. entropy sees that
difference before anything else does.
