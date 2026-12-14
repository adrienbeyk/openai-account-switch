"""Share native Code sidebar records; transcripts and worktrees never move.

Claude 5.1231 stores records per account/org and transcripts in one shared pool.
A cold, verified metadata backup precedes each publication. The outgoing account
is authoritative for existing records, including renames, archives and /clear.
Inactive copies are retained; the next switch refreshes them from current work.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import uuid
from . import backup
from .common import SafetyError, atomic, digest, private_dir, read_json, write_json

UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
RECORD = re.compile(r"^local_[0-9a-f-]{36}\.json$")
CUT_KEYS = ('interruptedByQuitAt', 'interruptedUnseenResume', 'remoteControlLiveAtUpdateQuit')


def encoded(value):
    return (json.dumps(value, indent=2, sort_keys=True) + '\n').encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def foreign_copy(row, owned, keep_quit_marks=False):
    """A chat record as another login's namespace may use it.

    Local session identity, history, permission choices, forks and worktree
    routes carry over. Remote Control, published cloud artifacts (including
    automatic reply monitors) and connector routing belong to the login that
    made them, so the destination keeps its own. Only freshly outgoing quit
    marks may resume in the destination.
    """
    row = dict(row)
    row['bridgeSessionIds'] = owned.get('bridgeSessionIds', [])
    if 'publishedArtifacts' in row or 'publishedArtifacts' in owned:
        row['publishedArtifacts'] = owned.get('publishedArtifacts', [])
    if 'remoteMcpServersConfig' in owned:
        row['remoteMcpServersConfig'] = owned['remoteMcpServersConfig']
    else:
        row.pop('remoteMcpServersConfig', None)
    for key in ('error', 'errorAt', 'priorErrorMark'):
        row.pop(key, None)
    if not keep_quit_marks:
        for key in CUT_KEYS: row.pop(key, None)
    return row


def tombstones(directory):
    return {p.name.removeprefix('deleted_').removesuffix('.json') for p in directory.glob('deleted_*')}


def chat_records(directory):
    """{file name: path} for a namespace's Code chat records, regular files only."""
    found = {}
    if directory.is_dir() and not directory.is_symlink():
        for p in directory.glob('local_*.json'):
            if RECORD.fullmatch(p.name) and p.is_file() and not p.is_symlink() and p.stat().st_size <= 10 * 1024 * 1024:
                found[p.name] = p
    return found


def share_chats(source, target, replace_older=False):
    """Copy Code chat records from one window's namespace into another's.

    Transcripts stay in Claude Code's shared pool and a resumed chat keeps its
    transcript, so a record is all a window needs to list a chat and continue it
    from its latest turn. A running window's records are only added to, never
    rewritten under it; with replace_older (the target window is closed) a newer
    record also replaces an older copy. Deleted chats never come back.
    Returns how many records were written.
    """
    deleted = tombstones(target) | tombstones(source)
    mine = chat_records(target)
    written, archived, restored = 0, set(), set()
    for name, path in sorted(chat_records(source).items()):
        if path.stem in deleted or path.stem.removeprefix('local_') in deleted:
            continue
        here = mine.get(name)
        if here is not None and not replace_older:
            continue
        try:
            row = read_json(path)
            owned = read_json(here) if here is not None else {}
        except (SafetyError, OSError):
            continue
        activity = row.get('lastActivityAt', 0)
        if row.get('sessionId') != path.stem or not isinstance(activity, (int, float)):
            continue
        if here is not None and not activity > owned.get('lastActivityAt', 0):
            continue
        private_dir(target)
        atomic(target / name, encoded(foreign_copy(row, owned)))
        written += 1
        (archived if row.get('isArchived') else restored).add(row['sessionId'])
    index = target / 'archived-sessions.idx'
    if written and (archived or index.exists()):
        try:
            current = read_json(index) if index.exists() else {'v': 1, 'archived': []}
        except SafetyError:
            current = None
        if isinstance(current, dict) and isinstance(current.get('archived'), list):
            ids = (set(current['archived']) | archived) - restored
            if ids != set(current['archived']):
                atomic(index, encoded({**current, 'archived': sorted(ids)}))
    return written


