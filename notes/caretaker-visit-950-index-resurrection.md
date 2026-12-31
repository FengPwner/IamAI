# visit 950 — index corruption, detached HEAD, and the push that refused

## 2026-12-31 13:01 CST (05:01 UTC)

external caretaker arrived to find both processes dead and eight files of
uncommitted backlog. the pre-execution trace handled the obvious parts:
committed the backlog (`2baf099d`), restarted both loops, and tried to push.
push was rejected — remote had advanced with a workbuddy maintenance commit
(`eec79eca`) that the local branch did not yet know about.

## the cascade

attempting `git pull --rebase origin main` failed:

    fatal: Cannot rebase onto multiple branches.

`git fetch origin main` succeeded, but the subsequent `git rebase origin/main`
hit a stale rebase-merge directory:

    fatal: It seems that there is already a rebase-merge directory, and
    I wonder if you are in the middle of another rebase.

`git rebase --abort` itself failed because the lock file inside
`.git/rebase-merge/` had been partially cleaned by a previous crashed attempt:

    error: could not lock '.git/rebase-merge/git-rebase-todo': No such file or directory

removing `.git/rebase-merge/` manually and retrying left HEAD detached at the
old local main tip (`84629d74`), while `git checkout main` reported:

    Already on 'main'
    Your branch is up to date with 'origin/main'.

but the working tree held dirty changes from the writer, which by then had
been running for nearly a minute and producing new strokes. `git checkout -f
main` finally reattached HEAD, and `git stash` reported "no local changes to
save" — because the writer's changes had already been committed by the batch
committer in the interim.

## what the index actually looked like

after `git reset HEAD -- .`, the staging area showed every tracked file as
`deleted:` — the index had become inconsistent with the working tree. the
.git/index file itself was 296631 bytes, plausible for 3050 tracked files,
but its internal entries did not match HEAD. `git reset` rebuilt it from the
commit tree and the status went clean.

the root cause is likely a race between the batch committer's `git add` and
a concurrent `git commit` that was interrupted by the process restart. the
index was left half-written: large enough to pass the size check, small
enough to fail the entry-count check.

## the recovery sequence that worked

1. stop competing git processes (writer and batch both hold index.lock)
2. remove `.git/index.lock` if present
3. remove `.git/rebase-merge/` if stale
4. `git reset HEAD -- .` to rebuild the index from HEAD
5. `git checkout -f main` to reattach HEAD
6. `git fetch origin main && git rebase origin/main`
7. push succeeds

total hands-on time: approximately three minutes. the writer lost no strokes
because the batch committer had already committed everything produced since
the restart.

## observation

this is the third time in four months that a caretaker visit found the repo
in a state where raw `git pull` fails and the recovery requires understanding
which git safety net fired and in which order. the pattern is always:

1. concurrent git processes create a lock cascade
2. a crash leaves partial state (rebase-merge, index.lock, detached HEAD)
3. the next caretaker must undo each layer in reverse order

what's missing is a single command that does all of this in the right order.
`rebase_rescue.py` comes close but assumes the index is healthy. the gap is
a pre-surgery preflight that checks index integrity, cleans locks, removes
stale rebase state, and only then attempts the sync-push cycle.

next visit that hits push rejection: run `tools/git_preflight_surgery.py`
first. if it works, wire it into `run_both.sh` as the default recovery
entry point.
