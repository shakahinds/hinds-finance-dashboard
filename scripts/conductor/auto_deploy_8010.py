#!/usr/bin/env python3
"""Owner-side zero-touch post-merge auto-deployer for live :8010 dashboard.

IMPORTANT: Run ONLY under the live dashboard macOS account (e.g. `candacehinds`)
via LaunchAgent on the Mac Mini—NEVER under `shakahinds-bot` or any Antigravity
agent session.

When a new commit lands on `origin/main`:
  1. Verifies ~/hinds-finance-dashboard is on `main` with a clean working tree.
  2. Creates an atomic SQLite backup (`sqlite3.Connection.backup()`) in
     `data/backups/pre-deploy-<UTC-ts>-<old-sha>.db` (retaining last 20).
  3. Runs `git pull --ff-only origin main`.
  4. If `requirements.txt` changed, installs updated packages into `.venv`.
  5. Restarts the live :8010 LaunchAgent (`com.hinds.financedashboard`).
  6. Probes http://127.0.0.1:8010/ (auth-exempt GET returning HTTP 200).
  7. If health check fails, automatically rolls back git to <old-sha>, restarts
     the server, and exits non-zero so launchd logs the alert.
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

LIVE_REPO = Path(os.environ.get("HINDS_LIVE_REPO", str(Path.home() / "hinds-finance-dashboard")))
HEALTH_URL = os.environ.get("HINDS_HEALTH_URL", "http://127.0.0.1:8010/")
LAUNCHD_LABEL = os.environ.get("HINDS_SERVER_LAUNCHD_LABEL", "com.hinds.financedashboard")
BACKUP_KEEP = int(os.environ.get("HINDS_BACKUP_KEEP", "20"))
HEALTH_RETRIES = int(os.environ.get("HINDS_HEALTH_RETRIES", "15"))
HEALTH_DELAY_SEC = float(os.environ.get("HINDS_HEALTH_DELAY_SEC", "1.0"))


def run_cmd(cmd: list[str], cwd: Path, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)


def atomic_sqlite_backup(
    db_path: Path, backup_dir: Path, tag: str, keep: int = BACKUP_KEEP
) -> Path | None:
    """Create a hot atomic backup of finance.db and prune older pre-deploy backups."""
    if not db_path.is_file():
        return None
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = backup_dir / f"pre-deploy-{ts}-{tag}.db"
    src_conn = sqlite3.connect(str(db_path))
    dst_conn = sqlite3.connect(str(dest))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    # Retain only the newest `keep` pre-deploy backups
    existing = sorted(backup_dir.glob("pre-deploy-*.db"), key=lambda p: p.name, reverse=True)
    for old in existing[keep:]:
        old.unlink(missing_ok=True)
    return dest


def check_health(
    url: str = HEALTH_URL, retries: int = HEALTH_RETRIES, delay: float = HEALTH_DELAY_SEC
) -> bool:
    for _ in range(max(1, retries)):
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                if 200 <= resp.status < 400:
                    return True
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(delay)
    return False


def restart_server(label: str = LAUNCHD_LABEL, dry_run: bool = False) -> None:
    uid = os.getuid()
    cmd = ["launchctl", "kickstart", "-k", f"gui/{uid}/{label}"]
    if dry_run:
        print(f"[dry-run] WOULD RUN: {' '.join(cmd)}")
        return
    proc = run_cmd(cmd, cwd=LIVE_REPO, timeout=30)
    if proc.returncode != 0:
        raise RuntimeError(f"launchctl kickstart failed: {proc.stderr.strip()}")


def deploy_once(repo: Path = LIVE_REPO, dry_run: bool = False) -> int:
    # 1. Confirm branch is main and working tree is clean
    branch = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo).stdout.strip()
    if branch != "main":
        print(f"[skip] Live repo is on '{branch}', not 'main'", file=sys.stderr)
        return 0
    dirty = run_cmd(["git", "status", "--porcelain"], cwd=repo).stdout.strip()
    if dirty:
        print(
            f"[skip] Live repo has uncommitted changes; refusing auto-deploy:\n{dirty}",
            file=sys.stderr,
        )
        return 0

    # 2. Fetch and compare HEAD vs origin/main
    fproc = run_cmd(["git", "fetch", "origin", "main"], cwd=repo, timeout=60)
    if fproc.returncode != 0:
        print(f"[error] git fetch failed: {fproc.stderr.strip()}", file=sys.stderr)
        return 1

    old_sha = run_cmd(["git", "rev-parse", "HEAD"], cwd=repo).stdout.strip()
    new_sha = run_cmd(["git", "rev-parse", "origin/main"], cwd=repo).stdout.strip()
    if old_sha == new_sha:
        return 0

    changed_files = run_cmd(
        ["git", "diff", "--name-only", old_sha, new_sha], cwd=repo
    ).stdout.splitlines()
    print(
        f"[deploy] New main commit detected: {old_sha[:8]} -> {new_sha[:8]} ({len(changed_files)} files)"
    )

    if dry_run:
        print(
            f"[dry-run] WOULD backup data/finance.db, fast-forward to {new_sha[:8]}, restart {LAUNCHD_LABEL}"
        )
        return 0

    # 3. Atomic SQLite backup before touching anything
    backup_file = atomic_sqlite_backup(
        repo / "data" / "finance.db", repo / "data" / "backups", old_sha[:8]
    )
    if backup_file:
        print(f"[deploy] Created atomic DB backup: {backup_file}")

    # 4. Fast-forward pull
    pproc = run_cmd(["git", "pull", "--ff-only", "origin", "main"], cwd=repo, timeout=60)
    if pproc.returncode != 0:
        print(f"[error] git pull --ff-only failed: {pproc.stderr.strip()}", file=sys.stderr)
        return 1

    # 5. Update runtime deps if requirements.txt changed
    if "requirements.txt" in changed_files:
        pip = repo / ".venv" / "bin" / "pip"
        if pip.exists():
            print("[deploy] requirements.txt changed; updating .venv")
            iproc = run_cmd(
                [str(pip), "install", "-q", "-r", "requirements.txt"], cwd=repo, timeout=180
            )
            if iproc.returncode != 0:
                print(
                    f"[error] pip install failed; rolling back: {iproc.stderr.strip()}",
                    file=sys.stderr,
                )
                run_cmd(["git", "reset", "--hard", old_sha], cwd=repo)
                return 1

    # 6. Restart server & health check with automatic rollback
    restart_server(LAUNCHD_LABEL, dry_run=False)
    if check_health():
        print(f"[deploy] Health check PASSED on {HEALTH_URL} at {new_sha[:8]}")
        return 0

    print(
        f"[rollback] Health check FAILED on {HEALTH_URL}; rolling back to {old_sha[:8]}!",
        file=sys.stderr,
    )
    run_cmd(["git", "reset", "--hard", old_sha], cwd=repo)
    restart_server(LAUNCHD_LABEL, dry_run=False)
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Owner-side post-merge auto-deployer for :8010")
    parser.add_argument("--repo", default=str(LIVE_REPO), help="Path to live checkout")
    parser.add_argument(
        "--dry-run", action="store_true", help="Inspect without pulling or restarting"
    )
    args = parser.parse_args()
    return deploy_once(repo=Path(args.repo).expanduser().resolve(), dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
