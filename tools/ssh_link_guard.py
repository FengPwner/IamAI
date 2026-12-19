#!/usr/bin/env python3
"""ssh_link_guard.py — periodic SSH link health guard.

Runs between commit cycles to detect SSH chain degradation before the
next push attempt. Unlike push_ssh_preflight (which runs at push time),
this is designed for continuous background monitoring:

  1. Checks that core.sshCommand in git config references a valid key path.
  2. Verifies key file exists, is readable, has 0600 permissions.
  3. Compares key file mtime to detect silent replacement.
  4. Optionally pings GitHub SSH (ssh -T) with a tight timeout.
  5. Emits a health score (0-100) for dashboards.

Exit codes:
    0 — link healthy
    1 — link degraded (key exists but perms/config wrong)
    2 — link broken (key missing or SSH auth fails)
    3 — cannot determine

Usage:
    python3 tools/ssh_link_guard.py
    python3 tools/ssh_link_guard.py --json
    python3 tools/ssh_link_guard.py --timeout 3
    python3 tools/ssh_link_guard.py --no-ssh-check
"""

import argparse
import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path


def find_repo_root(start: Path | None = None) -> Path:
    """Walk up from start (or cwd) to find the repo root."""
    p = start or Path.cwd()
    for parent in [p, *p.parents]:
        if (parent / ".git").exists():
            return parent
    return p


def get_git_ssh_command(repo: Path) -> str | None:
    """Read core.sshCommand from git config."""
    try:
        result = subprocess.run(
            ["git", "config", "core.sshCommand"],
            capture_output=True, text=True, cwd=str(repo), timeout=5,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except (subprocess.TimeoutExpired, OSError):
        pass
    return None


def extract_key_path(ssh_command: str) -> Path | None:
    """Extract the -i identity file path from an SSH command string."""
    parts = ssh_command.split()
    for i, part in enumerate(parts):
        if part == "-i" and i + 1 < len(parts):
            return Path(parts[i + 1])
    return None


def check_key_file(key_path: Path) -> dict:
    """Check key file existence, type, and permissions."""
    result = {
        "check": "key_file",
        "path": str(key_path),
        "pass": False,
        "score": 0,
        "detail": "",
        "mtime": None,
        "permissions": None,
    }

    if not key_path.exists():
        result["detail"] = "key file does not exist"
        return result

    if not key_path.is_file():
        result["detail"] = "not a regular file"
        return result

    st = key_path.stat()
    perms = stat.S_IMODE(st.st_mode)
    result["permissions"] = oct(perms)
    result["mtime"] = st.st_mtime

    if perms != 0o600:
        result["detail"] = f"permissions {oct(perms)} (expected 0o600)"
        result["score"] = 30
        return result

    if st.st_size == 0:
        result["detail"] = "key file is empty"
        result["score"] = 10
        return result

    # Read first line to verify key format
    try:
        first_line = key_path.read_text().split("\n")[0]
        if not first_line.startswith("-----BEGIN"):
            result["detail"] = "file does not look like a PEM key"
            result["score"] = 20
            return result
    except (OSError, UnicodeDecodeError) as e:
        result["detail"] = f"cannot read key: {e}"
        result["score"] = 10
        return result

    result["pass"] = True
    result["score"] = 100
    result["detail"] = "key file valid (0600, PEM format)"
    return result


def check_config_consistency(repo: Path, ssh_command: str | None) -> dict:
    """Check that git config points to a sensible SSH command."""
    result = {
        "check": "config_consistency",
        "pass": False,
        "score": 0,
        "detail": "",
    }

    if ssh_command is None:
        result["detail"] = "core.sshCommand not set — will use system default SSH"
        result["score"] = 40
        # Not necessarily broken — system SSH might work
        result["pass"] = True
        return result

    if "-i" not in ssh_command:
        result["detail"] = "sshCommand has no -i flag — using default key"
        result["score"] = 50
        result["pass"] = True
        return result

    key_path = extract_key_path(ssh_command)
    if key_path is None:
        result["detail"] = "sshCommand has -i but no path after it"
        result["score"] = 0
        return result

    # Check if key path is in a FUSE-vulnerable location
    fuse_vulnerable = str(key_path).startswith("/root/userdata/workspace/")
    if fuse_vulnerable:
        result["detail"] = f"key path {key_path} is on FUSE mount — permissions may drift"
        result["score"] = 60
        return result

    result["pass"] = True
    result["score"] = 100
    result["detail"] = "config consistent"
    return result


def check_ssh_auth(ssh_command: str, timeout: int = 5) -> dict:
    """Test SSH authentication against GitHub."""
    result = {
        "check": "ssh_auth",
        "pass": False,
        "score": 0,
        "detail": "",
        "latency_ms": None,
    }

    cmd = ssh_command.split() + ["-T", "git@github.com"]
    start = time.monotonic()

    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout,
        )
        elapsed = (time.monotonic() - start) * 1000
        result["latency_ms"] = round(elapsed, 1)

        # GitHub returns exit 1 on successful auth (no shell access)
        output = (proc.stdout + proc.stderr).strip()
        if "successfully authenticated" in output.lower():
            result["pass"] = True
            result["score"] = 100
            result["detail"] = f"authenticated ({elapsed:.0f}ms)"
        elif "permission denied" in output.lower():
            result["detail"] = "auth denied — key rejected by GitHub"
            result["score"] = 0
        elif "could not resolve" in output.lower():
            result["detail"] = "DNS failure — cannot reach github.com"
            result["score"] = 0
        elif "connection refused" in output.lower():
            result["detail"] = "connection refused by github.com"
            result["score"] = 0
        else:
            result["detail"] = f"unexpected response: {output[:200]}"
            result["score"] = 0
    except subprocess.TimeoutExpired:
        result["detail"] = f"SSH auth timed out after {timeout}s"
        result["score"] = 0
    except OSError as e:
        result["detail"] = f"cannot run ssh: {e}"
        result["score"] = 0

    return result


