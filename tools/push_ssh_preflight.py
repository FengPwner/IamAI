#!/usr/bin/env python3
"""push_ssh_preflight.py — quick SSH health check before git push.

Checks the full chain that a push needs:
  1. Deploy key file exists and is readable.
  2. Permissions are 0600 (OpenSSH rejects looser perms).
  3. GIT_SSH_COMMAND points at the right key.
  4. ssh -T git@github.com succeeds (authenticated).

Exit codes:
    0 — all checks pass, push should succeed
    1 — one or more checks failed (details printed)
    2 — cannot determine (missing config)

Usage:
    python3 tools/push_ssh_preflight.py
    python3 tools/push_ssh_preflight.py --key /tmp/ssh_deploy_key
    python3 tools/push_ssh_preflight.py --json
    python3 tools/push_ssh_preflight.py --timeout 5
"""

import argparse
import json
import os
import stat
import subprocess
import sys
from pathlib import Path


def find_repo_root(start: Path | None = None) -> Path:
    """Walk up from start (or cwd) to find the repo root containing .git/."""
    p = start or Path.cwd()
    for parent in [p, *p.parents]:
        if (parent / ".git").exists():
            return parent
    return p


def check_key_exists(key_path: Path) -> dict:
    """Check that the deploy key file exists and is a regular file."""
    result = {
        "check": "key_exists",
        "path": str(key_path),
        "pass": False,
        "detail": "",
    }
    if not key_path.exists():
        result["detail"] = f"key file not found: {key_path}"
        return result
    if not key_path.is_file():
        result["detail"] = f"not a regular file: {key_path}"
        return result
    result["pass"] = True
    result["detail"] = "key file exists"
    return result


def check_key_permissions(key_path: Path) -> dict:
    """Check that key file permissions are 0600 (owner read/write only).

    OpenSSH refuses to use a private key that is readable by group or others.
    On FUSE-mounted filesystems (like some workspace environments), all files
    may report 0777 regardless of chmod — this check detects that condition.
    """
    result = {
        "check": "key_permissions",
        "path": str(key_path),
        "pass": False,
        "detail": "",
        "mode": None,
    }
    if not key_path.exists():
        result["detail"] = "key file missing, cannot check permissions"
        return result

    try:
        st = key_path.stat()
        mode = stat.S_IMODE(st.st_mode)
        result["mode"] = oct(mode)

        if mode == 0o600:
            result["pass"] = True
            result["detail"] = "permissions are 0600 (correct)"
        elif mode & 0o077:
            result["detail"] = (
                f"permissions {oct(mode)} are too open; "
                f"OpenSSH will reject this key. "
                f"Run: chmod 600 {key_path} or copy to /tmp with correct perms"
            )
        else:
            result["pass"] = True
            result["detail"] = f"permissions {oct(mode)} acceptable"
    except OSError as e:
        result["detail"] = f"cannot stat key: {e}"

    return result


def check_git_ssh_command() -> dict:
    """Check that GIT_SSH_COMMAND is set and references a valid key path."""
    result = {
        "check": "git_ssh_command",
        "pass": False,
        "detail": "",
        "value": None,
    }
    cmd = os.environ.get("GIT_SSH_COMMAND")
    if not cmd:
        result["detail"] = (
            "GIT_SSH_COMMAND is not set. "
            "git push will use system default ssh, which may not find the deploy key."
        )
        return result

    result["value"] = cmd

    # Extract the -i argument (identity file path)
    parts = cmd.split()
    key_path = None
    for i, part in enumerate(parts):
        if part == "-i" and i + 1 < len(parts):
            key_path = Path(parts[i + 1])
            break

    if key_path is None:
        result["detail"] = "GIT_SSH_COMMAND has no -i flag; using default key"
        result["pass"] = True  # might still work with default key
        return result

    if key_path.exists():
        result["pass"] = True
        result["detail"] = f"GIT_SSH_COMMAND references existing key: {key_path}"
    else:
        result["detail"] = (
            f"GIT_SSH_COMMAND references missing key: {key_path}. "
            f"The deploy key may have been cleaned up or never rescued."
        )

    return result


