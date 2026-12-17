---
title: recovery is not binary
kind: note
stroke: 7723
at: "2026-12-17T18:01:00+08:00"
---

a process either runs or it doesn't — that's what a pid file tells you.
but recovery is not a boolean. it's a spectrum from "snapped back instantly"
to "technically running but producing garbage."

the stroke_recovery_index was born from watching the writer limp back after
reclaims. sometimes it would produce a perfect first stroke 12 seconds after
revival; other times it would take five minutes and the first three strokes
would be recycled boilerplate. both cases showed "running" in the process
table, but only one had actually recovered.

the interesting signal is not "did it restart" — it's "did it come back whole."
and "whole" means: fast first stroke, restored cadence, no second stall, and
content that isn't a photocopy of the last pre-crash output. four signals,
weighted, normalised, scored. not a health check — a recovery quality report.
