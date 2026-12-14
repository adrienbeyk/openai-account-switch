"""Private, local storage primitives. The legacy Codex engine does not use these."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time


class SafetyError(Exception):
    pass


def name_checked(name):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", name or ""):
        raise SafetyError("Use 1–64 letters, numbers, dots, dashes or underscores; start with a letter or number.")
    return name


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def private_dir(path):
    path = Path(path)
    if path.is_symlink():
        raise SafetyError("Private storage must not be a symbolic link.")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.chmod(0o700)
    return path


def atomic(path, data):
    path = Path(path)
    if path.is_symlink():
        raise SafetyError("Refusing to replace a symbolic link.")
    fd, tmp = tempfile.mkstemp(prefix='.' + path.name + '-', dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def write_json(path, value):
    atomic(path, (json.dumps(value, indent=2, sort_keys=True) + '\n').encode())


def read_json(path):
    try:
        result = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        raise SafetyError("A required local data file is missing or invalid.")
    if not isinstance(result, dict):
        raise SafetyError("Unexpected local data format.")
    return result


@contextlib.contextmanager
def locked(root, wait=0, what='Claude account'):
    root = private_dir(root)
    path = root / '.lock'
    if path.is_symlink():
        raise SafetyError("Unsafe lock path.")
    with path.open('a') as lock:
        os.chmod(path, 0o600)
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise SafetyError("Another %s operation is running. Try again in a moment." % what)
                time.sleep(0.25)
        yield


def trash(path, label, home=None):
    """Move a file or folder to the user's Trash, never delete. Returns the new path."""
    path = Path(path)
    if path.is_symlink() or not path.exists():
        raise SafetyError("Nothing to move to the Trash.")
    bin_ = Path(home or Path.home()) / '.Trash'
    base = '%s (%s)' % (re.sub(r'[/:]', '-', label), time.strftime('%Y-%m-%d %H.%M.%S'))
    try:
        bin_.mkdir(exist_ok=True)
        target, i = bin_ / base, 2
        while target.exists():
            target, i = bin_ / ('%s %d' % (base, i)), i + 1
        os.rename(path, target) if os.stat(path).st_dev == os.stat(bin_).st_dev else shutil.move(str(path), str(target))
        return target
    except PermissionError:
        # Looking inside ~/.Trash can be refused too; the system picks a free name.
        return _finder_trash(path, base)


def _finder_trash(path, name):
    """macOS may refuse direct writes into ~/.Trash; the system Trash API is always allowed."""
    named = path.with_name(name)
    os.rename(path, named)
    script = ('function run(argv) { ObjC.import("Foundation"); var out = Ref(); '
              'var ok = $.NSFileManager.defaultManager.trashItemAtURLResultingItemURLError('
              '$.NSURL.fileURLWithPath(argv[0]), out, null); return ok ? ObjC.unwrap(out[0].path) : ""; }')
    try:
        done = subprocess.run(['/usr/bin/osascript', '-l', 'JavaScript', '-e', script, str(named)],
                              capture_output=True, text=True, timeout=60).stdout.strip()
    except subprocess.SubprocessError:
        done = ''
    if not done:
        if named.exists():
            os.rename(named, path)
        raise SafetyError("Could not move an old copy to the Trash.")
    return Path(done)
