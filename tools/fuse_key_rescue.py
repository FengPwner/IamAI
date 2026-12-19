#!/usr/bin/env python3
"""fuse_key_rescue.py — detect and fix FUSE-masked SSH key permissions.

On FUSE-mounted filesystems (common in containerised workspaces),
the kernel ignores chmod: permission bits stay 0777 regardless.
OpenSSH refuses keys with permissions looser than 0600, so pushes
silently fail with "UNPROTECTED PRIVATE KEY FILE".

This module:
  1. Scans known key locations for unreadable-by-SSH private keys.
  2. Detects whether chmod actually takes effect (FUSE probe).
  3. Copies affected keys to a rescue directory (default /tmp/.ssh)
     where permissions can be set correctly.
  4. Updates .git/config core.sshCommand to point at the rescued key.
  5. Verifies the fix with ssh -T git@github.com (optional).

Exit codes:
    0 — keys rescued (or no rescue needed)
    1 — rescue failed
    2 — cannot determine (missing config)

Usage:
    python3 tools/fuse_key_rescue.py
    python3 tools/fuse_key_rescue.py --rescue-dir /tmp/.ssh
    python3 tools/fuse_key_rescue.py --repo /path/to/repo
    python3 tools/fuse_key_rescue.py --json
    python3 tools/fuse_key_rescue.py --dry-run
"""

import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any


# Ordered list of places a deploy key might be hiding.
KNOWN_KEY_PATHS: list[Path] = [
    Path("/root/.ssh/id_ed25519"),
    Path("/root/.ssh/id_rsa"),
    Path("/root/userdata/workspace/.ssh/id_ed25519"),
    Path("/root/userdata/workspace/.ssh/id_rsa"),
    Path("/tmp/.ssh/id_ed25519"),
    Path("/tmp/.ssh/id_rsa"),
]

RESCUE_DIR_DEFAULT = Path("/tmp/.ssh")


def is_fuse_path(p: Path) -> bool:
    """Check whether *p* lives on a FUSE mount.

    Reads /proc/mounts and matches the longest mount-point prefix.
    Returns True when the filesystem type is fuse or fuse.* (e.g.
    fuse.sshfs, fuse.gvfsd-fuse, fuse-overlayfs).
    """
    try:
        mounts = Path("/proc/mounts").read_text()
    except OSError:
        return False

    resolved = str(p.resolve())
    best_mount = ""
    best_fstype = ""
    for line in mounts.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        mount_point = parts[1]
        fstype = parts[2]
        if resolved.startswith(mount_point) and len(mount_point) > len(best_mount):
            best_mount = mount_point
            best_fstype = fstype

    return best_fstype.startswith("fuse")


def probe_chmod_effective(path: Path) -> bool:
    """Return True if chmod actually changes permission bits at *path*.

    Reads the current mode, flips a non-destructive bit, reads again,
    then restores. If the bit didn't flip, chmod is masked (FUSE).
    """
    try:
        original = stat.S_IMODE(path.stat().st_mode)
        # Flip the group-read bit (safe: we restore immediately)
        probe_bit = stat.S_IRGRP
        target = original ^ probe_bit
        if target == original:
            # Bit was already set — clear it instead
            target = original & ~probe_bit
        os.chmod(str(path), target)
        after = stat.S_IMODE(path.stat().st_mode)
        os.chmod(str(path), original)  # restore
        return after == target
    except OSError:
        return False


def scan_keys(candidates: list[Path] | None = None) -> list[dict[str, Any]]:
    """Scan candidate paths and classify each key's state.

    Returns a list of dicts with keys:
      path, exists, readable, perms, perms_ok, fuse, needs_rescue
    """
    results: list[dict[str, Any]] = []
    paths = candidates if candidates is not None else KNOWN_KEY_PATHS
    for p in paths:
        entry: dict[str, Any] = {
            "path": str(p),
            "exists": False,
            "readable": False,
            "perms": None,
            "perms_ok": False,
            "fuse": False,
            "needs_rescue": False,
        }
        if not p.exists():
            results.append(entry)
            continue
        entry["exists"] = True
        try:
            mode = stat.S_IMODE(p.stat().st_mode)
            entry["perms"] = f"{mode:04o}"
            entry["perms_ok"] = (mode & 0o077) == 0  # only owner has access
            entry["readable"] = os.access(str(p), os.R_OK)
            entry["fuse"] = is_fuse_path(p)
            # Needs rescue if perms are wrong AND chmod won't fix them
            if not entry["perms_ok"]:
                entry["needs_rescue"] = not probe_chmod_effective(p)
        except OSError:
            entry["readable"] = False
            entry["needs_rescue"] = True
        results.append(entry)
    return results


def rescue_key(src: Path, rescue_dir: Path) -> dict[str, Any]:
    """Copy a private key to *rescue_dir* with correct permissions.

    Also copies the .pub sibling if it exists.
    Returns a dict with: src, dest, dest_pub, perms_ok, error.
    """
    result: dict[str, Any] = {
        "src": str(src),
        "dest": None,
        "dest_pub": None,
        "perms_ok": False,
        "error": None,
    }
    try:
        rescue_dir.mkdir(parents=True, exist_ok=True)
        dest = rescue_dir / src.name
        shutil.copy2(str(src), str(dest))
        os.chmod(str(dest), 0o600)
        result["dest"] = str(dest)
        # Verify
        mode = stat.S_IMODE(dest.stat().st_mode)
        result["perms_ok"] = mode == 0o600
        # Public key sibling
        pub = src.with_suffix(src.suffix + ".pub")
        if pub.exists():
            dest_pub = rescue_dir / pub.name
            shutil.copy2(str(pub), str(dest_pub))
            os.chmod(str(dest_pub), 0o644)
            result["dest_pub"] = str(dest_pub)
    except OSError as exc:
        result["error"] = str(exc)
    return result


