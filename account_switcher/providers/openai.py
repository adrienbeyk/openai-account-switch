"""Codex accounts. Switching stays in the proven bundled engine; status, live
limits, sign-in and removal are handled here.

Saved logins live in ~/.codex-accounts/<name>/auth.json (the engine's store).
A live probe only uses a saved login that is not the active one, under the
switcher lock, so one login never has two holders. A refreshed login is
written back atomically, or the saved copy would go stale.

Side by side: any other saved account can run in one more Codex copy with its
own CODEX_HOME and data folder under ~/Library/Application Support/Codex-Side.
While it runs, that copy holds the login; nothing here renews it, and the main
app cannot switch to it. When it closes, its renewed login is saved back.
"""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from ..common import SafetyError, atomic, locked, name_checked, private_dir, trash
from .. import side, usage

SKIP = {'backups'}


def claims(auth_bytes):
    """Public profile claims from the id_token. No token value leaves this function."""
    try:
        data = json.loads(auth_bytes)
        token = (data.get('tokens') or {}).get('id_token') or ''
        seg = token.split('.')[1]
        seg += '=' * (-len(seg) % 4)
        c = json.loads(base64.urlsafe_b64decode(seg))
    except (ValueError, IndexError, AttributeError, TypeError):
        return {}
    auth = c.get('https://api.openai.com/auth') or {}
    return {'email': c.get('email') if isinstance(c.get('email'), str) else '',
            'plan': usage.plan_label(auth.get('chatgpt_plan_type')),
            'account': (data.get('tokens') or {}).get('account_id') or auth.get('chatgpt_account_id') or '',
            'user': auth.get('chatgpt_user_id') or auth.get('user_id') or ''}


