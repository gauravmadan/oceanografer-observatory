#!/usr/bin/env python3
"""Daily Oceanografer update and GitHub Pages deployment (install beside update.py)."""
import argparse
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys

from common import ROOT, STATE, atomic
from settings import config
from sync_site import deploy
from publication_safety import protect_series, retain_maps

LABEL = "local.oceanografer.daily-publish"
BRANCH = "main"
ORIGINS = {
    "https://github.com/gauravmadan/gauravmadan.github.io.git",
    "https://github.com/gauravmadan/gauravmadan.github.io",
    "git@github.com:gauravmadan/gauravmadan.github.io.git",
    "ssh://git@github.com/gauravmadan/gauravmadan.github.io.git",
}
DEFAULT_REPO = Path.home() / "Developer/oceanografer-pages"
SNAP = ROOT / "observatory/data/snapshot.json"
ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0")
ENV.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes")

def log(msg):
    print(f"[{dt.datetime.now().astimezone().isoformat(timespec='seconds')}] {msg}", flush=True)

def run(cmd, cwd, capture=False, check=True, timeout=None):
    return subprocess.run(
        [str(c) for c in cmd], cwd=cwd, env=ENV,
        stdin=subprocess.DEVNULL, text=True, check=check,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None, timeout=timeout,
    )

def git(repo, *args, capture=False, check=True):
    return run(["git", "-C", repo, *args], repo, capture, check, timeout=600)

def value(repo, *args):
    return git(repo, *args, capture=True).stdout.strip()

def managed(path):
    return path in {
        "observatory/index.html", "observatory/style.css",
        "observatory/app.js", "observatory/data/snapshot.json",
        "observatory/.oceanografer-observatory",
    } or bool(re.fullmatch(r"observatory/maps/[A-Za-z0-9_-]+\.png", path))

def snapshot(path, require_series=True):
    obj = json.loads(path.read_text())
    if obj.get("schema") != 1 or not obj.get("generated"):
        raise ValueError(f"Not a valid published snapshot: {path}")
    if require_series and not obj.get("series"):
        raise ValueError("Refusing to deploy an empty observations snapshot")
    return obj

def manifest_assets(obj):
    paths = set()
    for item in obj.get("maps", []) + obj.get("figures", []):
        name = "observatory/" + item["file"]
        if not re.fullmatch(r"observatory/maps/[A-Za-z0-9_-]+\.png", name):
            raise ValueError("Invalid public manifest asset")
        paths.add(name)
    return paths

def check_repo(repo):
    if not repo.is_dir() or repo.is_symlink():
        raise ValueError(f"Clone the website into {repo} first")
    if Path(value(repo, "rev-parse", "--show-toplevel")).resolve() != repo:
        raise ValueError("Expected the root of a dedicated website checkout")
    if (value(repo, "remote", "get-url", "origin") not in ORIGINS
            or value(repo, "remote", "get-url", "--push", "origin") not in ORIGINS):
        raise ValueError("Origin is not the expected Oceanografer GitHub repository")
    if value(repo, "branch", "--show-current") != BRANCH:
        raise ValueError("Website checkout must be on main")
    if value(repo, "status", "--porcelain", "--untracked-files=all"):
        raise ValueError("Website checkout has uncommitted files; inspect git status before proceeding")
    marker = repo / "observatory/.oceanografer-observatory"
    if not marker.is_file():
        raise ValueError("Managed observatory marker is missing; perform and verify initial sync manually")

def preflight(repo, cfg):
    check_repo(repo)
    if not cfg["enabled"]:
        raise ValueError("No enabled source jobs in config.json")
    if "rapid" not in cfg["approved_providers"]:
        raise ValueError("Add rapid to approved_providers in config.json")
    log("Enabled jobs: " + ", ".join(cfg["enabled"]))
    log("Approved providers: " + ", ".join(cfg["approved_providers"]))

def refresh_repo(repo):
    git(repo, "fetch", "origin", BRANCH)
    git(repo, "merge", "--ff-only", f"origin/{BRANCH}")
    # A failed transmission may leave an earlier daily commit pending.
    changed = value(repo, "log", "--format=", "--name-only", f"origin/{BRANCH}..HEAD").splitlines()
    if any(p and not managed(p) for p in changed):
        raise ValueError("Unpushed changes outside the managed observatory; refusing to push")