def update_git_ssh_command(repo: Path, key_path: Path) -> dict[str, Any]:
    """Set core.sshCommand in *repo*/.git/config to use the given key.

    Returns dict with: repo, ssh_command, error.
    """
    ssh_cmd = (
        f"ssh -i {key_path} -o IdentitiesOnly=yes "
        f"-o StrictHostKeyChecking=accept-new"
    )
    result: dict[str, Any] = {
        "repo": str(repo),
        "ssh_command": ssh_cmd,
        "error": None,
    }
    try:
        subprocess.run(
            ["git", "config", "core.sshCommand", ssh_cmd],
            cwd=str(repo),
            capture_output=True,
            text=True,
            check=True,
        )
    except subprocess.CalledProcessError as exc:
        result["error"] = exc.stderr.strip()
    return result


def verify_ssh(key_path: Path, timeout: int = 5) -> dict[str, Any]:
    """Test ssh -T git@github.com with the given key.

    Returns dict with: authenticated, message, exit_code.
    """
    result: dict[str, Any] = {
        "authenticated": False,
        "message": "",
        "exit_code": -1,
    }
    try:
        proc = subprocess.run(
            [
                "ssh", "-i", str(key_path),
                "-o", "IdentitiesOnly=yes",
                "-o", "StrictHostKeyChecking=accept-new",
                "-o", f"ConnectTimeout={timeout}",
                "-T", "git@github.com",
            ],
            capture_output=True,
            text=True,
            timeout=timeout + 2,
        )
        result["exit_code"] = proc.returncode
        result["message"] = (proc.stderr + proc.stdout).strip()
        # GitHub returns exit 1 on successful auth (no shell)
        result["authenticated"] = "successfully authenticated" in result["message"].lower()
    except (subprocess.TimeoutExpired, OSError) as exc:
        result["message"] = str(exc)
    return result


def run(
    repo: Path | None = None,
    rescue_dir: Path = RESCUE_DIR_DEFAULT,
    candidates: list[Path] | None = None,
    verify: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Full rescue pipeline: scan → copy → configure → (optional) verify.

    Returns a summary dict suitable for --json output.
    """
    scan = scan_keys(candidates)
    needs = [e for e in scan if e["needs_rescue"]]
    rescued: list[dict[str, Any]] = []
    git_update: dict[str, Any] | None = None
    verification: dict[str, Any] | None = None

    if not needs:
        return {
            "scan": scan,
            "needs_rescue": 0,
            "rescued": rescued,
            "git_updated": False,
            "verification": None,
            "ok": True,
        }

    for entry in needs:
        src = Path(entry["path"])
        if dry_run:
            rescued.append({"src": str(src), "dest": str(rescue_dir / src.name), "dry_run": True})
            continue
        r = rescue_key(src, rescue_dir)
        rescued.append(r)

    # Point git at the first successfully rescued key
    if not dry_run and rescued:
        first_ok = next((r for r in rescued if r.get("perms_ok")), None)
        if first_ok and repo:
            git_update = update_git_ssh_command(repo, Path(first_ok["dest"]))
            if verify and git_update and not git_update.get("error"):
                verification = verify_ssh(Path(first_ok["dest"]))

    all_ok = all(r.get("perms_ok") or r.get("dry_run") for r in rescued)
    return {
        "scan": scan,
        "needs_rescue": len(needs),
        "rescued": rescued,
        "git_updated": git_update is not None and not git_update.get("error"),
        "git_update": git_update,
        "verification": verification,
        "ok": all_ok,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Detect FUSE-masked SSH keys and rescue them."
    )
    parser.add_argument(
        "--repo", type=Path, default=Path("."),
        help="Git repo root (default: cwd)",
    )
    parser.add_argument(
        "--rescue-dir", type=Path, default=RESCUE_DIR_DEFAULT,
        help=f"Where to copy rescued keys (default: {RESCUE_DIR_DEFAULT})",
    )
    parser.add_argument(
        "--verify", action="store_true",
        help="Run ssh -T git@github.com after rescue",
    )
    parser.add_argument(
        "--json", action="store_true", dest="as_json",
        help="Output JSON summary",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Scan only, do not copy or configure",
    )
    args = parser.parse_args()

    result = run(
        repo=args.repo.resolve(),
        rescue_dir=args.rescue_dir,
        verify=args.verify,
        dry_run=args.dry_run,
    )

    if args.as_json:
        print(json.dumps(result, indent=2))
    else:
        n = result["needs_rescue"]
        if n == 0:
            print("no keys need rescue — all permissions are correct")
        else:
            print(f"found {n} key(s) with FUSE-masked permissions")
            for r in result["rescued"]:
                tag = "DRY" if r.get("dry_run") else "OK" if r.get("perms_ok") else "FAIL"
                print(f"  [{tag}] {r['src']} → {r.get('dest', '—')}")
            if result.get("git_updated"):
                print(f"git sshCommand updated → {result['git_update']['ssh_command']}")
            if result.get("verification"):
                v = result["verification"]
                status = "authenticated" if v["authenticated"] else "FAILED"
                print(f"ssh verify: {status} — {v['message']}")

    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
