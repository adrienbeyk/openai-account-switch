"""Cold, additive backups. No rotation, deletion, synchronization or live restores."""
from datetime import datetime, timezone
import os
from pathlib import Path
import shutil
import uuid
from .common import SafetyError, digest, private_dir, read_json, write_json


def inventory(sources):
    entries = []
    for label, source in sources.items():
        source = Path(source)
        if not source.exists() and not source.is_symlink():
            continue
        paths = [source]
        if source.is_dir() and not source.is_symlink():
            for parent, dirs, files in os.walk(source, followlinks=False):
                dirs.sort()
                files.sort()
                paths.extend(Path(parent) / n for n in dirs + files)
        for path in paths:
            relative = Path(label) / path.relative_to(source)
            if path.is_symlink():
                entries.append((path, relative, 'link', os.readlink(path)))
            elif path.is_file():
                entries.append((path, relative, 'file', path.stat().st_size))
            elif path.is_dir():
                entries.append((path, relative, 'dir', 0))
            else:
                raise SafetyError('Backup contains an unsupported special file.')
    return entries


def create(sources, parent, guard, reserve=1024 ** 3):
    parent = Path(parent).expanduser().resolve()
    for source in sources.values():
        source = Path(source).resolve()
        if parent == source or source in parent.parents:
            raise SafetyError('Choose a backup folder outside Claude data and managed worktrees.')
    guard()
    entries = inventory(sources)
    size = sum(v for _, _, kind, v in entries if kind == 'file')
    if not parent.is_dir():
        raise SafetyError('The backup destination must be an existing folder.')
    if shutil.disk_usage(parent).free < size + reserve:
        raise SafetyError('Not enough backup space. Choose a disk with at least %.1f GB free. Existing backups are kept.' % ((size + reserve) / 1e9))
    root = private_dir(parent / ('claude-backup-' + datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-') + uuid.uuid4().hex[:8]))
    manifest = {'schema': 1, 'complete': False, 'created': datetime.now(timezone.utc).isoformat(),
                'sources': {k: str(v) for k, v in sources.items()}, 'entries': []}
    write_json(root / 'manifest.json', manifest)
    # An interrupted copy stays explicitly incomplete and is never used as a safety receipt.
    for source, relative, kind, value in entries:
        dest = root / 'data' / relative
        private_dir(dest.parent)
        if kind == 'dir':
            private_dir(dest)
        elif kind == 'link':
            os.symlink(value, dest)
            manifest['entries'].append({'path': str(relative), 'kind': kind, 'target': value})
        else:
            before = digest(source)
            shutil.copy2(source, dest)
            dest.chmod(0o600)
            if digest(dest) != before or digest(source) != before:
                raise SafetyError('Claude data changed during backup. Backup is incomplete; nothing was switched.')
            manifest['entries'].append({'path': str(relative), 'kind': kind, 'sha256': before, 'size': value, 'mode': source.stat().st_mode & 0o777})
    guard()
    if [(str(p), str(r), k, v) for p, r, k, v in inventory(sources)] != [(str(p), str(r), k, v) for p, r, k, v in entries]:
        raise SafetyError('Claude data changed during backup. Nothing was switched.')
    for entry in manifest['entries']:
        if entry['kind'] == 'file':
            rel = Path(entry['path'])
            source = Path(sources[rel.parts[0]]).joinpath(*rel.parts[1:])
            if digest(source) != entry['sha256']:
                raise SafetyError('Claude data changed during backup. Nothing was switched.')
    guard()
    manifest['complete'] = True
    write_json(root / 'manifest.json', manifest)
    verify(root)
    return root


def verify(root):
    root = Path(root)
    m = read_json(root / 'manifest.json')
    if m.get('schema') != 1 or m.get('complete') is not True:
        raise SafetyError('Backup is incomplete or has an unknown format.')
    for entry in m.get('entries', []):
        rel = Path(entry['path'])
        if rel.is_absolute() or '..' in rel.parts:
            raise SafetyError('Unsafe backup manifest path.')
        path = root / 'data' / rel
        if entry['kind'] == 'link':
            valid = path.is_symlink() and os.readlink(path) == entry['target']
        else:
            valid = not path.is_symlink() and path.is_file() and digest(path) == entry['sha256']
        if not valid:
            raise SafetyError('Backup verification failed. Existing data is unchanged.')
    return m
