#!/usr/bin/python3
"""Preserve local project metadata across account switches. Never write history DBs."""
import argparse
import base64
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import time

SCOPE = "electron-account-renderer-state-v1"
KEYS = ("local-projects", "project-order",
        "app-server-project-id-by-legacy-project-id-by-host",
        "thread-project-assignments", "thread-project-membership-host-ids")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def profile_name(name):
    require(bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name)), "invalid profile name")
    return name


def identity(raw):
    data = json.loads(raw)
    tokens = data.get("tokens") or {}
    token = tokens.get("id_token") or data.get("id_token") or ""
    segment = token.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))
    auth = claims.get("https://api.openai.com/auth") or {}
    user = auth.get("chatgpt_user_id") or auth.get("user_id")
    account = tokens.get("account_id") or auth.get("chatgpt_account_id")
    require(isinstance(user, str) and bool(user) and isinstance(account, str) and bool(account),
            "credentials do not contain a supported ChatGPT identity")
    return hashlib.sha256(json.dumps([user, account], separators=(",", ":")).encode()).hexdigest()


MAIN_APP = re.compile(r"/Contents/MacOS/(ChatGPT|Codex)( |$)")
AGENT = re.compile(r"(/Contents/Resources/codex|CodexCLI\.app/Contents/MacOS/codex|/extensions/openai\.chatgpt-[^ ]*/codex)( |$)")


def processes():
    """{pid: (ppid, args, environment-and-args)} for the current user's processes."""
    rows = {}
    for line in subprocess.check_output(["/bin/ps", "-axww", "-o", "pid=,ppid=,args="], text=True).splitlines():
        f = line.split(None, 2)
        if len(f) == 3 and f[0].isdigit() and f[1].isdigit():
            rows[int(f[0])] = (int(f[1]), f[2], "")
    for line in subprocess.check_output(["/bin/ps", "-E", "-xww", "-o", "pid=,command="], text=True).splitlines():
        pid, _, command = line.strip().partition(" ")
        if pid.isdigit() and int(pid) in rows:
            rows[int(pid)] = rows[int(pid)][:2] + (command,)
    return rows


def writers(rows, home):
    """Pids of the main Codex app and of agents using this CODEX_HOME.

    A second copy (started with --user-data-dir and its own CODEX_HOME) and the
    agents it starts, including the switcher's own limit checks, use other data
    and are not writers here.
    """
    other = {pid for pid, (_, args, _) in rows.items()
             if MAIN_APP.search(args) and "--user-data-dir" in args and "--type=" not in args}
    found = []
    for pid, (ppid, args, environment) in rows.items():
        if "--type=" in args:
            continue
        if MAIN_APP.search(args) and not AGENT.search(args):
            if "--user-data-dir" not in args:
                found.append(pid)
            continue
        if not AGENT.search(args):
            continue
        marker = " CODEX_HOME="
        if marker in environment:
            value = environment.split(marker, 1)[1]
            if not (value == str(home) or value.startswith(str(home) + " ")):
                continue
        p, seen = ppid, set()
        while p > 1 and p in rows and p not in seen and p not in other:
            seen.add(p)
            p = rows[p][0]
        if p in other:
            continue
        found.append(pid)
    return found


def stopped(home=Path("~/.codex")):
    # No signals, AppleScript, or app control. Refuse state writes while a writer lives.
    require(not writers(processes(), Path(home).expanduser()),
            "Codex or its app-server is running. Quit Codex before repairing local project state.")


def scope_state(data, live_owner):
    require(not any(k.startswith("electron-account-renderer-state-v") and k != SCOPE for k in data),
            "unknown account state version; no files changed")
    state = data.get(SCOPE)
    if state is None:
        return None  # Older Codex builds use one shared local project view.
    require(isinstance(state, dict) and set(state) == {"owner", "inactive"}, "unsupported account state")
    require(state["owner"] == live_owner, "live credentials and active project-state owner differ")
    require(isinstance(state["inactive"], dict), "invalid inactive account state")
    for owner, slot in state["inactive"].items():
        require(isinstance(owner, str) and isinstance(slot, dict)
                and set(slot) == {"atoms", "globals"}
                and isinstance(slot["atoms"], dict) and isinstance(slot["globals"], dict),
                "unsupported inactive account state")
    return state


def merge_entry(target, key, value, context):
    if key in target:
        require(target[key] == value, "conflicting local metadata: " + context)
    else:
        target[key] = copy.deepcopy(value)


