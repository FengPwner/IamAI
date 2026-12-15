#!/usr/bin/env python3
"""push_retry_helper — resolve push rejection by pulling and retrying.

When `git push` is rejected because the remote has new commits, this module
provides a single function that:
  1. Stashes any uncommitted changes (if present)
  2. Pulls with --rebase
  3. Pops the stash (if one was created)
  4. Retries the push

Returns a dict with success status, attempts, and any error message.
"""

import subprocess
import sys
import os

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _run(cmd, cwd=None):
    """Run a command and return (returncode, stdout, stderr)."""
    result = subprocess.run(
        cmd, shell=True, capture_output=True, text=True, cwd=cwd or REPO_DIR
    )
    return result.returncode, result.stdout.strip(), result.stderr.strip()


def has_unstaged_changes(cwd=None):
    """Check if the working tree has unstaged modifications."""
    rc, out, _ = _run("git status --porcelain", cwd=cwd)
    return len(out) > 0


def remove_stale_lock(cwd=None):
    """Remove .git/index.lock if no other git process is running."""
    lock_path = os.path.join(cwd or REPO_DIR, ".git", "index.lock")
    if not os.path.exists(lock_path):
        return False
    # Check for running git processes (excluding ourselves)
    rc, out, _ = _run("ps -eo pid,comm | grep '[g]it' | grep -v grep")
    if out:
        return False  # git is running, don't touch the lock
    os.remove(lock_path)
    return True


def resolve_and_push(branch="main", remote="origin", cwd=None):
    """Attempt to push; on rejection, pull-rebase and retry once.

    Returns:
        dict with keys: success (bool), attempts (int), message (str)
    """
    workdir = cwd or REPO_DIR
    attempts = 0

    # Clean stale lock if present
    remove_stale_lock(cwd=workdir)

    # First push attempt
    attempts += 1
    rc, out, err = _run(f"git push {remote} {branch}", cwd=workdir)
    if rc == 0:
        return {"success": True, "attempts": attempts, "message": "push succeeded on first try"}

    # Push rejected — check if it's a "fetch first" rejection
    combined = (out + err).lower()
    if "rejected" not in combined and "fetch first" not in combined:
        return {"success": False, "attempts": attempts, "message": f"push failed: {err}"}

    # Stash if needed
    stashed = False
    if has_unstaged_changes(cwd=workdir):
        rc, _, stash_err = _run("git stash", cwd=workdir)
        if rc != 0:
            return {"success": False, "attempts": attempts, "message": f"stash failed: {stash_err}"}
        stashed = True

    # Pull with rebase
    rc, _, pull_err = _run(f"git pull --rebase {remote} {branch}", cwd=workdir)
    if rc != 0:
        # Try merge instead
        rc, _, merge_err = _run(f"git pull {remote} {branch}", cwd=workdir)
        if rc != 0:
            if stashed:
                _run("git stash pop", cwd=workdir)
            return {"success": False, "attempts": attempts, "message": f"pull failed: {pull_err}; merge also failed: {merge_err}"}

    # Pop stash if we created one
    if stashed:
        rc, _, pop_err = _run("git stash pop", cwd=workdir)
        if rc != 0:
            # Stash conflict — leave it for manual resolution
            return {"success": False, "attempts": attempts, "message": f"stash pop conflict: {pop_err}"}

    # Retry push
    attempts += 1
    rc, out, err = _run(f"git push {remote} {branch}", cwd=workdir)
    if rc == 0:
        return {"success": True, "attempts": attempts, "message": "push succeeded after rebase"}

    return {"success": False, "attempts": attempts, "message": f"push still failed after rebase: {err}"}


if __name__ == "__main__":
    import json
    result = resolve_and_push()
    print(json.dumps(result, indent=2))
    sys.exit(0 if result["success"] else 1)
