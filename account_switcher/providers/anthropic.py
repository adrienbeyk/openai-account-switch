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
from .. import backup, side, usage
from concurrent.futures import ThreadPoolExecutor
from ..claude_history import UUID, CodeHistory, share_chats
from ..common import SafetyError, atomic, digest, locked, name_checked, private_dir, read_json, trash, write_json

AUTH_KEYS = ('oauth:tokenCache', 'oauth:tokenCacheV2', 'lastKnownAccountUuid')
COOKIE_FILES = ('Cookies', 'Cookies-journal', 'Cookies-wal', 'Cookies-shm')
SESSION_COOKIES = ('sessionKey', 'sessionKeyV2', 'sessionKeyV3', 'sessionKeyV2.0', 'sessionKeyV3.0')
KEEP_SNAPSHOTS = 3
KEEP_HISTORY = 5
BUSY = object()
LAYOUT_KEYS = ('code-projects-order.',)
# Settings that loosen or record permission checks. A side copy keeps its own.
GUARDED = ('permission', 'perm-mode', 'bypass', 'auto-mode', 'trusted', 'danger', 'allowlist')


def guarded(key):
    return any(word in key.lower() for word in GUARDED)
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

    @property
    def side_root(self):
        """Side-by-side copies: one data folder per account, beside Claude's own."""
        return self.home / 'Library/Application Support/Claude-Side'


CANONICAL_DATA = str(Path.home() / 'Library/Application Support/Claude')
OTHER_COPY = re.compile(r'--user-data-dir=(.+?)(?= --|$)')


def other_copy(args):
    """True for a Claude copy started with its own data folder (see docs/PROVIDERS.md)."""
    m = OTHER_COPY.search(args or '')
    return bool(m) and os.path.normpath(m.group(1).strip().strip('"')) != os.path.normpath(CANONICAL_DATA)


def limit_checks():
    """Claude Code limit checks this app runs with its own CLAUDE_CONFIG_DIR.

    They may use Desktop's bundled runtime but never touch Desktop's data, so
    they must not count as Claude running.
    """
    marker = ' CLAUDE_CONFIG_DIR=' + str(Path.home() / '.ai-account-switcher/anthropic/usage') + '/'
    out = subprocess.run(['/bin/ps', '-E', '-xww', '-o', 'pid=,command='], capture_output=True, text=True).stdout
    return {int(line.split(None, 1)[0]) for line in out.splitlines()
            if marker in line and line.split(None, 1)[0].isdigit()}


def running_processes(include_terminal=False):
    text = subprocess.check_output(['/bin/ps', '-axww', '-o', 'pid=,comm='], text=True)
    args = {}
    for line in subprocess.check_output(['/bin/ps', '-axww', '-o', 'pid=,args='], text=True).splitlines():
        fields = line.strip().split(None, 1)
        if len(fields) == 2:
            args[fields[0]] = fields[1]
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
        if other_copy(args.get(fields[0], '')):
            continue  # A second Claude with its own data folder owns none of this data.
        if exe.startswith('/Applications/Claude.app/Contents/') or ('/Library/Application Support/Claude/claude-code/' in exe and '/claude.app/Contents/MacOS/' in exe):
            found.append(int(fields[0]))
        elif include_terminal and ('/.local/share/claude/versions/' in exe or exe.endswith('/bin/claude') or '/@anthropic-ai/claude-code/' in exe):
            found.append(int(fields[0]))
    if found:
        ours = limit_checks()
        found = [p for p in found if p not in ours]
    return found


