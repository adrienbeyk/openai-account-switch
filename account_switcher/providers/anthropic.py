"""Claude Desktop adapter, intentionally independent of Codex and Claude Code CLI.

Authentication and local Code sidebar history have separate handlers/journals.
Transcripts, VM state, managed runtimes, working files and Keychain stay in place.
"""
import base64
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import time
import os
from pathlib import Path
import plistlib
import shutil
import re
import struct
import sqlite3
import subprocess
import tempfile
import uuid
from .. import backup
from ..claude_history import CodeHistory
from ..common import SafetyError, atomic, digest, locked, name_checked, private_dir, read_json, write_json

AUTH_KEYS = ('oauth:tokenCache', 'oauth:tokenCacheV2', 'lastKnownAccountUuid')
COOKIE_FILES = ('Cookies', 'Cookies-journal', 'Cookies-wal', 'Cookies-shm')
def check_runtime(app):
    """Check installed capabilities, not release numbers; never execute app code.

    Read only the ASAR header and main-process JS. Credentials remain opaque.
    Unknown auth keys or missing storage/encryption contracts fail closed.
    """
    try:
        with (app / 'Contents/Resources/app.asar').open('rb') as f:
            prefix = f.read(16)
            _, header_size, _, json_size = struct.unpack('<4I', prefix)
            if not 0 < json_size <= header_size <= 16 * 1024 * 1024:
                raise ValueError()
            header = json.loads(f.read(json_size))
            build = header['files']['.vite']['files']['build']['files']
            for name, entry in build.items():
                if not name.endswith('.js') or 'offset' not in entry:
                    continue
                size = entry['size']
                if not isinstance(size, int) or not 0 < size <= 64 * 1024 * 1024:
                    raise ValueError()
                f.seek(8 + header_size + int(entry['offset']))
                source = f.read(size).decode('utf-8')
                if 'oauth:tokenCache' not in source:
                    continue
                keys = set(re.findall(r'[\"\'](oauth:tokenCache[^\"\'\n]*)[\"\']', source))
                required = ('lastKnownAccountUuid', 'safeStorage.encryptString',
                            'safeStorage.decryptString', 'claude-code-sessions',
                            'cliSessionId', 'lastActivityAt', 'local_')
                if keys != set(AUTH_KEYS[:2]) or not all(x in source for x in required):
                    raise ValueError()
                return
        raise ValueError()
    except (OSError, ValueError, KeyError, TypeError, struct.error):
        raise SafetyError('Claude storage format changed or could not be verified. Existing accounts and history are untouched.')



@dataclass
class Environment:
    home: Path
    app: Path
    store: Path
    machine: str

    @classmethod
    def local(cls):
        home = Path.home()
        # Binding, not a secret. Encrypted native tokens still require the existing macOS Keychain.
        raw = subprocess.check_output(['/usr/sbin/ioreg', '-rd1', '-c', 'IOPlatformExpertDevice'], text=True)
        line = next((s for s in raw.splitlines() if 'IOPlatformUUID' in s), '')
        if not line:
            raise SafetyError('Could not identify this Mac safely.')
        binding = hashlib.sha256((line + str(os.getuid())).encode()).hexdigest()
        return cls(home, Path('/Applications/Claude.app'), home / '.ai-account-switcher/anthropic', binding)

    @property
    def data(self):
        return self.home / 'Library/Application Support/Claude'

    @property
    def config(self):
        return self.data / 'config.json'


def running_processes(include_terminal=False):
    text = subprocess.check_output(['/bin/ps', '-axo', 'pid=,comm='], text=True)
    found = []
    for line in text.splitlines():
        fields = line.strip().split(None, 1)
        if len(fields) < 2:
            continue
        exe = fields[1]
        # These exact executables survive a normal quit without owning auth/history.
        # disclaimer only launches Code: its actual managed child is checked below.
        if exe in (
            '/Applications/Claude.app/Contents/Helpers/chrome-native-host',
            '/Applications/Claude.app/Contents/Helpers/disclaimer',
            '/Applications/Claude.app/Contents/Frameworks/Electron Framework.framework/Helpers/chrome_crashpad_handler',
        ):
            continue
        if exe.startswith('/Applications/Claude.app/Contents/') or ('/Library/Application Support/Claude/claude-code/' in exe and '/claude.app/Contents/MacOS/' in exe):
            found.append(int(fields[0]))
        elif include_terminal and ('/.local/share/claude/versions/' in exe or exe.endswith('/bin/claude') or '/@anthropic-ai/claude-code/' in exe):
            found.append(int(fields[0]))
    return found


