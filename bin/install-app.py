#!/usr/bin/python3
"""Install one canonical bundle, with a verified rollback archive. No Codex control."""
import hashlib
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


def main():
    bundle = Path(sys.argv[1]).resolve()
    destination = Path("/Applications/OpenAI Account Switch.app")
    info = plistlib.loads((bundle / "Contents/Info.plist").read_bytes())
    if info.get("CFBundleIdentifier") != "com.adrienbeyk.openai-account-switch":
        raise ValueError("unexpected application identity")
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(bundle)], check=True)
    root = Path(os.environ.get("CODEX_ACCOUNTS_DIR", "~/.codex-accounts")).expanduser() / "backups"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix="switcher-install-", dir=root))
    if destination.exists():
        archive = backup / "previous-app.zip"
        subprocess.run(["/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", "--keepParent",
                        str(destination), str(archive)], check=True)
        archive.chmod(0o600)
        with zipfile.ZipFile(archive) as z:
            for p in destination.rglob("*"):
                if p.is_file() and not p.is_symlink():
                    if z.read(destination.name + "/" + str(p.relative_to(destination))) != p.read_bytes():
                        raise ValueError("rollback archive verification failed")
    # Only this utility's exact executable is stopped. Claude and Codex are untouched.
    executable = str(destination / "Contents/MacOS/OpenAI Account Switch")
    processes = subprocess.check_output(["/bin/ps", "-axo", "pid=,comm="], text=True)
    pids = [int(line.strip().split(None, 1)[0]) for line in processes.splitlines()
            if len(line.strip().split(None, 1)) == 2 and line.strip().split(None, 1)[1] == executable]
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
            break
        time.sleep(0.1)
    else:
        raise ValueError("switcher did not exit; existing installation retained")
    old = backup / "previous-bundle.noindex"
    if destination.exists():
        os.rename(destination, old)
    try:
        os.rename(bundle, destination)
        subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(destination)], check=True)
    except BaseException:
        if destination.exists():
            os.rename(destination, bundle)
        if old.exists():
            os.rename(old, destination)
        raise
    if old.exists():
        shutil.rmtree(old)  # Previous payload is byte-verified in previous-app.zip.
    print("Installed", destination, "version", info["CFBundleShortVersionString"])
    print("Rollback archive:", backup)


if __name__ == "__main__":
    main()
