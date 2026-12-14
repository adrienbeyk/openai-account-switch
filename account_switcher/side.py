"""Side-by-side copies: one more Codex or Claude window per saved account.

Each copy runs from its own data folder (Electron keeps one instance per
folder), so it never touches the main app's login or chats. These helpers find
copies by that folder, start them through LaunchServices and quit them.
"""
import os
from pathlib import Path
import re
import signal
import subprocess
import time

CODEX_APP = Path('/Applications/ChatGPT.app')
CLAUDE_APP = Path('/Applications/Claude.app')
CHAT = re.compile(r'--(?:resume|session-id)[= ]([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})')


def table():
    """(pid, ppid, args) for every process of this user; args include the full command line."""
    rows = []
    out = subprocess.run(['/bin/ps', '-xww', '-o', 'pid=,ppid=,args='], capture_output=True, text=True).stdout
    for line in out.splitlines():
        fields = line.strip().split(None, 2)
        if len(fields) == 3 and fields[0].isdigit() and fields[1].isdigit():
            rows.append((int(fields[0]), int(fields[1]), fields[2]))
    return rows


def holders(variable, value):
    """Pids of this user's processes whose environment sets variable=value exactly.

    A side copy's window, helpers and embedded agents all inherit it, and an
    agent that outlives its window still shows up here.
    """
    out = subprocess.run(['/bin/ps', '-E', '-xww', '-o', 'pid=,command='], capture_output=True, text=True).stdout
    needle = ' %s=%s' % (variable, value)
    found = []
    for line in out.splitlines():
        pid, _, command = line.strip().partition(' ')
        i = command.find(needle)
        if pid.isdigit() and i >= 0 and command[i + len(needle):i + len(needle) + 1] in ('', ' '):
            found.append(int(pid))
    return found


def copies(app, root, rows=None):
    """{folder name: [main pid]} for copies of `app` whose data folder is inside `root`."""
    exe = str(app / 'Contents/MacOS' / app.stem)
    prefix = '--user-data-dir=' + str(root) + os.sep
    found = {}
    for pid, _, args in rows if rows is not None else table():
        if not args.startswith(exe + ' ') or ' --type=' in args or prefix not in args:
            continue
        rest = args.split(prefix, 1)[1]
        name = rest.split(os.sep, 1)[0].split(' --', 1)[0].strip()
        if name:
            found.setdefault(name, []).append(pid)
    return found


def windows(app, root, rows):
    """{pid: window} for the app's main window ('') and each side copy (its folder name)."""
    exe = str(app / 'Contents/MacOS' / app.stem)
    found = {pid: '' for pid, _, args in rows
             if (args == exe or args.startswith(exe + ' ')) and ' --type=' not in args and '--user-data-dir=' not in args}
    for name, pids in copies(app, root, rows).items():
        found.update({pid: name for pid in pids})
    return found


def shared_chats(app, root, rows=None):
    """Claude Code chats that run in more than one window at once.

    Each open chat runs its own Claude Code process with the chat's id on its
    command line; its parent chain leads to the window that started it.
    """
    rows = table() if rows is None else rows
    owner = windows(app, root, rows)
    parent = {pid: ppid for pid, ppid, _ in rows}
    seen = {}
    for pid, _, args in rows:
        match = CHAT.search(args)
        if not match:
            continue
        hops = 0
        while pid in parent and pid not in owner and hops < 64:
            pid, hops = parent[pid], hops + 1
        if pid in owner:
            seen.setdefault(match.group(1), set()).add(owner[pid])
    return sorted(chat for chat, where in seen.items() if len(where) > 1)


def descendants(pids, rows=None):
    rows = rows if rows is not None else table()
    children = {}
    for pid, ppid, _ in rows:
        children.setdefault(ppid, []).append(pid)
    out, todo = [], list(pids)
    while todo:
        for child in children.get(todo.pop(), []):
            out.append(child)
            todo.append(child)
    return out


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def launch(app, data_dir, env=None):
    """Start another instance of `app` through LaunchServices with its own data folder."""
    if not (app / 'Contents/Info.plist').is_file():
        raise FileNotFoundError(str(app))
    argv = ['/usr/bin/open', '-n', '-g', '-a', str(app)]
    for key, value in (env or {}).items():
        argv += ['--env', '%s=%s' % (key, value)]
    argv += ['--args', '--user-data-dir=' + str(data_dir)]
    subprocess.run(argv, check=True, capture_output=True, timeout=30)


def quit_copy(mains, others=(), wait=20):
    """Ask one copy to quit like Quit in its menu, then stop what it leaves behind.

    Children are collected first: an embedded agent can outlive its window and
    would otherwise keep using (and renewing) the login after the copy is gone.
    Returns True when everything stopped.
    """
    mains = list(mains)
    rows = table()
    known = {pid: args for pid, _, args in rows}
    family = [p for p in descendants(mains, rows) + list(others) if p not in mains]
    for pid in mains:
        # NSRunningApplication.terminate sends the normal Quit event to this one instance.
        subprocess.run(['/usr/bin/osascript', '-l', 'JavaScript', '-e',
                        'ObjC.import("AppKit"); var a = $.NSRunningApplication.runningApplicationWithProcessIdentifier(%d); '
                        'if (a && a.processIdentifier == %d) a.terminate; ""' % (pid, pid)], capture_output=True, timeout=15)
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline and any(alive(p) for p in mains):
        time.sleep(0.25)
    def left():
        # A pid can be reused while we wait: only an unchanged command line is still ours.
        now = {pid: args for pid, _, args in table()}
        return [p for p in mains + family if p in known and now.get(p) == known[p]]
    for pid in left():
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and left():
        time.sleep(0.25)
    return not left()