class Anthropic:
    def __init__(self, environment=None, processes=running_processes):
        self.env = environment or Environment.local()
        self.processes = processes
        self.history = CodeHistory(self.env, self.stopped, self.safe_path)

    def version(self):
        try:
            info = plistlib.loads((self.env.app / 'Contents/Info.plist').read_bytes())
            if info.get('CFBundleIdentifier') != 'com.anthropic.claudefordesktop':
                raise ValueError()
            return info['CFBundleShortVersionString']
        except (OSError, ValueError, KeyError):
            raise SafetyError('Claude Desktop was not found at its normal location.')

    def stopped_for_backup(self):
        self.stopped()
        if self.processes is running_processes and running_processes(include_terminal=True):
            raise SafetyError('Quit terminal Claude Code sessions too before backing up their history.')

    def stopped(self):
        pids = self.processes()
        if pids:
            raise SafetyError('Claude is still running a task. Let it finish, then retry.')

    def compatible(self):
        version = self.version()
        check_runtime(self.env.app)
        config = read_json(self.env.config)
        for key in ('updaterBannerStagedAt', 'updaterStagedPayloadKind'):
            staged = config.get(key)
            if staged:
                target = str(staged.get('version', '')).removeprefix('Claude ') if isinstance(staged, dict) else ''
                if target != version:
                    raise SafetyError('Claude has a pending update. Switching is paused until the update is checked.')
        if any(k.startswith('oauth:tokenCache') and k not in AUTH_KEYS for k in config):
            raise SafetyError('Claude has an unknown authentication cache. Switching is blocked.')
        return config

    def auth(self, config):
        identity = config.get('lastKnownAccountUuid')
        try:
            uuid.UUID(identity)
        except (ValueError, TypeError, AttributeError):
            raise SafetyError('Claude has no recognized signed-in account. Sign in using Claude first.')
        fields = {k: config[k] for k in AUTH_KEYS if k in config}
        caches = [v for k, v in fields.items() if k != 'lastKnownAccountUuid']
        try:
            if not caches or any(not isinstance(v, str) or not base64.b64decode(v, validate=True) for v in caches):
                raise ValueError()
        except (ValueError, TypeError):
            raise SafetyError('Claude authentication cache format was not recognized.')
        return fields

    def safe_path(self, path):
        path = Path(path)
        if path.is_symlink() or any(p.is_symlink() for p in path.parents):
            raise SafetyError('Claude or profile storage uses a symbolic link. Review it before switching.')

    def profile_dir(self, name):
        return self.env.store / 'profiles' / name_checked(name)

    def capsule(self, name):
        root = self.profile_dir(name)
        self.safe_path(root)
        m = read_json(root / 'profile.json')
        if m.get('schema') != 1 or m.get('machine') != self.env.machine:
            raise SafetyError('This Claude profile belongs to another Mac/user or has an unknown format.')
        check_runtime(self.env.app)
        fields = read_json(root / 'auth.json')
        if set(fields) - set(AUTH_KEYS) or self.auth(fields)['lastKnownAccountUuid'] != m.get('identity'):
            raise SafetyError('Claude profile identity is inconsistent.')
        if digest(root / 'auth.json') != m.get('auth_sha256') or digest(root / 'Cookies') != m.get('cookies_sha256'):
            raise SafetyError('Claude profile verification failed. Nothing was changed.')
        self.check_cookies(root / 'Cookies')
        return root, m, fields

    def check_cookies(self, path):
        self.safe_path(path)
        if not Path(path).is_file():
            raise SafetyError('Claude cookie database is missing.')
        try:
            with closing(sqlite3.connect(Path(path).as_uri() + '?mode=ro', uri=True)) as db:
                if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                    raise ValueError()
                cols = {r[1] for r in db.execute('PRAGMA table_info(cookies)')}
                if not {'host_key', 'name', 'encrypted_value'}.issubset(cols):
                    raise ValueError()
                count = db.execute("SELECT count(*) FROM cookies WHERE name IN ('sessionKey','sessionKeyV2','sessionKeyV3','sessionKeyV2.0','sessionKeyV3.0') AND length(encrypted_value)>0").fetchone()[0]
                if not count:
                    raise ValueError()
        except (sqlite3.Error, ValueError):
            raise SafetyError('Claude cookie format or signed-in session was not recognized.')

    def pending(self):
        root = self.env.store / 'transactions'
        return [p for p in sorted(root.glob('*')) if p.is_dir() and (p / 'journal.json').exists()
                and read_json(p / 'journal.json').get('phase') in ('prepared', 'needs-recovery')]

    def receipt(self, full=False):
        p = self.env.store / 'backup.json'
        if not p.exists():
            raise SafetyError('Create a full Claude backup before saving or switching accounts.')
        r = read_json(p)
        root = Path(r.get('path', ''))
        self.safe_path(root)
        if r.get('machine') != self.env.machine or digest(root / 'manifest.json') != r.get('sha256'):
            raise SafetyError('The Claude backup receipt could not be verified. Create a new backup.')
        m = read_json(root / 'manifest.json')
        if m.get('complete') is not True or m.get('sources', {}).get('desktop') != str(self.env.data):
            raise SafetyError('Claude backup is incomplete or belongs to different data.')
        if full:
            backup.verify(root)
        return root, m

    def guard(self, recovery=False):
        self.stopped()
        self.safe_path(self.env.data)
        self.safe_path(self.env.store)
        if not recovery:
            config = self.compatible()
            self.history.recover()
            if self.pending():
                raise SafetyError('An interrupted Claude change needs recovery first. Use Undo Last Switch.')
            return config

    def preflight(self, target=None, recovery=False, adding=False):
        # Read-only check before the native app requests a graceful quit.
        self.safe_path(self.env.data)
        self.safe_path(self.env.store)
        config = self.compatible()
        if self.pending() and not recovery:
            raise SafetyError('An interrupted switch needs recovery. Use Undo Claude Switch.')
        if target:
            self.capsule(target)
        if not recovery:
            signed_in = any(config.get(k) for k in AUTH_KEYS if k != 'lastKnownAccountUuid')
            if signed_in or (not target and not adding):
                self.auth(config)
                self.check_cookies(self.env.data / 'Cookies')
        return {'message': 'Ready.'}

    def sources(self):
        roots = {'desktop': self.env.data, 'code': self.env.home / '.claude', 'code-config': self.env.home / '.claude.json'}
        meta = self.env.data / 'git-worktrees.json'
        if meta.exists():
            data = read_json(meta)
            if not isinstance(data.get('worktrees'), dict):
                raise SafetyError('Unknown managed worktree index. Review backup coverage first.')
            for i, entry in enumerate(data['worktrees'].values()):
                p = Path(entry.get('path', '')).expanduser()
                if not p.is_absolute() or p == self.env.home or len(p.parts) < 4:
                    raise SafetyError('A managed worktree has an unsafe path. Review backup coverage first.')
                if p.exists():
                    self.safe_path(p)
                    if not any(p == r or r in p.parents for r in roots.values()):
                        roots['worktree-%d' % i] = p
        return roots

    def make_backup(self, parent):
        with locked(self.env.store):
            self.stopped_for_backup()
            self.safe_path(self.env.data)
            root = backup.create(self.sources(), parent, self.stopped_for_backup)
            write_json(self.env.store / 'backup.json', {'path': str(root), 'sha256': digest(root / 'manifest.json'), 'machine': self.env.machine})
            return {'message': 'Backup copied and verified. Original data is unchanged.', 'path': str(root)}

    def verify_backup(self):
        with locked(self.env.store):
            root, _ = self.receipt()
            backup.verify(root)
            return {'message': 'All backup files passed verification.', 'path': str(root)}

    def _snapshot_cookies(self, snapshot):
        source_path = self.env.data / 'Cookies'
        self.safe_path(source_path)
        with closing(sqlite3.connect(source_path.as_uri() + '?mode=ro', uri=True, timeout=1)) as source:
            with closing(sqlite3.connect(str(snapshot))) as destination:
                deadline = time.monotonic() + 2
                def progress(status, remaining, total):
                    if time.monotonic() > deadline:
                        raise SafetyError('Claude login is busy; tracking will retry.')
                source.backup(destination, pages=256, progress=progress, sleep=0.05)
                # The saved database must be self-contained, even if the live DB uses WAL.
                mode = destination.execute('PRAGMA journal_mode=DELETE').fetchone()[0]
                if mode.lower() != 'delete':
                    raise SafetyError('Claude cookie snapshot is not complete yet.')
                destination.commit()
        snapshot.chmod(0o600)

    def _capture(self, name, config):
        root = self.profile_dir(name)
        if root.exists():
            raise SafetyError('This Claude profile name already exists. Use a new name; saved profiles are never overwritten.')
        self.safe_path(root)
        fields = self.auth(config)
        cookies = self.env.data / 'Cookies'
        self.check_cookies(cookies)
        # Preserve encrypted native bytes; never decrypt or read/export Keychain items.
        root = private_dir(root)
        write_json(root / 'auth.json', fields)
        self._snapshot_cookies(root / 'Cookies')
        self.stopped()
        write_json(root / 'profile.json', {'schema': 1, 'name': name, 'identity': fields['lastKnownAccountUuid'],
            'machine': self.env.machine, 'version': self.version(), 'saved': datetime.now(timezone.utc).isoformat(),
            'auth_sha256': digest(root / 'auth.json'), 'cookies_sha256': digest(root / 'Cookies')})
        return root

    def _tracked(self):
        path = self.env.store / 'tracked.json'
        if not path.exists():
            return {'schema': 1, 'machine': self.env.machine, 'accounts': {}}
        data = read_json(path)
        if data.get('schema') != 1 or data.get('machine') != self.env.machine or not isinstance(data.get('accounts'), dict):
            raise SafetyError('Claude account tracking storage needs recovery.')
        return data

    def _remember(self, root, config):
        meta = read_json(root / 'profile.json')
        identity = meta['identity']
        tracked = self._tracked()
        previous = tracked['accounts'].get(identity, {})
        label = previous.get('label') or 'Claude ' + identity[:8]
        if not previous:
            for path in sorted((self.env.store / 'profiles').glob('*/profile.json')):
                try:
                    named = read_json(path)
                    if named.get('identity') == identity and not named.get('automatic') and not path.parent.name.startswith('recovery-'):
                        label = path.parent.name
                        break
                except SafetyError:
                    continue
        # Reuse an email only when its public account UUID matches Desktop exactly.
        path = self.env.home / '.claude.json'
        if path.exists():
            try:
                account = read_json(path).get('oauthAccount', {})
            except SafetyError:
                account = {}
            if isinstance(account, dict) and account.get('accountUuid') == identity:
                email = account.get('emailAddress')
                if isinstance(email, str) and '@' in email and len(email) <= 320 and not any(ord(c) < 32 for c in email):
                    label = email
        item = {'profile': root.name, 'label': label}
        if previous != item:
            tracked['accounts'][identity] = item
            write_json(self.env.store / 'tracked.json', tracked)

    def _cookie_fingerprint(self, path):
        # Last-access timestamps change during normal use; they do not change a login.
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
            columns = sorted(r[1] for r in db.execute('PRAGMA table_info(cookies)')
                             if r[1] not in ('last_access_utc', 'last_update_utc'))
            if not {'host_key', 'name', 'encrypted_value'}.issubset(columns):
                raise SafetyError('Claude cookie format was not recognized.')
            quoted = ','.join('"' + c.replace('"', '""') + '"' for c in columns)
            rows = sorted((repr(tuple(row)) for row in db.execute('SELECT ' + quoted + ' FROM cookies')))
        return hashlib.sha256(('\n'.join(rows)).encode()).hexdigest()

    def track_current(self):
        """Capture a consistent, opaque login without stopping or writing to Claude.

        Immutable revisions preserve older credentials; the small index selects the
        latest observed revision for each account. No Keychain or history access.
        """
        self.safe_path(self.env.data)
        self.safe_path(self.env.store)
        with locked(self.env.store):
            if self.pending():
                return
            config = read_json(self.env.config)
            fields = self.auth(config)
            if any(k.startswith('oauth:tokenCache') and k not in AUTH_KEYS for k in config):
                return
            version = self.version()
            self.safe_path(self.env.config)
            cookies = self.env.data / 'Cookies'
            self.safe_path(cookies)
            # SQLite's read-only backup includes committed WAL contents while Claude runs.
            staging = Path(tempfile.mkdtemp(prefix='.tracking-', dir=self.env.store))
            try:
                snapshot = staging / 'Cookies'
                self._snapshot_cookies(snapshot)
                self.check_cookies(snapshot)
                if self.auth(read_json(self.env.config)) != fields or self.version() != version:
                    return  # Login changed during capture; the next poll tries again.
                fingerprint = hashlib.sha256((json.dumps({'fields': fields, 'version': version}, sort_keys=True) + self._cookie_fingerprint(snapshot)).encode()).hexdigest()
                try:
                    remembered = self._tracked()['accounts'].get(fields['lastKnownAccountUuid'], {})
                    prior, meta, _ = self.capsule(remembered.get('profile', ''))
                    if meta.get('fingerprint') == fingerprint:
                        self._remember(prior, config)
                        return
                except (SafetyError, OSError):
                    pass
                name = 'auto-' + fingerprint[:48]
                root = self.profile_dir(name)
                if root.exists():
                    try:
                        self.capsule(name)
                    except (SafetyError, OSError):
                        # Keep damaged revisions too; publish a separate intact copy.
                        name = 'auto-' + fingerprint[:40] + '-' + uuid.uuid4().hex[:8]
                        root = self.profile_dir(name)
                if not root.exists():
                    write_json(staging / 'auth.json', fields)
                    write_json(staging / 'profile.json', {'schema': 1, 'name': name,
                        'identity': fields['lastKnownAccountUuid'], 'machine': self.env.machine,
                        'version': version, 'automatic': True, 'fingerprint': fingerprint, 'saved': datetime.now(timezone.utc).isoformat(),
                        'auth_sha256': digest(staging / 'auth.json'), 'cookies_sha256': digest(snapshot)})
                    private_dir(root.parent)
                    os.rename(staging, root)
                self._remember(root, config)
            finally:
                if staging.exists():
                    shutil.rmtree(staging)  # Only our unpublished temporary snapshot.

    def save(self, name):
        with locked(self.env.store):
            config = self.guard()
            self._capture(name_checked(name), config)
            return {'message': 'Claude login saved. Tokens remain encrypted. Reopen Claude to check the account.'}

    def switch(self, name):
        return self._change_login(name_checked(name))

    def begin_login(self):
        # Clear only the backed-up login files. Native sign-out clears additional
        # layout/storage; keeping those in place preserves the user's local setup.
        return self._change_login(None)

    def sync_history(self):
        with locked(self.env.store):
            config = self.guard()
            identity = self.auth(config)['lastKnownAccountUuid']
            root = self.history.prepare(identity, identity)
            self.history.apply(root)
            return {'message': 'Claude Code history is ready.', 'history_transaction': str(root) if root else None}

    def _change_login(self, name):
        with locked(self.env.store):
            config = self.guard()
            signed_in = any(config.get(k) for k in AUTH_KEYS if k != 'lastKnownAccountUuid')
            if signed_in:
                self.auth(config)
            root, profile, fields = self.capsule(name) if name is not None else (None, {}, {})
            # Always capture fresh outgoing credentials, even if the live login was never named.
            recovery_name = 'recovery-' + datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-') + uuid.uuid4().hex[:6]
            if signed_in:
                outgoing = self._capture(recovery_name, config)
                self._remember(outgoing, config)
            history = self.history.prepare(profile['identity'], config.get('lastKnownAccountUuid')) if name is not None else None
            transaction = private_dir(self.env.store / 'transactions' / uuid.uuid4().hex)
            paths = [self.env.config] + [self.env.data / n for n in COOKIE_FILES]
            before = {}
            for p in paths:
                self.safe_path(p)
                if p.exists():
                    atomic(transaction / p.name, p.read_bytes())
                    before[p.name] = digest(p)
                else:
                    before[p.name] = None
            journal = {'phase': 'prepared', 'before': before, 'target': name, 'outgoing': recovery_name,
                       'version': self.version(), 'machine': self.env.machine,
                       'history_transaction': str(history) if history else None}
            write_json(transaction / 'journal.json', journal)
            started = False
            try:
                self.stopped()
                if read_json(transaction / 'config.json') != config:
                    raise SafetyError('Claude data changed before the switch. Retry after closing Claude.')
                if any((digest(p) if p.exists() else None) != before[p.name] for p in paths):
                    raise SafetyError('Claude data changed before the switch. Retry after closing Claude.')
                result = dict(config)
                for key in AUTH_KEYS:
                    result.pop(key, None)
                result.update(fields)
                started = True
                write_json(self.env.config, result)
                self.stopped()
                if root is not None:
                    atomic(self.env.data / 'Cookies', (root / 'Cookies').read_bytes())
                for p in paths[2:] if root is not None else paths[1:]:
                    self.stopped()
                    if p.exists():
                        p.unlink()  # Only cookie sidecars, byte-preserved in this transaction.
                self.stopped()
                self.history.apply(history)
                journal['phase'] = 'complete'
                write_json(transaction / 'journal.json', journal)
                return {'message': 'Sign in through Claude using your existing browser session.' if name is None else 'Claude login changed.', 'transaction': transaction.name}
            except BaseException:
                if not started:
                    journal['phase'] = 'cancelled'
                    write_json(transaction / 'journal.json', journal)
                    raise
                journal['phase'] = 'needs-recovery'
                write_json(transaction / 'journal.json', journal)
                try:
                    self._rollback(transaction, journal)
                except BaseException:
                    raise SafetyError('Claude changed or reopened during the switch. Quit it, then use Undo Last Switch. Recovery files are retained.')
                raise

    def _rollback(self, root, journal):
        self.stopped()
        self.safe_path(self.env.data)
        if journal.get('phase') != 'complete' and journal.get('history_transaction'):
            self.history.rollback(Path(journal['history_transaction']))
        for name, expected in journal['before'].items():
            if name not in ('config.json',) + COOKIE_FILES:
                raise SafetyError('Unknown recovery file.')
            if expected is not None and digest(root / name) != expected:
                raise SafetyError('Recovery file verification failed.')
        for name, expected in journal['before'].items():
            if name not in ('config.json',) + COOKIE_FILES:
                raise SafetyError('Unknown recovery file.')
            path = self.env.data / name
            self.safe_path(path)
            self.stopped()
            if expected is None:
                if path.exists():
                    path.unlink()
            else:
                if digest(root / name) != expected:
                    raise SafetyError('Recovery file verification failed.')
                # Preserve preference edits made after a completed switch.
                if name == 'config.json':
                    saved = read_json(root / name)
                    current = read_json(path)
                    for k in AUTH_KEYS:
                        current.pop(k, None)
                        if k in saved:
                            current[k] = saved[k]
                    write_json(path, current)
                else:
                    atomic(path, (root / name).read_bytes())
        journal['phase'] = 'rolled-back'
        write_json(root / 'journal.json', journal)

    def undo(self):
        with locked(self.env.store):
            self.stopped()
            self.compatible()
            items = sorted((self.env.store / 'transactions').glob('*/journal.json'), key=lambda p: p.stat().st_mtime_ns, reverse=True)
            if not items:
                raise SafetyError('There is no Claude switch to undo.')
            path = items[0]
            journal = read_json(path)
            if journal.get('phase') not in ('prepared', 'needs-recovery', 'complete'):
                raise SafetyError('The last Claude switch was already undone.')
            version = self.version()
            if journal.get('machine') != self.env.machine:
                raise SafetyError('Recovery belongs to a different Mac/user.')
            saved = read_json(path.parent / 'config.json')
            if any(k.startswith('oauth:tokenCache') and k not in AUTH_KEYS for k in saved):
                raise SafetyError('Recovery authentication format was not recognized.')
            if any(saved.get(k) for k in AUTH_KEYS[:2]):
                self.auth(saved)
            # Save current credentials before an explicit undo too.
            current = read_json(self.env.config)
            if journal['phase'] == 'complete' and any(current.get(k) for k in AUTH_KEYS if k != 'lastKnownAccountUuid'):
                self._capture('recovery-undo-' + uuid.uuid4().hex[:10], current)
                previous = read_json(path.parent / 'config.json').get('lastKnownAccountUuid')
                history = self.history.prepare(previous, current.get('lastKnownAccountUuid')) if previous else None
                self.history.apply(history)
            self._rollback(path.parent, journal)
            return {'message': 'Previous Claude login restored. All recovery snapshots are kept.'}

    def status(self):
        # Capture is allowed during pending updates: it only reads Claude and saves
        # encrypted bytes privately. Applying any login still uses compatibility guards.
        try:
            self.track_current()
        except (SafetyError, OSError, sqlite3.Error):
            pass  # Busy/changing/signed-out logins retry quietly; saved accounts remain.
        blockers = []
        current = ''
        try:
            config = read_json(self.env.config)
            current = config.get('lastKnownAccountUuid', '')
        except SafetyError as e:
            blockers.append(str(e))
        for check in (self.compatible,):
            try:
                check()
            except (SafetyError, OSError) as e:
                blockers.append(str(e))
        pending = bool(self.pending())
        if pending:
            blockers.insert(0, 'An interrupted switch needs recovery. Use Undo Claude Switch.')
        profiles = []
        active = ''
        try:
            tracked = self._tracked()['accounts']
        except SafetyError:
            tracked = {}
        candidates = []
        for identity, item in tracked.items():
            try:
                name = name_checked(item['profile'])
                m = read_json(self.profile_dir(name) / 'profile.json')
                if m.get('identity') == identity and m.get('machine') == self.env.machine:
                    candidates.append((name, m, item.get('label', name)))
            except (SafetyError, KeyError, TypeError):
                continue
        # The immutable snapshots are also a fallback if the index is missing or
        # damaged. Recover the newest observed login per account without extra rows.
        fallback = []
        for path in (self.env.store / 'profiles').glob('*/profile.json'):
            try:
                m = read_json(path)
                if m.get('machine') != self.env.machine:
                    continue
                name = name_checked(path.parent.name)
                label = ('Claude ' + str(m.get('identity', ''))[:8]) if m.get('automatic') or name.startswith('recovery-') else name
                fallback.append((name, m, label))
            except SafetyError:
                continue
        fallback.sort(key=lambda item: str(item[1].get('saved', '')), reverse=True)
        candidates.extend(fallback)
        seen = set()
        for name, m, label in candidates:
            identity = m.get('identity', '')
            if not identity or identity in seen:
                continue
            seen.add(identity)
            profiles.append({'name': name, 'display_name': label, 'identity': identity, 'quota': '', 'quota_detail': ''})
            if identity == current:
                active = name
        profiles.sort(key=lambda p: p['display_name'].casefold())
        history_pending = False
        if current and not blockers:
            try:
                # An external CLI switch may be publishing history while the
                # menu polls. Do not mistake its live journal for a crashed run.
                with locked(self.env.store):
                    history_pending = self.history.initial_sync_needed(current)
            except (SafetyError, OSError) as e:
                blockers.append(str(e))
        return {'provider': 'anthropic', 'title': 'Anthropic · Claude', 'profiles': profiles, 'active': active,
                'ready': not blockers and not pending, 'pending': pending, 'blockers': blockers,
                'history_pending': history_pending,
                'message': 'Switch accounts with the same local Code chats and progress. Accounts are saved automatically.'}