def check_ssh_connection(
    key_path: Path | None = None,
    timeout: int = 10,
    known_hosts: Path | None = None,
) -> dict:
    """Attempt ssh -T git@github.com and check for successful authentication.

    GitHub returns exit code 1 even on success (it says "Hi X! You've
    successfully authenticated" then closes). We look for that message
    in stderr rather than relying on exit code.
    """
    result = {
        "check": "ssh_connection",
        "pass": False,
        "detail": "",
        "authenticated_as": None,
    }

    ssh_cmd = ["ssh", "-T", "-o", "BatchMode=yes"]
    if key_path:
        ssh_cmd.extend(["-i", str(key_path)])
    if known_hosts:
        ssh_cmd.extend(["-o", f"UserKnownHostsFile={known_hosts}"])
    ssh_cmd.extend(["-o", "StrictHostKeyChecking=accept-new", "git@github.com"])

    try:
        proc = subprocess.run(
            ssh_cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        stderr = proc.stderr or ""
        stdout = proc.stdout or ""
        combined = stdout + stderr

        if "successfully authenticated" in combined:
            # Extract username: "Hi USERNAME! You've successfully authenticated"
            import re

            match = re.search(r"Hi (\S+?)!", combined)
            if match:
                result["authenticated_as"] = match.group(1)
            result["pass"] = True
            result["detail"] = (
                f"authenticated as {result['authenticated_as'] or 'unknown'}"
            )
        elif "Permission denied" in combined:
            result["detail"] = (
                "SSH authentication failed: permission denied. "
                "The deploy key may be invalid, expired, or not added as a deploy key."
            )
        elif "Could not resolve" in combined:
            result["detail"] = "DNS resolution failed for github.com"
        elif "Connection timed out" in combined:
            result["detail"] = f"SSH connection timed out after {timeout}s"
        elif "Connection refused" in combined:
            result["detail"] = "SSH connection refused by github.com"
        else:
            result["detail"] = f"unexpected SSH result (exit {proc.returncode}): {combined[:200]}"

    except subprocess.TimeoutExpired:
        result["detail"] = f"SSH connection timed out after {timeout}s"
    except FileNotFoundError:
        result["detail"] = "ssh binary not found in PATH"
    except Exception as e:
        result["detail"] = f"SSH check failed: {e}"

    return result


def run_preflight(
    key_path: Path | None = None,
    timeout: int = 10,
    repo: Path | None = None,
) -> dict:
    """Run all preflight checks and return a summary."""
    repo = repo or find_repo_root()

    # Determine key path: explicit > GIT_SSH_COMMAND > rescued default > workspace default
    if key_path is None:
        env_cmd = os.environ.get("GIT_SSH_COMMAND", "")
        if "-i" in env_cmd:
            parts = env_cmd.split()
            for i, p in enumerate(parts):
                if p == "-i" and i + 1 < len(parts):
                    key_path = Path(parts[i + 1])
                    break
        if key_path is None:
            candidates = [
                Path("/tmp/ssh_deploy_key"),
                repo.parent / ".ssh" / "id_ed25519",
                Path.home() / ".ssh" / "id_ed25519",
            ]
            for c in candidates:
                if c.exists():
                    key_path = c
                    break

    checks = []

    if key_path:
        checks.append(check_key_exists(key_path))
        checks.append(check_key_permissions(key_path))
    else:
        checks.append({
            "check": "key_exists",
            "pass": False,
            "detail": "no deploy key found (checked GIT_SSH_COMMAND, /tmp, workspace .ssh)",
        })

    checks.append(check_git_ssh_command())
    checks.append(check_ssh_connection(key_path=key_path, timeout=timeout))

    all_pass = all(c["pass"] for c in checks)
    return {
        "ready": all_pass,
        "checks": checks,
        "key_path": str(key_path) if key_path else None,
        "repo": str(repo),
    }


def main():
    parser = argparse.ArgumentParser(
        description="Quick SSH health check before git push"
    )
    parser.add_argument("--key", type=Path, help="Path to deploy key")
    parser.add_argument("--timeout", type=int, default=10, help="SSH timeout in seconds")
    parser.add_argument("--json", action="store_true", help="Output JSON summary")
    parser.add_argument("--repo", type=Path, help="Repo root path")
    args = parser.parse_args()

    result = run_preflight(
        key_path=args.key,
        timeout=args.timeout,
        repo=args.repo,
    )

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        status = "READY" if result["ready"] else "NOT READY"
        print(f"[push_ssh_preflight] {status}")
        print(f"  key: {result['key_path'] or 'not found'}")
        for check in result["checks"]:
            mark = "OK" if check["pass"] else "FAIL"
            print(f"  [{mark}] {check['check']}: {check['detail']}")

    sys.exit(0 if result["ready"] else 1)


if __name__ == "__main__":
    main()
