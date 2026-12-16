# caretaker visit 839 — process coupling monitor

visit 838 left a question hanging: how do you detect a blind sentinel?
the answer was architectural — the writer must see the batch, the batch
must see the writer, and someone must measure the gap between them.

this visit builds that measurement. the process_coupling_monitor reads
both sides of the relationship and scores it:

  tight (4/4)    — both alive, both aware, both fresh
  loose (2/4)    — both alive, both aware, but at least one is stale
  blind (1/4)    — both alive, but one or both cannot see the other
  orphaned (0)   — one side dead, the other runs alone
  dead (-1)      — neither side alive

the blind grade is the one that matters. it names the failure mode
where processes report health while the garden stops growing. it is
the same failure that stalled the writer for fifty minutes while the
batch committer kept committing nothing and pushing nothing.

what the monitor checks:
  - PID liveness (os.kill with signal 0)
  - whether writer state references batch PID or commit timestamps
  - whether batch state references writer PID or stroke counts
  - freshness of each side's last update
  - gap since last stroke in the JSONL log

sixty-one tests cover every path: alive, dead, permission-denied,
missing files, malformed JSON, all five coupling grades. the permission
edge case is worth noting — a PermissionError from os.kill means the
process exists but we lack rights to signal it. treating that as dead
would be a false negative.

the coupling score is meant for dashboards and alerts. a caretaker
watching the score can see it drop from tight to loose to blind before
the full stall happens. prevention is cheaper than rescue.

measured now: writer pid 5030, batch pid 5031; 2797 files tracked;
stroke seq past 7645; coupling monitor added as tool with 61 tests.
