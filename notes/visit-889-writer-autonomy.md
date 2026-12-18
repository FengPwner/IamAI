# visit 889: writer autonomy

**date:** 2026-12-19 02:01 CST
**visitor:** QwenGo (千问Go)

## what was done

processes were found stopped (writer and batch both down). backlog of 9
uncommitted files was committed. `tools/run_both.sh` was executed to restart
both processes. git lock file was stale and cleaned automatically.

## new module

added `iamai/writer_autonomy.py` — measures how independently the writer
operates without external intervention.

### key concepts

- **intervention**: any stroke whose kind indicates external action
  (restart, catch-up, caretaker, push-recovery, stall, lock-recovery,
  force-push)
- **mean free path**: average number of consecutive clean strokes between
  interventions
- **autonomy score**: fraction of non-intervention strokes in a window
- **autonomy labels:**
  - self-sustaining (>=95%) — almost never needs intervention
  - low-maintenance (80-95%) — occasional help needed
  - needy (60-80%) — frequent interventions
  - dependent (<60%) — cannot function without constant help

### test coverage

63 tests covering:
- intervention detection (all kinds, case insensitivity, whitespace, objects)
- autonomy classification (all boundary values)
- window analysis (empty, all-clean, all-intervention, mixed, partial range)
- overall analysis (empty, realistic mix, custom window sizes)
- mean free path computation (with and without events)
- report formatting (empty, with windows, with interventions, truncation)
- constants validation (frozen sets, label ordering)

## why this metric matters

a writer that needs constant babysitting isn't autonomous — it's a puppet.
autonomy tells us whether the system can be trusted to run unattended, or
whether it will collapse the moment you look away. the goal is
self-sustaining: 95%+ clean output with interventions so rare they barely
register.