def merge_local(target, source, home):
    """Add local definitions and membership only. Never copy renderer atoms or cloud backing."""
    result = copy.deepcopy(target)
    projects = source.get(KEYS[0], {})
    require(isinstance(projects, dict), "invalid local projects")
    merged = copy.deepcopy(result.get(KEYS[0], {}))
    require(isinstance(merged, dict), "invalid target projects")
    for key, project in projects.items():
        require(isinstance(project, dict) and project.get("id") == key, "invalid project identity")
        roots = project.get("rootPaths")
        require(isinstance(project.get("name"), str) and isinstance(roots, list)
                and roots and all(isinstance(p, str) and os.path.isabs(p) for p in roots),
                "invalid local project roots")
        local = {k: copy.deepcopy(project[k]) for k in ("id", "name", "rootPaths", "createdAt", "updatedAt")
                 if k in project}
        if key in merged:
            require(isinstance(merged[key], dict), "invalid target project")
            for field, value in local.items():
                require(merged[key].get(field) == value, "conflicting local project: " + key)
        else:
            merged[key] = local
    if projects:
        result[KEYS[0]] = merged
        order = result.get(KEYS[1], [])
        require(isinstance(order, list), "invalid project order")
        result[KEYS[1]] = list(dict.fromkeys(order + [p for p in source.get(KEYS[1], projects) if p in projects]))
    host = "local:" + str(home)
    mappings = source.get(KEYS[2], {})
    require(isinstance(mappings, dict), "invalid server project mapping")
    require(not projects or not mappings or host in mappings,
            "project metadata belongs to a different Codex home")
    if host in mappings:
        result.setdefault(KEYS[2], {}).setdefault(host, {})
        for key, value in mappings[host].items():
            merge_entry(result[KEYS[2]][host], key, value, "server project ID")
    assignments = source.get(KEYS[3], {})
    require(isinstance(assignments, dict), "invalid chat project membership")
    for key, value in assignments.items():
        if isinstance(value, dict) and value.get("projectKind") == "local":
            require(value.get("projectId") in projects, "chat refers to an unknown local project")
            merge_entry(result.setdefault(KEYS[3], {}), key, value, "chat project assignment")
    hosts = source.get(KEYS[4], {})
    require(isinstance(hosts, dict), "invalid membership hosts")
    for key, value in hosts.items():
        if value == "local":
            merge_entry(result.setdefault(KEYS[4], {}), key, value, "chat membership host")
    return result


def validate_database(globals_, home):
    projects = globals_.get(KEYS[0], {})
    mapping = globals_.get(KEYS[2], {}).get("local:" + str(home), {})
    if not mapping:
        return
    databases = sorted(home.glob("state_*.sqlite"), key=lambda p: int(p.stem.split("_")[-1]))
    require(bool(databases), "project database is missing")
    with sqlite3.connect(databases[-1].as_uri() + "?mode=ro", uri=True) as db:
        for key, project in projects.items():
            require(key in mapping, "local project has no server ID mapping")
            row = db.execute("select name from projects where id=?", (mapping[key],)).fetchone()
            roots = [r[0] for r in db.execute(
                "select path from project_roots where project_id=? order by position", (mapping[key],))]
            require(row and row[0] == project["name"] and roots == project["rootPaths"],
                    "local project differs from database; no files changed")


def plan(data, home, live_owner, target_owner, source_owner=None):
    state = scope_state(data, live_owner)
    if state is None:
        require(source_owner is None, "this Codex build has no inactive project state to restore")
        return copy.deepcopy(data), {"stateFormat": "legacy", "projects": len(data.get(KEYS[0], {}))}
    result = copy.deepcopy(data)
    if source_owner is not None:
        require(source_owner != live_owner and source_owner in state["inactive"],
                "source account has no inactive project state")
        source = state["inactive"][source_owner]["globals"]
        require(bool(source.get(KEYS[0])), "source account has no local projects")
        merged = merge_local(data, source, home)
        for key in KEYS:
            if key in merged:
                result[key] = merged[key]
        validate_database(result, home)
        destination = result
    elif target_owner == live_owner:
        destination = result
    else:
        slot = result[SCOPE]["inactive"].setdefault(target_owner, {"atoms": {}, "globals": {}})
        slot["globals"] = merge_local(slot["globals"], data, home)
        validate_database(slot["globals"], home)
        destination = slot["globals"]
    return result, {"stateFormat": SCOPE, "projects": len(destination.get(KEYS[0], {})),
                    "chatLinks": len(destination.get(KEYS[3], {})), "changed": result != data}


