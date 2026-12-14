#!/usr/bin/python3
"""Install one canonical bundle, with a verified rollback archive. No Codex control."""
import os
from pathlib import Path
import plistlib
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import zipfile

IDENTITY = "com.adrienbeyk.openai-account-switch"
DESTINATION = Path("/Applications/AI Subscription Manager.app")
# Earlier versions were called these. It is the same app, so only one copy may stay.
LEGACY = (Path("/Applications/Subscription Manager.app"), Path("/Applications/OpenAI Account Switch.app"))


def ours(app):
    try:
        info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    except (OSError, ValueError):
        return None
    return info if info.get("CFBundleIdentifier") == IDENTITY else None


def archive(app, target):
    """Zip an installed copy and check every file byte for byte before it is replaced."""
    subprocess.run(["/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(app), str(target)], check=True)
    target.chmod(0o600)
    with zipfile.ZipFile(target) as z:
        for p in app.rglob("*"):
            if p.is_file() and not p.is_symlink():
                if z.read(app.name + "/" + str(p.relative_to(app))) != p.read_bytes():
                    raise ValueError("rollback archive verification failed")


def stop(executables):
    """Stop only this utility's exact executables. Claude and Codex are untouched."""
    pids = []
    for line in subprocess.check_output(["/bin/ps", "-axo", "pid=,comm="], text=True).splitlines():
        fields = line.strip().split(None, 1)
        if len(fields) == 2 and fields[1] in executables:
            pids.append(int(fields[0]))
    for pid in pids:
        os.kill(pid, signal.SIGTERM)
    for _ in range(50):
        alive = []
        for pid in pids:
            try:
                os.kill(pid, 0)
                alive.append(pid)
            except ProcessLookupError:
                pass
        if not alive:
            return
        time.sleep(0.1)
    raise ValueError("the app did not exit; existing installation retained")


def main():
    bundle = Path(sys.argv[1]).resolve()
    info = ours(bundle)
    if info is None:
        raise ValueError("unexpected application identity")
    if DESTINATION.exists() and not ours(DESTINATION):
        raise ValueError("another app already uses that name; nothing was installed")
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(bundle)], check=True)
    root = Path(os.environ.get("CODEX_ACCOUNTS_DIR", "~/.codex-accounts")).expanduser() / "backups"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix="switcher-install-", dir=root))
    installed = [app for app in (DESTINATION,) + LEGACY if app.exists() and ours(app)]
    executables = set()
    for i, app in enumerate(installed):
        archive(app, backup / ("previous-app-%d.zip" % i))
        executables.add(str(app / "Contents/MacOS" / ours(app).get("CFBundleExecutable", "")))
    stop(executables)
    moved, placed = [], False
    try:
        for i, app in enumerate(installed):
            aside = backup / ("previous-bundle-%d.noindex" % i)
            os.rename(app, aside)
            moved.append((app, aside))
        os.rename(bundle, DESTINATION)
        placed = True
        subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(DESTINATION)], check=True)
    except BaseException:
        if placed:
            os.rename(DESTINATION, bundle)
        for app, aside in moved:
            os.rename(aside, app)
        raise
    for _, aside in moved:
        shutil.rmtree(aside)  # Each previous payload is byte-verified in its zip.
    print("Installed", DESTINATION, "version", info["CFBundleShortVersionString"])
    for app in LEGACY:
        if app in installed:
            print("Replaced the older", app.name)
    print("Rollback archive:", backup)


if __name__ == "__main__":
    main()