class OpenAI:
    def __init__(self, resources, home=None, holders=None, launcher=None, quitter=None):
        self.script = Path(resources) / 'codex-account-switch'
        self.home = Path(home or Path.home())
        self.store = Path(os.environ.get('CODEX_ACCOUNTS_DIR', self.home / '.codex-accounts'))
        self.codex_home = Path(os.environ.get('CODEX_HOME', self.home / '.codex'))
        self.state = self.home / '.ai-account-switcher' / 'openai'
        self.cache = usage.Cache(self.home / '.ai-account-switcher' / 'usage.json')
        self.side_root = self.home / 'Library/Application Support/Codex-Side'
        self._holders = holders or side.holders
        self._launch = launcher or side.launch
        self._quit = quitter or side.quit_copy

    # -- engine ---------------------------------------------------------------
    def run(self, *args):
        # Callers hold the switcher lock; tell the engine so it does not wait for itself.
        env = dict(os.environ, ACCOUNT_SWITCHER_LOCK_HELD='1', ACCOUNT_SWITCHER_STATE=str(self.state))
        result = subprocess.run(['/bin/zsh', str(self.script), *args], capture_output=True, text=True, env=env)
        if result.returncode:
            # The engine supplies its own actionable errors; no auth dump.
            raise SafetyError((result.stderr or result.stdout).strip() or 'Codex operation failed.')
        return result.stdout.strip()

    # -- reading --------------------------------------------------------------
    def active(self):
        p = self.store / 'active'
        return p.read_text().strip() if p.exists() else ''

    def profiles(self):
        out = []
        if not self.store.is_dir():
            return out
        for d in sorted(self.store.iterdir()):
            if d.name.startswith('.') or d.name in SKIP or d.is_symlink() or not (d / 'auth.json').is_file():
                continue
            out.append(d.name)
        return out

    def _since_switch(self):
        try:
            return int((self.store / '.last_switch_at').read_text().strip())
        except (OSError, ValueError):
            return 0

    def status(self):
        running = self.side_open()
        try:
            with locked(self.state, what='Codex account'):
                self._reclaim(running)
        except SafetyError:
            pass  # Busy: the next refresh saves it back.
        active = self.active()
        names = self.profiles()
        live = {}
        try:
            live = claims((self.codex_home / 'auth.json').read_bytes())
        except OSError:
            pass
        if active and active in names:
            # Codex logs its own limits while it works; attribute only readings
            # made after the last switch to the active account.
            current = usage.codex_rollout_reading(self.codex_home / 'sessions', self._since_switch())
            if current and current['at'] > (self.cache.get('openai', active) or {}).get('at', 0):
                def newer(entry):
                    if current['at'] > entry.get('at', 0):
                        entry.update({'windows': current['windows'], 'at': current['at'], 'source': 'app'})
                        if current.get('plan'):
                            entry['plan'] = current['plan']
                try:
                    self.cache.update('openai', active, newer)
                except SafetyError:
                    pass
        rows = []
        for name in names:
            info = claims((self.store / name / 'auth.json').read_bytes())
            entry = self.cache.get('openai', name) or {}
            email = entry.get('email') or info.get('email') or ''
            row = {'name': name, 'identity': info.get('account', '')[:8], 'email': email,
                   'display_name': email or name, 'plan': entry.get('plan') or info.get('plan') or '',
                   'windows': usage.settle(entry.get('windows'), entry.get('at')), 'usage_at': entry.get('at'),
                   'stale': usage.stale(entry.get('at')),
                   'source': entry.get('source', ''), 'needs_login': bool(entry.get('needs_login')),
                   'active': name == active, 'side': name in running}
            row['quota'] = ' · '.join('%s %d%%' % ('wk' if w['label'] == 'Week' else w['label'].lower(), round(w['used']))
                                      for w in row['windows'])
            row['quota_detail'] = ''
            rows.append(row)
        rows.sort(key=lambda r: (not r['active'], r['display_name'].casefold()))
        blockers = []
        if active and live and active in names and \
                claims((self.store / active / 'auth.json').read_bytes()).get('account') != live.get('account'):
            blockers.append('Codex is signed in to an account that is not saved here.')
        if live and any(claims((self.store / n / 'auth.json').read_bytes()).get('account') == live.get('account')
                        for n in running if n in names):
            blockers.append('Codex and a side-by-side copy use the same account. Close one of them.')
        return dict(provider='openai', title='OpenAI', active=active, profiles=rows, ready=True, message='',
                    blockers=blockers, pending=False, checked_at=usage.now())

    # -- live limits -----------------------------------------------------------
    def refresh_usage(self, force=False, only=None):
        """Live limits. Saved logins are probed and their renewed login saved back.
        The login in use belongs to Codex itself: it is read without a refresh
        token, so it can never be renewed (rotated) from here."""
        with locked(self.state, wait=30, what='Codex account'):
            usage.sweep(self.store, ('.staging-', '.codex-probe-'))
            usage.sweep(self.state, ('.codex-probe-',))
            running = self.side_open()
            self._reclaim(running)
            active = self.active()
            todo = []
            for name in self.profiles():
                if only and name != only:
                    continue
                entry = self.cache.get('openai', name) or {}
                ttl = usage.CACHE_TTL_ACTIVE if name == active or name in running else usage.CACHE_TTL_OTHER
                if force or usage.now() - entry.get('checked', 0) > ttl:
                    todo.append(name)

            def probe(name):
                if name == active:
                    return self._probe_live()
                if name in running:
                    return self._probe_held(self.side_paths(name)[1] / 'auth.json', name)
                return self._probe_one(name)
            with ThreadPoolExecutor(max_workers=3) as pool:
                readings = list(pool.map(probe, todo))
            for name, reading in zip(todo, readings):
                if (name == active or name in running) and reading is None:
                    self.cache.update('openai', name, lambda e: e.update(checked=usage.now()))  # Keep the last good reading.
                    continue
                self._record(name, reading)
            return {'message': 'Codex limits updated.', 'checked': len(todo),
                    'failed': sum(1 for r in readings if not r)}

    def _probe_live(self):
        """The login Codex is using: read-only, and only if it is the saved active account."""
        return self._probe_held(self.codex_home / 'auth.json', self.active())

    def _probe_held(self, held, name):
        """A login a running app holds: read without its refresh token, never written back."""
        try:
            same = claims(held.read_bytes()).get('account') == \
                claims((self.store / name / 'auth.json').read_bytes()).get('account')
        except OSError:
            return None
        if not same:
            return None
        try:
            reading, _ = usage.probe_codex(held, read_only=True, workdir=private_dir(self.state))
        except (OSError, SafetyError):
            return None
        return reading

    def _probe_one(self, name):
        auth = self.store / name / 'auth.json'
        start = auth.read_bytes()
        try:
            reading, refreshed = usage.probe_codex(auth)
        except (OSError, SafetyError):
            return None
        if refreshed is not None and auth.read_bytes() == start and \
                claims(refreshed).get('account') == claims(start).get('account'):
            atomic(auth, refreshed)
        return reading

    def _record(self, name, reading):
        def change(entry):
            entry['checked'] = usage.now()
            if reading:
                entry.update({'windows': reading['windows'], 'at': usage.now(), 'source': 'live', 'needs_login': False})
                for k in ('plan', 'email'):
                    if reading.get(k):
                        entry[k] = reading[k]
            else:
                entry['needs_login'] = True
        self.cache.update('openai', name, change)

    # -- actions --------------------------------------------------------------
    def login(self):
        """Browser sign-in. A known account is refreshed in place; a new one is saved by its email."""
        private_dir(self.store)
        staging = Path(tempfile.mkdtemp(prefix='.staging-', dir=self.store))
        try:
            env = usage.clean_env(('OPENAI_API_KEY', 'CODEX_API_KEY'))
            env['CODEX_HOME'] = str(staging)
            done = subprocess.run([usage.codex_cli(), 'login'], env=env, cwd=str(staging),
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=900)
            if done.returncode or not (staging / 'auth.json').is_file():
                raise SafetyError('Sign-in was not completed. Nothing was changed.')
            new = (staging / 'auth.json').read_bytes()
            info = claims(new)
            if not info.get('account'):
                raise SafetyError('The sign-in did not return a ChatGPT account.')
            with locked(self.state, wait=30, what='Codex account'):
                active = self.active()
                running = self.side_open()
                for name in self.profiles():
                    old = claims((self.store / name / 'auth.json').read_bytes())
                    if old.get('account') == info['account'] and old.get('user') == info.get('user'):
                        if name == active or name in running:
                            raise SafetyError('That account is in use; Codex keeps its own sign-in fresh.')
                        atomic(self.store / name / 'auth.json', new)
                        self.cache.drop('openai', name)
                        return {'message': 'Signed in again: %s.' % (info.get('email') or name), 'name': name}
                name = self._free_name(info.get('email'))
                atomic(private_dir(self.store / name) / 'auth.json', new)
                return {'message': 'Added %s.' % (info.get('email') or name), 'name': name}
        except subprocess.TimeoutExpired:
            raise SafetyError('Sign-in timed out. Nothing was changed.')
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    def _free_name(self, email):
        base = re.sub(r'[^A-Za-z0-9._-]', '', (email or 'account').split('@')[0])[:40] or 'account'
        if not re.match(r'[A-Za-z0-9]', base):
            base = 'a' + base
        name, i = base, 2
        while (self.store / name).exists():
            name, i = '%s-%d' % (base, i), i + 1
        return name

    def save_live(self):
        """Save the login Codex is using now, named after its email."""
        try:
            info = claims((self.codex_home / 'auth.json').read_bytes())
        except OSError:
            raise SafetyError('Codex is not signed in.')
        if not info.get('account'):
            raise SafetyError('Codex is not signed in to a ChatGPT account.')
        for name in self.profiles():
            if claims((self.store / name / 'auth.json').read_bytes()).get('account') == info['account']:
                raise SafetyError('This account is already saved as %s.' % name)
        name = self._free_name(info.get('email'))
        with locked(self.state, wait=60, what='Codex account'):
            self.run('save', name)
        return {'message': 'Saved %s.' % (info.get('email') or name), 'name': name}

    def remove(self, name):
        name_checked(name)
        with locked(self.state, wait=30, what='Codex account'):
            if name == self.active():
                raise SafetyError('Switch to another account before removing this one.')
            d = self.store / name
            if name in SKIP or d.is_symlink() or not (d / 'auth.json').is_file():
                raise SafetyError('No saved Codex account with that name.')
            if name in self.side_open():
                raise SafetyError('Close its side-by-side copy before removing this account.')
            where = trash(d, 'Codex login ' + name, self.home)
            held = self.side_paths(name)[1] / 'auth.json'
            if held.is_file() and not held.is_symlink():
                trash(held, 'Codex side-by-side login ' + name, self.home)  # Its chats stay.
            self.cache.drop('openai', name)
            return {'message': 'Removed %s. Its saved login is in the Trash.' % name, 'path': str(where)}

    def action(self, command, name=None):
        if command in ('save', 'add', 'switch', 'repair-projects'):
            name_checked(name)
            args = [command, name]
            if command == 'switch':
                args.append('--launch')
            with locked(self.state, wait=60, what='Codex account'):
                if command == 'switch':
                    running = self.side_open()
                    if name in running:
                        raise SafetyError('This account is open side by side. Close that copy first, then switch.')
                    self._reclaim(running)
                return dict(message=self.run(*args))
        if command == 'doctor':
            return dict(message=self.run('doctor'))
        raise SafetyError('Unknown OpenAI action.')

    # -- side by side ---------------------------------------------------------
    def side_paths(self, name):
        root = self.side_root / name_checked(name)
        return root / 'app', root / 'codex'

    def side_open(self):
        """{name: pids} for saved accounts whose side copy, or an agent it left, still runs."""
        found = {}
        if not self.side_root.is_dir():
            return found
        for d in sorted(self.side_root.iterdir()):
            if d.is_dir() and not d.is_symlink() and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', d.name):
                pids = self._holders('CODEX_HOME', str(d / 'codex'))
                if pids:
                    found[d.name] = pids
        return found

    def _reclaim(self, running=None):
        """A side copy renews its login while it runs. After it closes, that newer
        login becomes the saved one; the saved copy's refresh token is used up."""
        running = self.side_open() if running is None else running
        active = self.active()
        for name in self.profiles():
            if name in running or name == active:
                continue
            held, saved = self.side_paths(name)[1] / 'auth.json', self.store / name / 'auth.json'
            try:
                if held.is_symlink() or not held.is_file():
                    continue
                new, old = held.read_bytes(), saved.read_bytes()
                if new == old or held.stat().st_mtime_ns <= saved.stat().st_mtime_ns:
                    continue
                a, b = claims(new), claims(old)
                if a.get('account') and (a.get('account'), a.get('user')) == (b.get('account'), b.get('user')):
                    atomic(saved, new)
            except OSError:
                continue

    def open_side(self, name):
        """One more Codex window signed in to a saved account that Codex is not using."""
        name_checked(name)
        with locked(self.state, wait=30, what='Codex account'):
            if name not in self.profiles():
                raise SafetyError('No saved Codex account with that name.')
            if name == self.active():
                raise SafetyError('Codex is using this account. Pick another account to open side by side.')
            info = claims((self.store / name / 'auth.json').read_bytes())
            try:
                live = claims((self.codex_home / 'auth.json').read_bytes())
            except OSError:
                live = {}
            if info.get('account') and (info.get('account'), info.get('user')) == (live.get('account'), live.get('user')):
                raise SafetyError('Codex is signed in to this account already.')
            running = self.side_open()
            if name in running:
                return {'message': '%s is already open side by side.' % (info.get('email') or name), 'name': name}
            self._reclaim(running)
            app_dir, home = self.side_paths(name)
            private_dir(app_dir)
            private_dir(home)
            # The copy holds this login from now on; probes leave it alone while it runs.
            atomic(home / 'auth.json', (self.store / name / 'auth.json').read_bytes())
            self._share_context(home)
            try:
                # CODEX_SQLITE_HOME points the copy at Codex's own thread, memory and
                # goal databases, so both windows list and continue the same chats.
                # The app's automations stay in each window's own folder.
                self._launch(side.CODEX_APP, app_dir, {'CODEX_HOME': str(home),
                                                       'CODEX_SQLITE_HOME': str(self.codex_home),
                                                       'CODEX_ELECTRON_USER_DATA_PATH': str(app_dir)})
            except (OSError, subprocess.SubprocessError):
                raise SafetyError('Codex could not be started. Check that it is in Applications.')
            return {'message': 'Opened %s side by side.' % (info.get('email') or name), 'name': name}

    def _share_context(self, home):
        """Give a side window Codex's own settings, instructions and skills.

        Settings and instructions are copied fresh each time it opens; skills are
        linked, so an edit in either place shows in both.
        """
        for item in ('config.toml', 'AGENTS.md'):
            source = self.codex_home / item
            if source.is_file() and not source.is_symlink():
                atomic(home / item, source.read_bytes())
        skills = self.codex_home / 'skills'
        if not skills.is_dir() or skills.is_symlink():
            return
        mine = private_dir(home / 'skills')
        for link in mine.iterdir():
            if link.is_symlink() and not link.exists():
                link.unlink()  # Our own link to a skill that was since removed.
        for entry in skills.iterdir():
            link = mine / entry.name
            if not entry.name.startswith('.') and not os.path.lexists(link):
                link.symlink_to(entry)

    def close_side(self, name):
        name_checked(name)
        pids = self.side_open().get(name, [])
        if pids:
            mains = side.copies(side.CODEX_APP, self.side_root).get(name, [])
            if not self._quit(mains, [p for p in pids if p not in mains]):
                raise SafetyError('The side-by-side copy did not close. Quit it from its own menu.')
        with locked(self.state, wait=30, what='Codex account'):
            self._reclaim()
        return {'message': 'Closed the side-by-side copy.' if pids else 'It was not open.', 'name': name}