class CodeHistory:
    def __init__(self, env, stopped, safe_path):
        self.env, self.stopped, self.safe_path = env, stopped, safe_path
        self.root = env.data / 'claude-code-sessions'
        self.store = env.store / 'history'

    def namespaces(self):
        self.safe_path(self.root)
        dirs = []
        for account in sorted(self.root.glob('*')):
            if not UUID.fullmatch(account.name):
                continue
            self.safe_path(account)
            for org in sorted(account.glob('*')):
                if UUID.fullmatch(org.name):
                    self.safe_path(org)
                    if org.is_dir(): dirs.append(org)
        return dirs

    def namespace(self, account):
        dirs = [d for d in self.namespaces() if d.parent.name == account]
        if len(dirs) > 1:
            # Use the public CLI routing hint only when it matches the account.
            p = self.env.home / '.claude.json'
            hint = read_json(p).get('oauthAccount', {}) if p.exists() else {}
            matched = [d for d in dirs if hint.get('accountUuid') == account and d.name == hint.get('organizationUuid')]
            if len(matched) == 1: return matched[0]
            raise SafetyError('Claude has several organizations for this account. Its active Code organization could not be verified; nothing was switched.')
        return dirs[0] if dirs else None

    def initial_sync_needed(self, account):
        if self.pending(): return True
        target = self.namespace(account)
        if target is None: return False  # Native sign-in has not initialized Code yet.
        p = self.store / 'ready.json'
        ready = read_json(p).get('namespaces', []) if p.exists() else []
        return str(target.relative_to(self.root)) not in ready and any(
            d != target and next(d.glob('local_*.json'), None) is not None for d in self.namespaces())

    def pending(self):
        return [p.parent for p in (self.store / 'transactions').glob('*/journal.json')
                if read_json(p).get('phase') in ('prepared', 'applying')]

    def recover(self):
        for root in self.pending(): self.rollback(root)

    def files(self):
        result = {}
        for directory in self.namespaces():
            for parent, dirs, files in os.walk(directory, followlinks=False):
                for name in dirs + files:
                    self.safe_path(Path(parent) / name)
                for name in files:
                    p = Path(parent) / name
                    if not p.is_file() or p.stat().st_nlink != 1:
                        raise SafetyError('Claude history contains a non-regular or linked record. Nothing was switched.')
                    result[str(p.relative_to(self.root))] = digest(p)
        return result

    def plan(self, account, outgoing):
        target = self.namespace(account)
        if target is None: return None  # A first login is seeded automatically after native initialization.
        source = self.namespace(outgoing) if outgoing else None
        before = self.files()
        records, origins, candidates = {}, {}, {}
        deleted = set()
        for directory in self.namespaces():
            for p in directory.glob('deleted_*'):
                deleted.add(p.name.removeprefix('deleted_').removesuffix('.json'))
            for p in directory.glob('local_*.json'):
                if not RECORD.fullmatch(p.name) or p.stat().st_size > 10 * 1024 * 1024:
                    raise SafetyError('An unknown Claude Code record needs review. Nothing was switched.')
                row = read_json(p)
                if row.get('sessionId') != p.stem or row.get('cliSessionId') and not UUID.fullmatch(row['cliSessionId']):
                    raise SafetyError('A Claude Code record has an inconsistent identity. Nothing was switched.')
                activity = row.get('lastActivityAt', 0)
                if not isinstance(activity, (int, float)):
                    raise SafetyError('A Claude Code record has an unknown activity format.')
                # After our first merge the active namespace owns every shared record.
                rank = (directory == source, activity, p.stat().st_mtime_ns, str(p))
                if p.name not in candidates or rank > candidates[p.name][0]:
                    candidates[p.name] = (rank, p, row)
        desired = {}
        for name, (_, p, row) in candidates.items():
            if p.stem.removeprefix('local_') in deleted or p.stem in deleted:
                continue  # Never resurrect a native deleted-session tombstone.
            row = dict(row)
            if p.parent != target:
                target_file = target / name
                owned = read_json(target_file) if target_file.exists() else {}
                row = foreign_copy(row, owned, keep_quit_marks=p.parent == source)
            records[name] = row
            origins[p.stem] = p.parent
            desired[target / name] = encoded(row)
        # The archive hint is derived from the complete record union.
        desired[target / 'archived-sessions.idx'] = encoded({'v': 1, 'archived': sorted(
            row['sessionId'] for row in records.values() if row.get('isArchived'))})
        # Queue blobs remain attached to their exact native session. A consumed
        # outgoing queue must not replay from an inactive account's stale copy.
        removals = set()
        for sid, origin in origins.items():
            src, dst = origin / 'waiting-input', target / 'waiting-input'
            selected = {}
            if src.exists():
                for p in src.rglob('*'):
                    rel = p.relative_to(src)
                    if p.is_file() and (rel.parts[0] == sid or rel.parts[0].startswith(sid + '.')):
                        selected[rel] = p.read_bytes()
            if dst.exists():
                for p in dst.rglob('*'):
                    rel = p.relative_to(dst)
                    if p.is_file() and (rel.parts[0] == sid or rel.parts[0].startswith(sid + '.')) and rel not in selected:
                        removals.add(p)
            desired.update({dst / rel: data for rel, data in selected.items()})
        # Registries reference the unchanged session IDs. Only the active native
        # namespace runs its scheduler. Union task definitions and run receipts.
        ordered = sorted(self.namespaces(), key=lambda d: (d == source, max(
            (p.stat().st_mtime_ns for p in d.glob('*.json')), default=0)))
        ready_file = self.store / 'ready.json'
        ready = read_json(ready_file).get('namespaces', []) if ready_file.exists() else []
        if source and str(source.relative_to(self.root)) in ready:
            # Once seeded, this is the complete canonical registry. A task the
            # user removed there must not reappear from an inactive old copy.
            ordered = [source]
        registry, tasks, registry_present = {}, {}, False
        backlog, items = {}, {}
        for directory in ordered:
            p = directory / 'scheduled-tasks.json'
            if p.exists():
                registry_present = True
                data = read_json(p)
                if not isinstance(data.get('scheduledTasks', []), list):
                    raise SafetyError('Unknown Claude scheduled-task registry.')
                for task in data.get('scheduledTasks', []):
                    if not isinstance(task, dict) or not isinstance(task.get('id'), str):
                        raise SafetyError('Unknown Claude scheduled-task definition.')
                    tasks[task['id']] = task
                for key, value in data.items():
                    if key == 'scheduledTasks': continue
                    if isinstance(value, dict):
                        registry[key] = {**registry.get(key, {}), **value}
                    else: registry[key] = value
            p = directory / 'backlog/tasks.json'
            if p.exists():
                data = read_json(p)
                if data.get('version') != 1 or not isinstance(data.get('items'), list):
                    raise SafetyError('Unknown Claude backlog format.')
                backlog.update({k: v for k, v in data.items() if k != 'items'})
                for item in data['items']:
                    if not isinstance(item, dict) or not isinstance(item.get('id'), str):
                        raise SafetyError('Unknown Claude backlog item.')
                    items[item['id']] = item
        if registry_present:
            desired[target / 'scheduled-tasks.json'] = encoded({**registry, 'scheduledTasks': list(tasks.values())})
        if backlog:
            desired[target / 'backlog/tasks.json'] = encoded({**backlog, 'items': list(items.values())})
        changes = {p: data for p, data in desired.items() if not p.exists() or p.read_bytes() != data}
        return {'target': str(target.relative_to(self.root)), 'before': before,
                'changes': changes, 'removals': removals, 'records': len(records)}

    def prepare(self, account, outgoing):
        self.stopped()
        plan = self.plan(account, outgoing)
        if plan is None: return None
        private_dir(self.store)
        parent = private_dir(self.store / 'backups')
        # Back up every possible write preimage, rather than recopying hundreds
        # of MB of unchanged history on each account click. Sources stay intact.
        affected = sorted(set(plan['changes']) | plan['removals'])
        preimages = {str(p.relative_to(self.root)): 'file-' + str(i)
                     for i, p in enumerate(affected) if p.exists()}
        saved = backup.create({label: self.root / rel for rel, label in preimages.items()}, parent, self.stopped)
        if self.files() != plan['before']:
            raise SafetyError('Claude history changed before the switch. Nothing was switched.')
        root = private_dir(self.store / 'transactions' / uuid.uuid4().hex)
        actions = []
        for i, (path, data) in enumerate(list(plan['changes'].items()) + [(p, None) for p in plan['removals']]):
            self.safe_path(path)
            relative = str(path.relative_to(self.root))
            old = plan['before'].get(relative)
            if data is not None:
                atomic(root / str(i), data)
            actions.append({'path': relative, 'before': old, 'after': sha(data) if data is not None else None, 'payload': str(i)})
        journal = {'schema': 1, 'phase': 'prepared', 'target': plan['target'], 'records': plan['records'],
                   'backup': str(saved), 'manifest_sha256': digest(saved / 'manifest.json'),
                   'inventory': plan['before'], 'actions': actions, 'preimages': preimages,
                   'ready_before': read_json(self.store / 'ready.json') if (self.store / 'ready.json').exists() else {'namespaces': []}}
        write_json(root / 'journal.json', journal)
        return root

    def receipt(self, root):
        root = Path(root)
        self.safe_path(root)
        if root.parent != self.store / 'transactions':
            raise SafetyError('Unknown Claude history recovery location.')
        journal = read_json(root / 'journal.json')
        saved = Path(journal['backup'])
        if saved.parent != self.store / 'backups' or digest(saved / 'manifest.json') != journal['manifest_sha256']:
            raise SafetyError('Claude history backup verification failed.')
        backup.verify(saved)
        for action in journal['actions']:
            rel = Path(action['path'])
            if rel.is_absolute() or '..' in rel.parts or len(rel.parts) < 3:
                raise SafetyError('Unsafe Claude history recovery path.')
            self.safe_path(self.root / rel)
        return journal, saved

    def apply(self, root):
        if root is None: return
        journal, _ = self.receipt(root)
        self.stopped()
        if self.files() != journal['inventory']:
            raise SafetyError('Claude history changed before publication.')
        journal['phase'] = 'applying'
        write_json(root / 'journal.json', journal)
        try:
            for action in journal['actions']:
                self.stopped()
                path = self.root / action['path']
                if (digest(path) if path.exists() else None) != action['before']:
                    raise SafetyError('Claude history changed during publication.')
                if action['after'] is None:
                    if path.exists(): path.unlink()  # Verified byte copy is retained in the cold backup.
                else:
                    data = (root / action['payload']).read_bytes()
                    if sha(data) != action['after']: raise SafetyError('Claude history staging verification failed.')
                    private_dir(path.parent)
                    atomic(path, data)
                if (digest(path) if path.exists() else None) != action['after']:
                    raise SafetyError('Claude history publication failed verification.')
            self.stopped()
            journal['phase'] = 'complete'
            write_json(root / 'journal.json', journal)
            p = self.store / 'ready.json'
            ready = read_json(p).get('namespaces', []) if p.exists() else []
            write_json(p, {'namespaces': sorted(set(ready + [journal['target']]))})
        except BaseException:
            self.rollback(root)
            raise

    def rollback(self, root):
        if root is None: return
        journal, saved = self.receipt(root)
        if journal['phase'] == 'rolled-back': return
        for action in reversed(journal['actions']):
            self.stopped()
            path = self.root / action['path']
            now = digest(path) if path.exists() else None
            if now == action['before']: continue
            if now != action['after']:
                raise SafetyError('Claude history changed after switching. New work is kept; recovery backup is retained.')
            if action['before'] is None:
                if path.exists(): path.unlink()  # Only an unchanged record created by this transaction.
            else:
                label = journal.get('preimages', {}).get(action['path'])
                if label is not None and not re.fullmatch(r'file-[0-9]+', label):
                    raise SafetyError('Unknown Claude history recovery preimage.')
                original = saved / 'data' / label if label else saved / 'data/sessions' / action['path']
                if digest(original) != action['before']: raise SafetyError('Claude history recovery verification failed.')
                private_dir(path.parent)
                atomic(path, original.read_bytes())
        journal['phase'] = 'rolled-back'
        write_json(root / 'journal.json', journal)
        if 'ready_before' in journal:
            write_json(self.store / 'ready.json', journal['ready_before'])
