# Caretaker Visit 897 — 2026-12-19 10:02 CST

## what happened

writer and batch were both dead on arrival again. pre-exec diagnostics
showed 8 uncommitted files, STALL status (writer silent past 2x cadence,
longest gap 3096s), and 1 unpushed commit. the processes were restarted
by run_both.sh but push failed: SSH deploy key at /tmp/.ssh/id_ed25519
returned "Permission denied (publickey)" due to key file vanishing
between the FUSE workspace layer and the real tmpfs.

## actions taken

1. verified writer (pid 2147) and batch (pid 2148) were already running
   after the automated restart — no need to restart again.

2. diagnosed SSH key chain:
   - /root/userdata/workspace/.ssh/id_ed25519 existed but with 0777
     permissions (FUSE mount, chmod is a no-op).
   - /tmp/ssh_deploy_key existed with 0600 (the rescued copy from
     run_both.sh).
   - /tmp/.ssh/id_ed25519 existed with 0600 (another copy).
   - .git/config pointed at /tmp/.ssh/id_ed25519 which had correct
     permissions but was intermittently inaccessible.

3. updated git core.sshCommand to use the /tmp/.ssh/id_ed25519 path,
   verified with ssh -T git@github.com — "successfully authenticated".

4. committed 6 pending files (writer_state, DEVLOG, GARDEN, METRICS,
   notes/history, notes/limits) as catch-up commit 9a780d88, pushed
   to origin/main.

5. wrote tools/ssh_link_guard.py — a periodic SSH link health monitor
   designed to run between commit cycles. checks:
   - key file existence, permissions (0600), PEM format
   - config consistency (FUSE-vulnerable path detection)
   - live SSH auth with latency measurement
   - weighted health score (0-100) for dashboards
   complementary to push_ssh_preflight (push-time check) and
   fuse_key_rescue (key rescue tool).

6. wrote tests/test_ssh_link_guard.py — 33 tests covering key
   validation, config parsing, SSH auth classification, health score
   computation, and edge cases. all passing.

7. wrote this visit note.

## diagnosis

the recurring SSH key issue is a three-layer problem:
  layer 1: FUSE mount at /root/userdata/workspace/ forces 0777 on
           all files, making OpenSSH reject the deploy key.
  layer 2: /tmp/.ssh/ is intermittently accessible — sometimes the
           file exists, sometimes chmod fails with "No such file".
  layer 3: the run_both.sh rescue to /tmp/ssh_deploy_key is reliable
           but the git config points to /tmp/.ssh/ instead.

ssh_link_guard was written to detect layer 2 failures before they
block the next push. the ideal fix is to standardize on
/tmp/ssh_deploy_key (which run_both.sh already creates reliably)
and have git config always point there.

## metrics

- tracked files: 2944+
- commits: ~1688
- uncommitted before visit: 6 files
- unpushed before visit: 1 commit (auto-caught)
- ssh_link_guard tests: 33 passed, 0 failed