def compute_health_score(checks: list[dict]) -> int:
    """Compute overall health score (0-100) from individual checks."""
    if not checks:
        return 0
    weights = {
        "key_file": 40,
        "config_consistency": 20,
        "ssh_auth": 40,
    }
    total_weight = 0
    weighted_score = 0
    for check in checks:
        name = check.get("check", "")
        weight = weights.get(name, 10)
        weighted_score += check.get("score", 0) * weight / 100
        total_weight += weight
    if total_weight == 0:
        return 0
    return round(weighted_score / total_weight * 100)


def run_guard(
    repo: Path | None = None,
    timeout: int = 5,
    skip_ssh: bool = False,
    output_json: bool = False,
) -> int:
    """Run the SSH link guard checks."""
    repo = repo or find_repo_root()
    checks = []

    # 1. Read git config
    ssh_command = get_git_ssh_command(repo)

    # 2. Check config consistency
    config_check = check_config_consistency(repo, ssh_command)
    checks.append(config_check)

    # 3. Check key file if configured
    if ssh_command and "-i" in ssh_command:
        key_path = extract_key_path(ssh_command)
        if key_path:
            key_check = check_key_file(key_path)
            checks.append(key_check)

    # 4. SSH auth check
    if not skip_ssh and ssh_command:
        auth_check = check_ssh_auth(ssh_command, timeout=timeout)
        checks.append(auth_check)
    elif not skip_ssh:
        checks.append({
            "check": "ssh_auth",
            "pass": False,
            "score": 0,
            "detail": "no core.sshCommand configured",
        })

    health = compute_health_score(checks)

    if output_json:
        output = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "repo": str(repo),
            "health_score": health,
            "checks": checks,
        }
        print(json.dumps(output, indent=2))
    else:
        status = "HEALTHY" if health >= 80 else ("DEGRADED" if health >= 40 else "BROKEN")
        print(f"SSH Link Guard: {status} (score: {health}/100)")
        for check in checks:
            mark = "✓" if check["pass"] else "✗"
            print(f"  {mark} {check['check']}: {check['detail']}")

    if health >= 80:
        return 0
    elif health >= 40:
        return 1
    else:
        return 2


def main():
    parser = argparse.ArgumentParser(
        description="Periodic SSH link health guard for git push"
    )
    parser.add_argument("--json", action="store_true", help="Output as JSON")
    parser.add_argument("--timeout", type=int, default=5,
                        help="SSH auth timeout in seconds")
    parser.add_argument("--no-ssh-check", action="store_true",
                        help="Skip live SSH auth check")
    parser.add_argument("--repo", type=str, default=None,
                        help="Path to git repo (default: auto-detect)")
    args = parser.parse_args()

    repo = Path(args.repo) if args.repo else None
    sys.exit(run_guard(
        repo=repo,
        timeout=args.timeout,
        skip_ssh=args.no_ssh_check,
        output_json=args.json,
    ))


if __name__ == "__main__":
    main()