def daily(repo, publish_only=False):
    cfg = config(ROOT / "config.json")
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "daily-publish.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("Another daily deployment is running; skipped.")
            return 0
        preflight(repo, cfg)
        refresh_repo(repo)
        old = snapshot(repo / "observatory/data/snapshot.json", require_series=False)
        previous_bytes = SNAP.read_bytes() if SNAP.is_file() else None
        if publish_only:
            result = run([sys.executable, ROOT / "publish.py"], ROOT)
        else:
            result = run([sys.executable, ROOT / "update.py"], ROOT, check=False)
        if not SNAP.is_file() or SNAP.read_bytes() == previous_bytes:
            raise RuntimeError("Updater did not produce a new snapshot; no deployment")
        fresh = snapshot(SNAP)
        protect_series(old, fresh)
        fresh_ids = {x['id'] for x in fresh['series']}
        if not any(k.startswith('rapid_amoc_') for k in fresh_ids):
            raise ValueError('RAPID data missing; refusing deployment')
        retained=retain_maps(old,fresh,repo/'observatory',ROOT/'observatory',set(cfg['approved_providers']))
        if retained:
            log('Retaining last valid maps: '+', '.join(retained))
            atomic(SNAP,json.dumps(fresh,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode())
        old_assets, new_assets = manifest_assets(old), manifest_assets(fresh)
        check_repo(repo)
        deploy(repo)
        # Remove only previously manifest-listed images that now have a replacement.
        # Unrelated files and historical, unreferenced files are untouched.
        for p in sorted(old_assets - new_assets):
            target = repo / p
            if target.is_file() and not target.is_symlink():
                target.unlink()
        files = sorted({
            "observatory/index.html", "observatory/style.css",
            "observatory/app.js", "observatory/data/snapshot.json",
            "observatory/.oceanografer-observatory",
        } | new_assets | {p for p in old_assets - new_assets
                          if value(repo, "ls-files", "--", p)})
        git(repo, "add", "-A", "--", *files)
        staged = value(repo, "diff", "--cached", "--name-only").splitlines()
        if any(not managed(p) for p in staged):
            raise ValueError("Unexpected staged file; refusing to commit")
        if staged:
            git(repo, "commit", "-m", "Observatory update " + dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
        else:
            log("No changed public files.")
        git(repo, "push", "origin", "HEAD:refs/heads/main")
        log("Git push complete. Check https://oceanografer.com/observatory/ after Pages deploys.")
        if result.returncode:
            log("Some source jobs reported failures; published the fresh validated snapshot with retained cached data. Check update log.")
        return result.returncode

def agent(repo, hour, minute, remove=False):
    if sys.platform != "darwin":
        raise ValueError("LaunchAgent installation requires macOS")
    domain = f"gui/{os.getuid()}"
    target = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
    if remove:
        subprocess.run(["launchctl", "bootout", domain + "/" + LABEL], capture_output=True)
        target.unlink(missing_ok=True)
        log("Daily publisher removed.")
        return
    preflight(repo, config(ROOT / "config.json"))
    logs = STATE / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    spec = {
        "Label": LABEL,
        "ProgramArguments": ["/usr/bin/caffeinate", "-i", str(ROOT / ".venv/bin/python"), str(Path(__file__).resolve()), "--repo", str(repo)],
        "WorkingDirectory": str(ROOT),
        "StartCalendarInterval": {"Hour": hour, "Minute": minute},
        "StandardOutPath": str(logs / "daily-publish.log"),
        "StandardErrorPath": str(logs / "daily-publish-error.log"),
        "EnvironmentVariables": {
            "HOME": str(Path.home()), "OBSERVATORY_STATE": str(STATE),
            "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
        },
        "Umask": 63,
    }
    temp = target.with_suffix(".tmp")
    temp.write_bytes(plistlib.dumps(spec))
    temp.chmod(0o600)
    subprocess.run(["plutil", "-lint", str(temp)], check=True)
    subprocess.run(["launchctl", "bootout", domain + "/" + LABEL], capture_output=True)
    temp.replace(target)
    subprocess.run(["launchctl", "bootstrap", domain, str(target)], check=True)
    log(f"Installed daily publisher for {hour:02d}:{minute:02d} Mac local time.")

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", type=Path, default=DEFAULT_REPO)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--publish-only", action="store_true")
    g.add_argument("--install", action="store_true")
    g.add_argument("--remove", action="store_true")
    p.add_argument("--hour", type=int, default=6, choices=range(24))
    p.add_argument("--minute", type=int, default=0, choices=range(60))
    a = p.parse_args()
    repo = a.repo.expanduser().resolve()
    if a.install or a.remove:
        agent(repo, a.hour, a.minute, a.remove)
        return 0
    return daily(repo, a.publish_only)

if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as e:
        log("FAILED: " + str(e))
        sys.exit(1)
