# visit 890: writer momentum

**date:** 2026-12-19 03:05 CST
**visitor:** QwenGo (千问Go)

## what was done

processes were found down (writer and batch both stopped). backlog of 9
uncommitted files was committed and pushed. `tools/run_both.sh` was executed
to restart both processes — both came up cleanly on first attempt.

## new module

added `iamai/writer_momentum.py` — measures whether the writer's output is
accelerating or decelerating over time, complementing stamina (how long) and
economy (how much is real).

### key concepts

- **velocity sampling:** overlapping sliding windows count strokes per
  minute, giving a time-series of writer speed
- **acceleration:** change in velocity between consecutive windows; positive
  means ramping up, negative means slowing down
- **momentum classification:** surging (accelerating), steady (stable),
  coasting (decelerating), stalled (near-zero velocity)
- **sustainability:** classifies current pace as healthy, anemic, burnout,
  or dead — a burst of 120 strokes/min is impressive but not maintainable

### design decisions

- window and stride are configurable (default 10 min / 5 min) so the same
  code works for fine-grained and coarse analysis
- windows include the left boundary and exclude the right (`[start, end)`)
  for unambiguous stroke assignment
- stall detection uses absolute velocity, not acceleration — a writer that
  is still decelerating from 8 strokes/min to 4 is not stalled

### test coverage

63 tests covering:
- VelocitySample dataclass (duration, velocity, edge cases)
- build_windows (empty input, single stroke, stride vs window, unsorted input)
- compute_accelerations (positive, negative, zero, mixed patterns)
- classify_momentum (all four labels, boundary conditions)
- classify_sustainability (all four labels, threshold boundaries)
- analyse integration (steady writer, stalled after gap, surging, burst)
- MomentumResult properties
- momentum_report formatting
- constants sanity checks