def atomic_write(path, raw):
    fd, temporary = tempfile.mkstemp(prefix=".account-switch-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def transaction(changes, backup_root, guard=stopped):
    before = {p: p.read_bytes() if p.exists() else None for p in changes}
    backup_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=backup_root))
    entries = []
    for index, (p, raw) in enumerate(before.items()):
        name = str(index) + "-" + p.name
        if raw is not None:
            atomic_write(folder / name, raw)
        entries.append({"path": str(p), "backup": name if raw is not None else None,
                        "sha256": hashlib.sha256(raw).hexdigest() if raw is not None else None})
    atomic_write(folder / "manifest.json", json.dumps(entries, indent=2).encode())
    written = []
    try:
        for p, raw in changes.items():
            guard()
            require((p.read_bytes() if p.exists() else None) == before[p],
                    "a file changed during the switch; aborting")
            written.append(p)
            atomic_write(p, raw)
    except BaseException:
        for p in reversed(written):
            current = p.read_bytes() if p.exists() else None
            if current == before[p]:
                continue
            require(current == changes[p], "concurrent write detected; retained backups at " + str(folder))
            if before[p] is None:
                p.unlink()
            else:
                atomic_write(p, before[p])
        raise
    return str(folder)


def run(args):
    home, store = args.home.expanduser().resolve(), args.store.expanduser().resolve()
    state_file = home / ".codex-global-state.json"
    state_raw = state_file.read_bytes() if state_file.exists() else b"{}"
    data = json.loads(state_raw)
    live_raw = (home / "auth.json").read_bytes()
    live_owner = identity(live_raw)
    name = profile_name(args.profile)
    saved_file = store / name / "auth.json"
    require(saved_file.resolve().parent == (store / name).resolve(), "unsupported profile auth link")
    require(not saved_file.is_symlink() and not (store / name).is_symlink(), "profile links are not supported")
    saved_raw = saved_file.read_bytes()
    saved_owner = identity(saved_raw)
    new_state, summary = plan(data, home, live_owner,
                              saved_owner if args.command == "switch" else live_owner,
                              saved_owner if args.command == "repair" else None)
    summary.update({"command": args.command, "applied": False})
    if not args.apply:
        return summary
    store.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (store / ".switch.lock").open("a") as lock:
        os.chmod(lock.name, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        stopped(args.home)
        require(state_file.read_bytes() == state_raw if state_file.exists() else state_raw == b"{}",
                "project state changed; retry")
        require((home / "auth.json").read_bytes() == live_raw and saved_file.read_bytes() == saved_raw,
                "credentials changed; retry")
        changes = {}
        if new_state != data:
            changes[state_file] = json.dumps(new_state, ensure_ascii=False, separators=(",", ":")).encode()
        if args.command == "switch":
            active = (store / "active").read_text().strip() if (store / "active").exists() else ""
            if active:
                profile_name(active)
                outgoing = store / active / "auth.json"
                require(not outgoing.is_symlink() and outgoing.is_file()
                        and identity(outgoing.read_bytes()) == live_owner,
                        "active profile does not match live credentials; refusing to overwrite it")
                if active != name:
                    changes[outgoing] = live_raw
            else:
                recovery = store / ("recovered-" + time.strftime("%Y%m%d-%H%M%S"))
                recovery.mkdir(mode=0o700, exist_ok=False)
                changes[recovery / "auth.json"] = live_raw
            changes[home / "auth.json"] = live_raw if saved_owner == live_owner else saved_raw
            changes[store / "active"] = (name + "\n").encode()
            changes[store / ".last_switch_at"] = (str(int(time.time())) + "\n").encode()
        if changes:
            summary["backup"] = transaction(changes, store / "backups")
        summary["applied"] = True
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("switch", "repair"))
    parser.add_argument("profile")
    parser.add_argument("--home", type=Path, default=Path(os.environ.get("CODEX_HOME", "~/.codex")))
    parser.add_argument("--store", type=Path, default=Path(os.environ.get("CODEX_ACCOUNTS_DIR", "~/.codex-accounts")))
    parser.add_argument("--apply", action="store_true", help="requires Codex and its app-server to be stopped")
    args = parser.parse_args()
    try:
        print(json.dumps(run(args)))
    except Exception as exc:
        # Do not print credential parsing errors, tokens, or input document content.
        message = str(exc) if isinstance(exc, (ValueError, BlockingIOError)) else type(exc).__name__
        print("error: " + message, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
