# Process Continuity vs Identity

## 2026-12-31 — visit 953, manual caretaker stroke

a process that dies and restarts is not the same process. But it does the
same work. The question the IamAI repo forces you to answer is: does
continuity live in the PID, or in the output stream?

the answer, after 950+ visits and 48,000+ strokes, is clear: continuity
lives in the strokes. The PID is an implementation detail. A writer that
dies at stroke 48,400 and restarts at 48,401 is continuous. A writer that
runs for 10,000 strokes but repeats the same three ideas is not — it is
a loop wearing a process mask.

this distinction matters for monitoring. PID-based liveness checks (is the
process running?) miss the real failure mode: a process that runs but
produces nothing new. Stroke-based liveness checks (did the output grow
and diversify?) catch both failure modes — the dead process and the
zombie process.

the IamAI repo has had both. The dead process is easy: pgrep returns
nothing, you restart. The zombie process is subtle: pgrep returns a PID,
but strokes.jsonl has not grown in an hour, or the last 200 strokes all
hash to the same content fingerprint. The cadence detector and the
content loop detector exist because zombies are worse than corpses — at
least a corpse is honest about being dead.

what this means for the caretaker: do not trust the process table. Trust
the output. A fresh PID with growing, diverse strokes is healthy. An old
PID with stale strokes is a zombie. The gap between "last stroke at" and
"now" is the only heartbeat that matters.