class Anthropic:
    def __init__(self, environment=None, processes=running_processes, copies=None, launcher=None, quitter=None):
        self.env = environment or Environment.local()
        self.processes = processes
        self._copies = copies or (lambda: side.copies(self.env.app, self.env.side_root) if self.env.side_root.is_dir() else {})
        self._launch = launcher or side.launch
        self._quit = quitter or side.quit_copy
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
                count = db.execute('SELECT count(*) FROM cookies WHERE name IN (%s) AND length(encrypted_value)>0' % ','.join('?' * len(SESSION_COOKIES)), SESSION_COOKIES).fetchone()[0]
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

    def _snapshot_cookies(self, snapshot, data=None):
        source_path = (data or self.env.data) / 'Cookies'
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
        # Only the sign-in cookies identify a login. Other cookies (bot checks,
        # analytics, preferences) rotate constantly; hashing them made 99.6% of
        # saved copies identical logins (measured 2026-12-14).
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
            columns = {r[1] for r in db.execute('PRAGMA table_info(cookies)')}
            if not {'host_key', 'name', 'encrypted_value'}.issubset(columns):
                raise SafetyError('Claude cookie format was not recognized.')
            rows = sorted(repr(tuple(row)) for row in db.execute(
                'SELECT host_key, name, encrypted_value FROM cookies WHERE name IN (%s)' % ','.join('?' * len(SESSION_COOKIES)),
                SESSION_COOKIES))
        return hashlib.sha256(('\n'.join(rows)).encode()).hexdigest()

    def track_current(self, data=None):
        """Capture a consistent, opaque login without stopping or writing to Claude.

        Immutable revisions preserve older credentials; the small index selects the
        latest observed revision for each account. No Keychain or history access.
        `data` is a side-by-side copy's folder; the default is Claude's own.
        """
        with locked(self.env.store):
            self._track(data)

    def _track(self, data=None):
        """True once the folder's current login is saved; False when it must wait."""
        data = data or self.env.data
        config_path = data / 'config.json'
        self.safe_path(data)
        self.safe_path(self.env.store)
        if True:
            if self.pending():
                return False
            config = read_json(config_path)
            fields = self.auth(config)
            if any(k.startswith('oauth:tokenCache') and k not in AUTH_KEYS for k in config):
                return False
            version = self.version()
            self.safe_path(config_path)
            cookies = data / 'Cookies'
            self.safe_path(cookies)
            # SQLite's read-only backup includes committed WAL contents while Claude runs.
            staging = Path(tempfile.mkdtemp(prefix='.tracking-', dir=self.env.store))
            try:
                snapshot = staging / 'Cookies'
                self._snapshot_cookies(snapshot, data)
                self.check_cookies(snapshot)
                if self.auth(read_json(config_path)) != fields or self.version() != version:
                    return False  # Login changed during capture; the next poll tries again.
                fingerprint = hashlib.sha256((json.dumps({'fields': fields, 'version': version}, sort_keys=True) + self._cookie_fingerprint(snapshot)).encode()).hexdigest()
                try:
                    remembered = self._tracked()['accounts'].get(fields['lastKnownAccountUuid'], {})
                    prior, meta, _ = self.capsule(remembered.get('profile', ''))
                    if meta.get('fingerprint') == fingerprint:
                        self._remember(prior, config)
                        return True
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
                self._prune_quietly(snapshots=True)
                return True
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

    def _newest(self, name):
        """The newest saved login for the account `name` belongs to.

        A side-by-side copy keeps renewing its account's login, so the name the
        panel saw a minute ago may already hold a used-up refresh token.
        """
        try:
            identity = read_json(self.profile_dir(name) / 'profile.json').get('identity')
            latest = self._tracked()['accounts'].get(identity, {}).get('profile')
            if latest and latest != name:
                self.capsule(latest)
                return latest
        except (SafetyError, OSError):
            pass
        return name

    def _change_login(self, name):
        with locked(self.env.store):
            config = self.guard()
            signed_in = any(config.get(k) for k in AUTH_KEYS if k != 'lastKnownAccountUuid')
            if signed_in:
                self.auth(config)
            if name is not None:
                running = self.side_open()
                self._sync_sides(running)
                name = self._newest(name)
                if read_json(self.profile_dir(name) / 'profile.json').get('identity') in running:
                    raise SafetyError('This account is open side by side. Close that copy first, then switch.')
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
                if name is not None:
                    self.stopped()
                    self._carry_layout(config.get('lastKnownAccountUuid'), profile.get('identity'), transaction, journal)
                journal['phase'] = 'complete'
                write_json(transaction / 'journal.json', journal)
                result = {'message': 'Sign in through Claude using your existing browser session.' if name is None else 'Claude login changed.', 'transaction': transaction.name}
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
            # Tidying old records never affects a finished switch.
            self._prune_quietly()
            return result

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
        if journal.get('layout'):
            try:
                self._restore_layout(root, journal['layout'])
            except (SafetyError, OSError, ValueError, KeyError, TypeError, AttributeError):
                pass  # The login is restored; a sidebar order is not worth blocking recovery.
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
            prior = saved.get('lastKnownAccountUuid')
            if prior and prior in self.side_open():
                raise SafetyError('That account is open side by side. Close that copy first, then undo.')
            if prior and self._renewed_since(prior, saved, (path.parent / 'config.json').stat().st_mtime):
                # The switch record holds a login the side copy has since renewed (and
                # spent); restoring it would sign Claude out. Switch uses the newest one.
                raise SafetyError('That account was used side by side after the switch. Use Switch to go back to it.')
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
            self._prune_quietly()
            return {'message': 'Previous Claude login restored. Recent recovery snapshots are kept.'}

    def _renewed_since(self, identity, config, since):
        """True when an account's newest saved login differs from `config` and was
        saved after `since` (a side-by-side copy renewed it). Callers hold the lock."""
        self._sync_sides()
        try:
            name = self._tracked()['accounts'].get(identity, {}).get('profile')
            if not name:
                return False
            _, meta, fields = self.capsule(name)
            saved = datetime.fromisoformat(meta.get('saved', '')).timestamp()
        except (SafetyError, OSError, ValueError, TypeError):
            return False
        return saved > since and any(fields.get(k) != config.get(k) for k in AUTH_KEYS)

    # ---- retention -------------------------------------------------------
    def _retire(self, paths, label):
        """Move superseded private copies to one folder in the Trash (never deleted here)."""
        paths = [p for p in paths if p.exists() and not p.is_symlink()]
        if not paths:
            return None
        holder = private_dir(self.env.store / ('.retired-' + uuid.uuid4().hex[:8]))
        for p in paths:
            os.rename(p, holder / p.name)
        return trash(holder, label, self.env.home)

    def _prune_quietly(self, snapshots=False):
        """Best-effort tidying: a failure here must never undo or fail real work."""
        try:
            for leftover in self.env.store.glob('.retired-*'):
                if leftover.is_dir() and not leftover.is_symlink():
                    trash(leftover, 'AI Subscription Manager - older Claude copies', self.env.home)
            # Callers hold the store lock.
            self._prune_snapshots() if snapshots else self._prune_history()
        except Exception:
            pass  # Includes a stuck Trash request; the next tidy retries.

    def _prune_snapshots(self):
        """Keep the newest copies of each login; older ones hold rotated, unusable tokens."""
        try:
            keep = {item.get('profile') for item in self._tracked()['accounts'].values()}
        except SafetyError:
            return  # Index damaged: keep everything until it is repaired.
        groups = {}
        for path in (self.env.store / 'profiles').glob('*/profile.json'):
            name = path.parent.name
            if not (name.startswith('auto-') or name.startswith('recovery-')):
                continue  # Named profiles are the user's own and are never pruned.
            try:
                m = read_json(path)
            except SafetyError:
                continue
            kind = 'auto' if name.startswith('auto-') else 'recovery'
            groups.setdefault((kind, m.get('identity', '')), []).append((str(m.get('saved', '')), path.parent))
        stale = []
        for (kind, _), items in groups.items():
            items.sort(reverse=True)
            limit = KEEP_SNAPSHOTS if kind == 'auto' else KEEP_SNAPSHOTS * 3
            stale += [p for _, p in items[limit:] if p.name not in keep]
        if stale:
            self._retire(stale, 'AI Subscription Manager - older Claude login copies')

    def _prune_history(self):
        """Keep the newest few finished switch records and their verified backups."""
        for root, keep in ((self.history.store / 'transactions', KEEP_HISTORY), (self.env.store / 'transactions', KEEP_HISTORY * 4)):
            done = []
            for j in root.glob('*/journal.json'):
                try:
                    journal = read_json(j)
                except SafetyError:
                    continue
                if journal.get('phase') in ('complete', 'rolled-back', 'cancelled'):
                    done.append((j.stat().st_mtime_ns, j.parent, journal))
            done.sort(key=lambda x: x[0], reverse=True)
            stale = []
            for _, folder, journal in done[keep:]:
                stale.append(folder)
                saved = Path(journal.get('backup') or '')
                if saved.parent == self.history.store / 'backups':
                    stale.append(saved)
            if stale:
                self._retire(stale, 'AI Subscription Manager - older Claude switch backups')

    # ---- sidebar layout follows the user --------------------------------------
    def _layout_file(self):
        return self.env.data / 'claude_desktop_config.json'

    def _carry_layout(self, outgoing, target, transaction, journal):
        """Project order and sections are stored per account; carry the outgoing ones.

        The target's previous values are journaled before the file changes, so
        Undo or recovery can always put them back.
        """
        p = self._layout_file()
        if not outgoing or not target or outgoing == target or not p.exists():
            return None
        self.safe_path(p)
        raw = p.read_bytes()
        try:
            data = json.loads(raw)
            prefs = data['preferences']['epitaxyPrefs']
        except (ValueError, KeyError, TypeError):
            return None
        if not isinstance(prefs, dict):
            return None
        before = {'order': prefs.get('code-projects-order.' + target),
                  'sections': (prefs.get('dframe-code-sections') or {}).get(target) if isinstance(prefs.get('dframe-code-sections'), dict) else None}
        changed = False
        order = prefs.get('code-projects-order.' + outgoing)
        if isinstance(order, list) and before['order'] != order:
            prefs['code-projects-order.' + target] = list(order)
            changed = True
        sections = prefs.get('dframe-code-sections')
        if isinstance(sections, dict) and isinstance(sections.get(outgoing), dict) and sections.get(target) != sections[outgoing]:
            sections[target] = json.loads(json.dumps(sections[outgoing]))
            changed = True
        if not changed:
            return None
        atomic(transaction / 'claude_desktop_config.json', raw)
        journal['layout'] = {'target': target, 'before': before}
        write_json(transaction / 'journal.json', journal)
        atomic(p, json.dumps(data, indent=2, ensure_ascii=False).encode())
        return journal['layout']

    def _restore_layout(self, root, layout):
        p = self._layout_file()
        if not p.exists():
            return
        self.safe_path(p)
        data = json.loads(p.read_bytes())
        prefs = data.get('preferences', {}).get('epitaxyPrefs')
        if not isinstance(prefs, dict):
            return
        target, before = layout['target'], layout.get('before', {})
        if before.get('order') is None:
            prefs.pop('code-projects-order.' + target, None)
        else:
            prefs['code-projects-order.' + target] = before['order']
        sections = prefs.get('dframe-code-sections')
        if isinstance(sections, dict):
            if before.get('sections') is None:
                sections.pop(target, None)
            else:
                sections[target] = before['sections']
        atomic(p, json.dumps(data, indent=2, ensure_ascii=False).encode())

    # ---- side by side ---------------------------------------------------------
    def side_dir(self, identity):
        uuid.UUID(identity)
        return self.env.side_root / identity[:8]

    def _side_registry(self):
        p = self.env.store / 'side.json'
        try:
            data = read_json(p) if p.exists() else {}
        except SafetyError:
            return {}
        return {k: v for k, v in data.items() if isinstance(v, dict) and re.fullmatch(r'[0-9a-f]{8}', k)}

    def _profile_for(self, identity):
        """The saved login to use for an account: the index's, else its newest copy."""
        latest = self._tracked()['accounts'].get(identity, {}).get('profile')
        if latest:
            return latest
        found = []
        for path in (self.env.store / 'profiles').glob('*/profile.json'):
            try:
                m = read_json(path)
            except SafetyError:
                continue
            if m.get('identity') == identity and m.get('machine') == self.env.machine:
                found.append((str(m.get('saved', '')), path.parent.name))
        if not found:
            raise SafetyError('Unknown Claude account.')
        return max(found)[1]

    def _side_identity(self, folder):
        """The account signed in to a side copy's folder (its own record first)."""
        try:
            identity = read_json(folder / 'config.json').get('lastKnownAccountUuid')
            uuid.UUID(identity)
            return identity
        except (SafetyError, ValueError, TypeError, AttributeError):
            return self._side_registry().get(folder.name, {}).get('identity')

    def side_open(self):
        """{account: main pids} for side-by-side copies that are running."""
        found = {}
        for name, pids in self._copies().items():
            identity = self._side_identity(self.env.side_root / name)
            if identity:
                found[identity] = pids
        return found

    def _main_namespace(self):
        """Claude's own Code chat folder for the account it is using."""
        try:
            identity = read_json(self.env.config).get('lastKnownAccountUuid')
            return self.history.namespace(identity) if identity else None
        except (SafetyError, OSError, ValueError):
            return None

    def _side_namespace(self, folder, identity):
        """A side copy's Code chat folder (account, then organization)."""
        root = folder / 'claude-code-sessions' / identity
        own = [d for d in root.glob('*') if UUID.fullmatch(d.name) and d.is_dir() and not d.is_symlink()]
        if own:
            return own[0] if len(own) == 1 else None  # Several organizations: leave it alone.
        try:
            known = [d for d in self.history.namespaces() if d.parent.name == identity]
        except SafetyError:
            return None
        return root / known[0].name if len(known) == 1 else None

    def _share_chats(self, folder, identity, opening=False):
        """Both windows list the same Code chats. Transcripts are already shared,
        so a chat continued in either window picks up from its latest turn.
        Opening a copy brings in every chat (newer copies win); while either
        window runs, chats started in one are added to the other. Callers hold
        the store lock. Returns how many records were written."""
        main, mine = self._main_namespace(), self._side_namespace(folder, identity)
        if main is None or mine is None:
            return 0
        self.safe_path(main)
        self.safe_path(mine)
        if opening:
            return share_chats(main, mine, replace_older=True)
        return share_chats(main, mine) + share_chats(mine, main)

    def _share_settings(self, folder, identity):
        """Give a closed side copy Claude's own app and Code preferences.

        Per-account values (project order, sections and the like) follow the
        account Claude is using. Permission and trust settings are never copied:
        the copy keeps whatever it has, so it never runs with fewer checks than
        its own settings say. Callers hold the store lock. Returns True if written.
        """
        source = self._layout_file()
        if not source.exists():
            return False
        self.safe_path(source)
        try:
            main = json.loads(source.read_bytes())
        except ValueError:
            return False
        prefs = main.get('preferences') if isinstance(main, dict) else None
        if not isinstance(prefs, dict):
            return False
        target = folder / 'claude_desktop_config.json'
        self.safe_path(target)
        try:
            mine = read_json(target) if target.exists() else {}
        except SafetyError:
            mine = {}
        mine = mine if isinstance(mine, dict) else {}
        own = mine.get('preferences') if isinstance(mine.get('preferences'), dict) else {}
        copy = lambda value: json.loads(json.dumps(value))
        out = {k: copy(v) for k, v in prefs.items() if k != 'epitaxyPrefs' and not guarded(k)}
        out.update({k: v for k, v in own.items() if k != 'epitaxyPrefs' and guarded(k)})
        theirs = prefs.get('epitaxyPrefs') if isinstance(prefs.get('epitaxyPrefs'), dict) else {}
        kept = own.get('epitaxyPrefs') if isinstance(own.get('epitaxyPrefs'), dict) else {}
        code = {k: copy(v) for k, v in theirs.items() if not guarded(k)}
        current = read_json(self.env.config).get('lastKnownAccountUuid')
        if current and current != identity:
            for k, v in theirs.items():
                if k.endswith('.' + current) and not guarded(k):
                    code[k[:-len(current)] + identity] = copy(v)
            sections = code.get('dframe-code-sections')
            if isinstance(sections, dict) and current in sections:
                sections[identity] = copy(sections[current])
        code.update({k: v for k, v in kept.items() if guarded(k)})
        out['epitaxyPrefs'] = code
        merged = {**{k: v for k, v in mine.items() if k != 'preferences'},
                  **{k: copy(v) for k, v in main.items() if k != 'preferences'}, 'preferences': out}
        atomic(target, json.dumps(merged, indent=2, ensure_ascii=False).encode())
        return True

    def _chat_title(self, chat):
        """The title of the chat a Claude Code process continues, if known."""
        main = self._main_namespace()
        for path in (sorted(main.glob('local_*.json')) if main else []):
            try:
                row = read_json(path)
            except SafetyError:
                continue
            if chat in (row.get('cliSessionId'), row.get('lastAssistantCliSessionId')):
                return row.get('title') or None
        return None

    def _sync_sides(self, running=None):
        """A side copy renews its account's login while it runs. Save it while it
        runs and once more after it closes, so the newest login is never lost,
        and keep both windows' chat lists in step. Callers hold the store lock."""
        running = self.side_open() if running is None else running
        registry = self._side_registry()
        changed = False
        for name, item in registry.items():
            folder = self.env.side_root / name
            identity = self._side_identity(folder)
            live = identity in running
            if not live and item.get('synced'):
                continue
            try:
                saved = self._track(folder)
            except (SafetyError, OSError, sqlite3.Error):
                continue  # Busy or signed out: retried on the next refresh.
            try:
                if identity:
                    self._share_chats(folder, identity)
            except (SafetyError, OSError):
                pass  # The chat lists catch up on the next refresh.
            if not live and saved:
                item['synced'] = True
                changed = True
        if changed:
            write_json(self.env.store / 'side.json', registry)

    def open_side(self, identity):
        """One more Claude window, signed in to a saved account Claude is not using.

        The copy gets its own data folder, seeded with that account's saved login
        (encrypted settings and cookies), so no new sign-in is needed.
        """
        uuid.UUID(identity)
        with locked(self.env.store):
            self.safe_path(self.env.store)
            if self.pending():
                raise SafetyError('An interrupted switch needs recovery first. Use Undo.')
            config = self.compatible()
            if identity == config.get('lastKnownAccountUuid'):
                raise SafetyError('Claude is using this account. Pick another account to open side by side.')
            running = self.side_open()
            label = self._tracked()['accounts'].get(identity, {}).get('label') or 'Claude ' + identity[:8]
            if identity in running:
                return {'message': '%s is already open side by side.' % label}
            self._sync_sides(running)
            root, _, fields = self.capsule(self._profile_for(identity))
            folder = self.side_dir(identity)
            self.safe_path(folder)
            if folder.name in self._copies():
                raise SafetyError('A side-by-side copy is still using that folder. Close it first.')
            private_dir(folder)
            side_config = read_json(folder / 'config.json') if (folder / 'config.json').exists() else {}
            for k in AUTH_KEYS:
                side_config.pop(k, None)
            side_config.update(fields)
            write_json(folder / 'config.json', side_config)
            # Replace the cookie database's contents in place; SQLite keeps its own
            # journal files consistent. Tokens stay encrypted for this Mac's Keychain.
            with closing(sqlite3.connect((root / 'Cookies').as_uri() + '?mode=ro', uri=True)) as source:
                with closing(sqlite3.connect(str(folder / 'Cookies'))) as target:
                    source.backup(target)
            (folder / 'Cookies').chmod(0o600)
            try:
                self._share_settings(folder, identity)
            except (SafetyError, OSError, ValueError):
                pass  # The copy still opens with its own settings.
            try:
                chats = self._share_chats(folder, identity, opening=True)
            except (SafetyError, OSError):
                chats = 0  # The copy still opens; its chat list fills on the next refresh.
            registry = self._side_registry()
            registry[folder.name] = {'identity': identity, 'synced': False,
                                     'opened': datetime.now(timezone.utc).isoformat()}
            write_json(self.env.store / 'side.json', registry)
            try:
                self._launch(self.env.app, folder)
            except (OSError, subprocess.SubprocessError):
                raise SafetyError('Claude could not be started. Check that it is in Applications.')
            return {'message': 'Opened %s side by side.' % label, 'chats': chats}

    def close_side(self, identity):
        uuid.UUID(identity)
        pids = self.side_open().get(identity, [])
        if pids and not self._quit(pids):
            raise SafetyError('The side-by-side copy did not close. Quit it from its own menu.')
        with locked(self.env.store):
            self._sync_sides()
        return {'message': 'Closed the side-by-side copy.' if pids else 'It was not open.'}

    # ---- plan, limits and email ---------------------------------------------
    def usage_dir(self, identity):
        uuid.UUID(identity)
        return self.env.store / 'usage' / identity

    def _usage_signed_in(self, identity):
        d = self.usage_dir(identity)
        try:
            account = read_json(d / '.claude.json').get('oauthAccount', {})
        except SafetyError:
            return {}
        return account if isinstance(account, dict) and account.get('accountUuid') == identity else {}

    def refresh_usage(self, force=False, only=None):
        cache = usage.Cache(self.env.home / '.ai-account-switcher' / 'usage.json')
        try:
            identities = list(self._tracked()['accounts'])
        except SafetyError:
            identities = []
        try:
            current = read_json(self.env.config).get('lastKnownAccountUuid')
        except SafetyError:
            current = None
        todo = []
        for identity in identities:
            if (only and identity != only) or not self._usage_signed_in(identity):
                continue
            entry = cache.get('anthropic', identity) or {}
            ttl = usage.CACHE_TTL_ACTIVE if identity == current else usage.CACHE_TTL_OTHER
            if force or usage.now() - entry.get('checked', 0) > ttl:
                todo.append(identity)
        if not todo:
            return {'message': 'Claude limits are current.', 'checked': 0}
        cli = usage.claude_cli(self.env.home)
        with ThreadPoolExecutor(max_workers=4) as pool:
            readings = list(pool.map(lambda i: self._probe_claude(cli, i), todo))
        for identity, (reading, email) in zip(todo, readings):
            if reading is BUSY:
                continue  # A sign-in or another check is using this account's folder.

            def change(entry, reading=reading, email=email):
                entry['checked'] = usage.now()
                if email:
                    entry['email'] = email
                if reading:
                    entry.update({'windows': reading['windows'], 'at': usage.now(), 'source': 'live', 'needs_login': False})
                    if reading.get('plan'):
                        entry['plan'] = reading['plan']
                else:
                    entry['needs_login'] = True
            cache.update('anthropic', identity, change)
        return {'message': 'Claude limits updated.', 'checked': len(todo)}

    def _probe_claude(self, cli, identity):
        d = self.usage_dir(identity)
        try:
            # One process per account folder at a time: a check never races a sign-in.
            with locked(d, what='Claude limits'):
                try:
                    reading = usage.probe_claude(cli, d)
                except (OSError, SafetyError):
                    reading = None
        except SafetyError:
            return BUSY, ''
        email = self._usage_signed_in(identity).get('emailAddress') or ''
        return reading, email if isinstance(email, str) else ''

    def usage_login(self, identity):
        """One normal Claude Code sign-in per account, kept in the switcher's own folder.

        It is a separate login from Claude Desktop's, so asking it for limits never
        touches the Desktop login. Claude Code keys its Keychain item to the folder.
        """
        try:
            tracked = self._tracked()['accounts']
        except SafetyError:
            tracked = {}
        if identity not in tracked:
            raise SafetyError('Unknown Claude account.')
        label = tracked[identity].get('label', '')
        d = private_dir(self.usage_dir(identity))
        cli = usage.claude_cli(self.env.home)
        env = usage.clean_env(('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'CLAUDE_CODE_OAUTH_TOKEN'))
        env['CLAUDE_CONFIG_DIR'] = str(d)
        argv = [cli, 'auth', 'login', '--claudeai']
        if '@' in label:
            argv += ['--email', label]
        with locked(d, wait=30, what='Claude limits'):
            try:
                subprocess.run(argv, env=env, cwd=str(d), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=900)
            except subprocess.TimeoutExpired:
                raise SafetyError('Sign-in timed out. Nothing was changed.')
            account = {}
            try:
                account = read_json(d / '.claude.json').get('oauthAccount', {}) or {}
            except SafetyError:
                pass
            got = account.get('accountUuid')
            if got != identity:
                subprocess.run([cli, 'auth', 'logout'], env=env, cwd=str(d), capture_output=True, timeout=60)
                if got:
                    raise SafetyError('That browser is signed in to a different Claude account. Sign in as %s and try again.' % (label or 'this account'))
                raise SafetyError('Sign-in was not completed. Nothing was changed.')
        usage.Cache(self.env.home / '.ai-account-switcher' / 'usage.json').drop('anthropic', identity)
        self.refresh_usage(force=True, only=identity)
        return {'message': 'Live usage is on for %s.' % (account.get('emailAddress') or label)}

    def remove(self, identity):
        with locked(self.env.store):
            config = read_json(self.env.config)
            if identity == config.get('lastKnownAccountUuid'):
                raise SafetyError('Switch to another account before removing this one.')
            uuid.UUID(identity)
            tracked = self._tracked()
            if self.pending():
                raise SafetyError('An interrupted switch needs recovery first.')
            stale = []
            for path in (self.env.store / 'profiles').glob('*/profile.json'):
                try:
                    if read_json(path).get('identity') == identity:
                        stale.append(path.parent)
                except SafetyError:
                    continue
            if identity not in tracked['accounts'] and not stale:
                raise SafetyError('Unknown Claude account.')
            if identity in self.side_open() or self.side_dir(identity).name in self._copies():
                raise SafetyError('Close its side-by-side copy before removing this account.')
            label = tracked['accounts'].get(identity, {}).get('label', 'Claude ' + identity[:8])
            d = self.usage_dir(identity)
            if d.exists():
                with locked(d, wait=30, what='Claude limits'):
                    try:
                        env = usage.clean_env(('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'CLAUDE_CODE_OAUTH_TOKEN'))
                        env['CLAUDE_CONFIG_DIR'] = str(d)
                        subprocess.run([usage.claude_cli(self.env.home), 'auth', 'logout'], env=env, cwd=str(d),
                                       capture_output=True, timeout=60)
                    except (OSError, SafetyError, subprocess.TimeoutExpired):
                        pass
                stale.append(d)
            # A side-by-side folder keeps its chats; only its copy of the login goes.
            folder = self.side_dir(identity)
            if (folder / 'config.json').is_file() and not folder.is_symlink():
                stale += [folder / n for n in COOKIE_FILES if (folder / n).exists()]
                side_config = read_json(folder / 'config.json')
                for k in AUTH_KEYS:
                    side_config.pop(k, None)
                write_json(folder / 'config.json', side_config)
            if tracked['accounts'].pop(identity, None) is not None:
                write_json(self.env.store / 'tracked.json', tracked)
            where = self._retire(stale, 'AI Subscription Manager - removed Claude login %s' % identity[:8])
            usage.Cache(self.env.home / '.ai-account-switcher' / 'usage.json').drop('anthropic', identity)
            return {'message': 'Removed %s. Its saved login is in the Trash; local Code chats stay.' % label,
                    'path': str(where) if where else ''}

    def status(self):
        # Capture is allowed during pending updates: it only reads Claude and saves
        # encrypted bytes privately. Applying any login still uses compatibility guards.
        try:
            self.track_current()
        except (SafetyError, OSError, sqlite3.Error):
            pass  # Busy/changing/signed-out logins retry quietly; saved accounts remain.
        running = {}
        try:
            with locked(self.env.store):
                running = self.side_open()
                self._sync_sides(running)
        except (SafetyError, OSError):
            pass
        try:
            if sum(1 for _ in zip(range(64), (self.env.store / 'profiles').glob('auto-*'))) >= 64:
                with locked(self.env.store):
                    self._prune_snapshots()
        except (SafetyError, OSError):
            pass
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
        if current and current in running:
            blockers.append('Claude and a side-by-side copy use the same account. Close one of them.')
        if running:
            try:
                twice = side.shared_chats(self.env.app, self.env.side_root)
            except (OSError, subprocess.SubprocessError):
                twice = []
            for chat in twice[:3]:
                title = self._chat_title(chat)
                blockers.append('%s is open in two Claude windows. Keep it open in one, or both will write to it.'
                                % ('“%s”' % title if title else 'A chat'))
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
        cached = (usage.Cache(self.env.home / '.ai-account-switcher' / 'usage.json').load() or {}).get('anthropic', {})
        desktop = usage.desktop_history(self.env.data)
        for name in self._side_registry():
            # Each side-by-side copy keeps its own usage record.
            for identity, observed in usage.desktop_history(self.env.side_root / name).items():
                if observed['at'] > desktop.get(identity, {}).get('at', 0):
                    desktop[identity] = observed
        seen = set()
        for name, m, label in candidates:
            identity = m.get('identity', '')
            if not identity or identity in seen:
                continue
            seen.add(identity)
            entry = cached.get(identity) or {}
            email = entry.get('email') or (label if '@' in label else '')
            windows, at, source = entry.get('windows'), entry.get('at'), entry.get('source', '')
            observed = desktop.get(identity)
            if observed and (not windows or observed['at'] > (at or 0)):
                windows, at, source = observed['windows'], observed['at'], 'app'
            windows = usage.settle(windows, at)
            signed = bool(self._usage_signed_in(identity))
            profiles.append({'name': name, 'display_name': email or label, 'identity': identity, 'email': email,
                             'plan': entry.get('plan', ''), 'windows': windows, 'usage_at': at, 'source': source,
                             'needs_login': not signed or bool(entry.get('needs_login')), 'limits_connected': signed,
                             'stale': usage.stale(at),
                             'active': identity == current, 'side': identity in running,
                             'quota': ' · '.join('%s %d%%' % ('wk' if w['label'] == 'Week' else w['label'].lower(), round(w['used'])) for w in windows),
                             'quota_detail': ''})
            if identity == current:
                active = name
        profiles.sort(key=lambda p: (not p['active'], p['display_name'].casefold()))
        history_pending = False
        if current and not blockers:
            try:
                # An external CLI switch may be publishing history while the
                # menu polls. Do not mistake its live journal for a crashed run.
                with locked(self.env.store):
                    history_pending = self.history.initial_sync_needed(current)
            except (SafetyError, OSError) as e:
                blockers.append(str(e))
        return {'provider': 'anthropic', 'title': 'Anthropic', 'checked_at': usage.now(), 'profiles': profiles, 'active': active,
                'ready': not blockers and not pending, 'pending': pending, 'blockers': blockers,
                'history_pending': history_pending,
                'message': 'Switch accounts with the same local Code chats and progress. Accounts are saved automatically.'}
