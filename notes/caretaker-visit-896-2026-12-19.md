# Caretaker Visit 896 — 2026-12-19 09:01 CST

## what happened

both writer and batch were dead on arrival. the pre-execution
diagnostics showed 7 uncommitted files and a STALL: writer silent
past 2× its cadence, with the longest gap at 3071 seconds. the
restart script brought them back, but the batch committer couldn't
push — SSH deploy key was at /root/userdata/workspace/.ssh/id_ed25519
while .git/config pointed at /root/.ssh/id_ed25519 (wrong path),
and the FUSE filesystem underneath workspace locked permissions at
0777, making chmod a no-op.

## actions taken

1. diagnosed the two-layer SSH failure:
   - layer 1: git config referenced /root/.ssh/id_ed25519 but the
     key actually lived at /root/userdata/workspace/.ssh/id_ed25519.
   - layer 2: even after updating core.sshCommand to the correct
     path, OpenSSH rejected the key because the FUSE mount ignores
     chmod — permission bits stayed 0777 regardless.

2. rescued the key by copying it to /tmp/.ssh/ (a non-FUSE tmpfs
   where chmod works), set permissions to 0600, and updated git
   config to point at the rescued copy. verified with
   ssh -T git@github.com — "successfully authenticated".

3. committed the 7-file backlog (catch-up commit 684b163b) and
   pushed to origin/main. push confirmed everything up-to-date.

4. wrote tools/fuse_key_rescue.py — an automated tool that detects
   FUSE-masked SSH key permissions across all known key locations,
   copies affected keys to a writable rescue directory with correct
   0600 permissions, updates .git/config core.sshCommand, and
   optionally verifies against GitHub. 39 tests in
   tests/test_fuse_key_rescue.py covering scan, rescue, git update,
   SSH verify, dry-run, edge cases.

5. wrote caretaker visit note (this file).

## observations

- the FUSE permission masking is a persistent environmental
  constraint, not a bug in the repo. every key created or stored
  under /root/userdata/workspace/.ssh/ will always have 0777
  permissions. the fix (copy to /tmp) is simple but has to be
  re-applied every time the container recycles and /tmp is wiped.
  fuse_key_rescue.py automates this so future caretaker visits
  (or the batch committer itself) can self-heal.

- the compound failure pattern from visits 107-108 is still the
  same: processes die → backlog accumulates → push fails. what's
  new is the SSH key layer on top. the caretaker now has tools for
  each individual failure (auto_lock_clean, run_both.sh restart,
  push_ssh_preflight, fuse_key_rescue) but no single orchestrator
  chains them. visit 108 already noted this gap and it remains
  unfilled after 788 visits.

- writer cadence is healthy post-restart: gap dropped from 3096s
  to 7s in one cycle. 2941 tracked files, 400 strokes across 6
  categories, no new drift.

## diagnosis summary

| check                | before          | after           |
|----------------------|-----------------|-----------------|
| writer running       | no              | yes (pid 2145)  |
| batch running        | no              | yes (pid 2146)  |
| uncommitted files    | 7               | 0               |
| SSH auth             | denied (FUSE)   | authenticated   |
| push status          | blocked         | up-to-date      |
| longest gap          | 3071s (STALL)   | 7s (healthy)    |
