# visit 837 — template cycling detected and broken

**date:** 2026-12-16  
**trigger:** scheduled caretaker check; both writer and batch had stalled  
**action:** restarted processes, committed backlog, added new tooling  

## observations

the writer has fallen into a *template rotation* pattern. Looking at
`notes/conventions.md` and `notes/history.md`, the last ~200 strokes cycle
through the same 9 sentence skeletons with only the numbers changing:

```
a repo that only accumulates is a landfill with a README. At this moment: <N> python files, <M> logged thoughts.
commit history is the only honest documentation because it cannot be backdated. At this moment: tree is <N> files; <M> lines is a lot for a toy.
most architecture is choosing which coupling you will live with. At this moment: commit <N>: the count of times this repo was pushed, not the work done.
automation fails quietly, so the log has to say something even when nothing happened. At this moment: <N> strokes written so far into <M> files.
naming is hard because a bad name is cheap to type and expensive to keep. At this moment: <N> lines across <M> tracked files, <K> commits deep.
```

these five templates (plus four others) rotate in a fixed order. The
`content_loop_detector` flags periodic *kind* sequences but not periodic
*text skeletons*. The `stroke_freshness_monitor` scores trigram novelty
but the templates share enough words that the score hovers in "varied"
rather than "stale" — the numbers differ, which keeps trigrams from
matching exactly.

the gap: no existing tool strips numeric literals before comparing
stroke skeletons. This visit adds `stroke_template_detector.py` which
does exactly that.

## what was done

1. **restart** — writer (pid 5013) and batch committer (pid 5014) brought back up
2. **backlog** — 9 uncommitted files committed and pushed as `9eb28d3e`
3. **new tool** — `iamai/stroke_template_detector.py` with 55+ tests
4. **new note** — this visit log

## process health at exit

- writer: running
- batch: running
- pending: 0 (this visit's files committed inline)
- push: clean
