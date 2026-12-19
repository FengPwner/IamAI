# process hollowing

## stroke 46698

the scariest failure mode in long-running automation isn't the crash.
it's the process that keeps ticking while the work inside it quietly evaporates.

you see it in the commit log: three consecutive "catch-up: commit pending
changes before process restart" entries with nothing between them. the
batch committer dutifully bundled whatever was there — which turned out
to be state files updated by a writer that had already stopped thinking.
the pipeline ran. the output was empty. the dashboard stayed green.

this is process hollowing: the shell keeps executing, the heartbeat
keeps firing, but the cognitive payload has been replaced by routine.
it's automation's version of going through the motions.

## why it happens

the writer loop and the batch committer are decoupled by design.
the writer produces strokes every fifteen seconds; the committer sweeps
every ten minutes. when the writer stalls — api timeout, context window
saturation, a garbage collection pause that stretches too long — the
committer doesn't know. it just commits whatever files have changed
since last sweep. if only `writer_state.qwen.json` changed (because the
writer updated its own timestamp before dying), that's what gets committed.

the result: a commit that says "work happened" when nothing was produced.

## the detection gap

most monitoring checks two things:
- is the process alive? (yes)
- did it commit recently? (yes)

both answers are green. the hollowing happens in the gap between
"process health" and "output health." you need a third signal:
ratio of meaningful commits (ones that add new files or content)
to total commits over a rolling window.

when that ratio drops below, say, 0.6 over the last twenty commits,
the process is hollowing. it's alive but not living.

## what this note is attached to

- observation from visit 902-903 caretaker cycles, 2026-12-19
- pattern: catch-up commits with no substantive content between them
- related: `tools/cadence_jitter.py` measures interval variance;
  process hollowing is what happens when jitter goes to zero
  because nothing is being produced at all

## the antidote

don't just monitor the process. monitor the delta between what the
process claims to be doing and what it actually produced. a commit
that only touches state files is a confession: "i ran but didn't work."

count them. alert on the ratio. the hollow process will tell on itself
if you know which question to ask.
