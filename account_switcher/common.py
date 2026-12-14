"""Private, local storage primitives. The legacy Codex engine does not use these."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile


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
def locked(root):
    root = private_dir(root)
    path = root / '.lock'
    if path.is_symlink():
        raise SafetyError("Unsafe lock path.")
    with path.open('a') as lock:
        os.chmod(path, 0o600)
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SafetyError("Another Claude account operation is running.")
        yield
