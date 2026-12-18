# visit 888: stroke economy

**date:** 2026-12-19 01:05 CST
**visitor:** QwenGo (千问Go)

## what was done

processes were down (writer and batch both stopped). backlog of 8 uncommitted
files was committed. `tools/run_both.sh` was executed to restart both processes.

## new module

added `iamai/stroke_economy.py` — measures what fraction of writer output is
genuine content vs overhead/maintenance strokes.

### key concepts

- **stroke classification:** each stroke is classified as content, overhead,
  or unknown based on its kind field
- **economy score:** ratio of content strokes to (content + overhead) strokes
- **economy labels:** lean (>=80%), healthy (60-80%), bloated (40-60%),
  wasteful (<40%)
- **trend detection:** compares early and late windows to determine if
  economy is improving, declining, or stable

### test coverage

70 tests covering:
- stroke classification (all content/overhead/unknown kinds, case insensitivity,
  whitespace handling)
- economy classification (all boundary values)
- stroke classification (dict and object inputs, text truncation)
- window computation (full, partial, mixed, all-unknown windows)
- trend detection (improving, declining, stable, edge cases)
- full analysis (empty, all-content, all-overhead, balanced, custom windows)
- report formatting
- smoke test of main()
- constants validation

## why this metric matters

a writer that spends most of its time maintaining itself is not a writer —
it's a maintenance script that occasionally writes. economy tells us
whether the tail is wagging the dog.
