# topic-loop-stall — 2026-12-18

The history log shows a clear topic loop in the auto-writer: for dozens
of consecutive strokes it cycles through three module names —
`parse_kv.py`, `retry.py`, `chunk_text.py` — each time logging
"already in the pool, nothing new to add."  The writer is burning
strokes without producing new content.

Root cause (hypothesis): the state file lists a small pool of
"recent modules" and the writer picks from them round-robin.  When the
pool shrinks to three, the writer has nothing else to choose and
enters a fixed-point loop.

Fix direction:
1. Detect the loop with `stroke_topic_loop_detector` (score ≥ 0.75 = stuck).
2. When stuck, the writer should either:
   a. Drop the exhausted candidates from the pool and explore new modules.
   b. Switch to a different stroke kind (thought, snippet, note) to break
      the repetition.
   c. Log a "loop-break" stroke and pause until the next caretaker visit.

This is the first real stall pattern we've caught in the wild — the
topic loop detector was built specifically to flag it.
