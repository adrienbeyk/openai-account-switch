"""Side-by-side copies, and the 2.1 review fixes around switching and limits."""
import base64
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from account_switcher import side, usage
from account_switcher.common import SafetyError, read_json, write_json
from account_switcher.providers import anthropic as anthropic_mod
from account_switcher.providers.openai import OpenAI
import test_combined_switcher as tcs
from test_accounts_v21 import token
A, B = tcs.A, tcs.B


class CodexSideTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name)
        self.store = self.home / '.codex-accounts'
        for name, email, acct in (('work', 'w@example.com', 'acct-w'), ('home', 'h@example.com', 'acct-h')):
            (self.store / name).mkdir(parents=True)
            (self.store / name / 'auth.json').write_text(token(email, acct))
        (self.store / 'active').write_text('work\n')
        (self.home / '.codex').mkdir()
        (self.home / '.codex/auth.json').write_text(token('w@example.com', 'acct-w'))
        self.patch = patch.dict(os.environ, {'CODEX_ACCOUNTS_DIR': str(self.store), 'CODEX_HOME': str(self.home / '.codex')})
        self.patch.start()
        self.running = {}      # CODEX_HOME path -> pids
        self.launched = []
        self.quit = []
        self.p = OpenAI(ROOT / 'bin', self.home, holders=lambda var, value: self.running.get(value, []),
                        launcher=lambda app, data, env: self.launched.append((data, env)),
                        quitter=lambda mains, others=(): self.quit.append(list(mains) + list(others)) or True)
        self.side_home = self.home / 'Library/Application Support/Codex-Side/home/codex'

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_open_seeds_the_saved_login_and_launches_with_its_own_folders(self):
        r = self.p.open_side('home')
        self.assertIn('h@example.com', r['message'])
        self.assertEqual((self.side_home / 'auth.json').read_bytes(), (self.store / 'home/auth.json').read_bytes())
        self.assertEqual((self.side_home / 'auth.json').stat().st_mode & 0o777, 0o600)
        data, env = self.launched[0]
        self.assertEqual(env['CODEX_HOME'], str(self.side_home))
        self.assertEqual(env['CODEX_ELECTRON_USER_DATA_PATH'], str(data))
        self.assertNotEqual(Path(env['CODEX_HOME']), self.home / '.codex')

    def test_the_account_in_use_never_opens_side_by_side(self):
        with self.assertRaisesRegex(SafetyError, 'using this account'):
            self.p.open_side('work')
        (self.store / 'active').write_text('home\n')  # Marker says home, but Codex is signed in to work.
        with self.assertRaisesRegex(SafetyError, 'already'):
            self.p.open_side('work')
        self.assertEqual(self.launched, [])

    def test_a_running_copy_blocks_switch_remove_and_renewal(self):
        self.p.open_side('home')
        self.running[str(self.side_home)] = [42]
        self.assertTrue([r for r in self.p.status()['profiles'] if r['name'] == 'home'][0]['side'])
        with self.assertRaisesRegex(SafetyError, 'side by side'):
            self.p.action('switch', 'home')
        with self.assertRaisesRegex(SafetyError, 'side-by-side'):
            self.p.remove('home')
        reading = {'windows': [{'label': '5h', 'used': 9.0}], 'plan': 'Plus'}
        calls = []

        def probe(auth, read_only=False, workdir=None):
            calls.append((Path(auth), read_only))
            return reading, None
        with patch.object(usage, 'probe_codex', side_effect=probe):
            self.p.refresh_usage(force=True, only='home')
        self.assertEqual(calls, [(self.side_home / 'auth.json', True)])  # Read-only, the copy's own login.
        self.assertEqual(self.p.open_side('home')['message'], 'h@example.com is already open side by side.')
        self.assertEqual(len(self.launched), 1)

    def test_renewed_login_is_saved_back_after_the_copy_closes(self):
        self.p.open_side('home')
        self.running[str(self.side_home)] = [42]
        renewed = token('h@example.com', 'acct-h').replace('secret-refresh', 'renewed-by-side')
        time.sleep(0.01)
        (self.side_home / 'auth.json').write_text(renewed)
        self.p.status()
        self.assertIn('secret-refresh', (self.store / 'home/auth.json').read_text())  # Still running: untouched.
        self.running.clear()
        self.p.status()
        self.assertIn('renewed-by-side', (self.store / 'home/auth.json').read_text())

    def test_a_foreign_login_in_the_side_folder_is_never_saved_back(self):
        self.p.open_side('home')
        time.sleep(0.01)
        (self.side_home / 'auth.json').write_text(token('x@example.com', 'acct-x'))
        self.p.status()
        self.assertIn('acct-h', (self.store / 'home/auth.json').read_text())

    def test_close_quits_the_copy_and_its_leftover_agents(self):
        self.p.open_side('home')
        self.running[str(self.side_home)] = [42, 43]
        with patch.object(side, 'copies', return_value={'home': [42]}):
            self.p.close_side('home')
        self.assertEqual(self.quit, [[42, 43]])

    def test_remove_takes_the_side_login_too_but_keeps_its_chats(self):
        self.p.open_side('home')
        (self.side_home / 'sessions').mkdir()
        self.p.remove('home')
        self.assertFalse((self.side_home / 'auth.json').exists())
        self.assertTrue((self.side_home / 'sessions').is_dir())

    def test_engine_is_told_the_lock_is_held(self):
        seen = {}

        def run(argv, **kw):
            seen.update(kw['env'])
            import subprocess
            return subprocess.CompletedProcess(argv, 0, 'ok', '')
        with patch('subprocess.run', side_effect=run):
            self.p.action('switch', 'home')
        self.assertEqual(seen['ACCOUNT_SWITCHER_LOCK_HELD'], '1')


class ClaudeSideTests(unittest.TestCase):
    setUp = tcs.ClaudeTests.setUp
    tearDown = tcs.ClaudeTests.tearDown
    login = tcs.ClaudeTests.login
    write_runtime = tcs.ClaudeTests.write_runtime
    setup_profiles = tcs.ClaudeTests.setup_profiles

    def make(self):
        self.copies, self.launched = {}, []
        self.handler = anthropic_mod.Anthropic(self.env, lambda: self.processes, copies=lambda: self.copies,
                                               launcher=lambda app, folder: self.launched.append(folder),
                                               quitter=lambda pids, others=(): True)
        self.handler.track_current()          # B is signed in now (setup_profiles ends on B).

    def test_open_seeds_login_and_cookies_into_its_own_folder(self):
        self.setup_profiles(); self.make()
        self.handler.open_side(A)
        folder = self.env.side_root / A[:8]
        self.assertEqual(self.launched, [folder])
        config = read_json(folder / 'config.json')
        self.assertEqual(config['lastKnownAccountUuid'], A)
        with sqlite3.connect(folder / 'Cookies') as db:
            self.assertEqual(db.execute("SELECT encrypted_value FROM cookies WHERE name='sessionKey'").fetchone()[0],
                             ('encrypted-cookie-' + A).encode())
        self.assertEqual(read_json(self.env.config)['lastKnownAccountUuid'], B)  # Main Claude untouched.
        with self.assertRaisesRegex(SafetyError, 'using this account'):
            self.handler.open_side(B)

    def test_switch_undo_and_remove_refuse_a_running_side_account(self):
        self.setup_profiles(); self.make()
        self.handler.open_side(A)
        self.copies = {A[:8]: [77]}
        with self.assertRaisesRegex(SafetyError, 'side by side'):
            self.handler.switch('personal')
        with self.assertRaisesRegex(SafetyError, 'side-by-side'):
            self.handler.remove(A)
        row = [p for p in self.handler.status()['profiles'] if p['identity'] == A][0]
        self.assertTrue(row['side'])

    def test_side_login_is_tracked_and_used_by_the_next_switch(self):
        self.setup_profiles(); self.make()
        self.handler.open_side(A)
        folder = self.env.side_root / A[:8]
        self.copies = {A[:8]: [77]}
        c = read_json(folder / 'config.json'); c['oauth:tokenCacheV2'] = base64.b64encode(b'renewed-in-side').decode()
        write_json(folder / 'config.json', c)
        self.handler.status()                  # Tracks the running copy.
        self.copies = {}
        self.handler.status()                  # One last capture after it closed.
        self.handler.switch('personal')        # The panel's older name for A.
        self.assertEqual(read_json(self.env.config)['oauth:tokenCacheV2'], base64.b64encode(b'renewed-in-side').decode())


class ReviewFixTests(unittest.TestCase):
    setUp = tcs.ClaudeTests.setUp
    tearDown = tcs.ClaudeTests.tearDown
    login = tcs.ClaudeTests.login
    write_runtime = tcs.ClaudeTests.write_runtime
    setup_profiles = tcs.ClaudeTests.setup_profiles

    def test_a_tidying_failure_never_undoes_a_finished_switch(self):
        self.setup_profiles()
        with patch.object(anthropic_mod.Anthropic, '_prune_history', side_effect=OSError('Trash refused')):
            self.handler.switch('personal')
        self.assertEqual(read_json(self.env.config)['lastKnownAccountUuid'], A)
        journals = [read_json(p) for p in (self.env.store / 'transactions').glob('*/journal.json')]
        self.assertTrue(any(j['phase'] == 'complete' for j in journals))

    def test_layout_is_journaled_before_it_is_written(self):
        self.setup_profiles()
        layout = self.env.data / 'claude_desktop_config.json'
        write_json(layout, {'preferences': {'epitaxyPrefs': {'code-projects-order.' + B: ['p1', 'p2'],
                                                             'code-projects-order.' + A: ['old']}}})
        seen = {}
        real = anthropic_mod.atomic

        def spy(path, data):
            if Path(path) == layout:
                journal = [read_json(p) for p in (self.env.store / 'transactions').glob('*/journal.json')
                           if read_json(p).get('phase') == 'prepared']
                seen['journaled'] = bool(journal and journal[0].get('layout'))
            return real(path, data)
        with patch.object(anthropic_mod, 'atomic', side_effect=spy):
            self.handler.switch('personal')
        self.assertTrue(seen['journaled'])
        prefs = read_json(layout)['preferences']['epitaxyPrefs']
        self.assertEqual(prefs['code-projects-order.' + A], ['p1', 'p2'])
        self.handler.undo()
        self.assertEqual(read_json(layout)['preferences']['epitaxyPrefs']['code-projects-order.' + A], ['old'])

    def test_a_busy_account_folder_skips_the_check_without_marking_sign_in(self):
        identity = A
        d = self.handler.usage_dir(identity)
        cache = usage.Cache(self.env.home / '.ai-account-switcher' / 'usage.json')
        from account_switcher.common import locked
        with locked(d, what='Claude limits'):
            reading, _ = self.handler._probe_claude('/nonexistent', identity)
        self.assertIs(reading, anthropic_mod.BUSY)
        self.assertIsNone(cache.get('anthropic', identity))

    def test_limit_checks_do_not_count_as_claude_running(self):
        marker = ' CLAUDE_CONFIG_DIR=' + str(Path.home() / '.ai-account-switcher/anthropic/usage') + '/x'
        table = '  5 /Applications/Claude.app/Contents/MacOS/Claude --print' + marker + '\n'
        with patch.object(anthropic_mod.subprocess, 'run') as run:
            run.return_value.stdout = table
            self.assertEqual(anthropic_mod.limit_checks(), {5})


class SweepAndCacheTests(unittest.TestCase):
    def test_sweep_removes_only_old_temporary_folders(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            for n in ('.codex-probe-old', '.codex-probe-new', 'keep-me'):
                (t / n).mkdir()
            old = time.time() - 7200
            os.utime(t / '.codex-probe-old', (old, old))
            os.utime(t / 'keep-me', (old, old))
            usage.sweep(t, ('.codex-probe-', '.staging-'))
            self.assertEqual(sorted(p.name for p in t.iterdir()), ['.codex-probe-new', 'keep-me'])

    def test_cache_update_is_read_modify_write(self):
        with tempfile.TemporaryDirectory() as t:
            c = usage.Cache(Path(t) / 'usage.json')
            c.put('openai', 'a', {'email': 'a@example.com'})
            c.update('openai', 'a', lambda e: e.update(checked=5))
            self.assertEqual(c.get('openai', 'a'), {'email': 'a@example.com', 'checked': 5})


class ProcessHelperTests(unittest.TestCase):
    def test_copies_match_only_main_windows_inside_the_root(self):
        app = Path('/Applications/ChatGPT.app')
        exe = '/Applications/ChatGPT.app/Contents/MacOS/ChatGPT'
        root = '/u/Library/Application Support/Codex-Side'
        rows = [(1, 0, exe),
                (2, 0, exe + ' --user-data-dir=' + root + '/home/app'),
                (3, 2, exe + ' Helper --type=renderer --user-data-dir=' + root + '/home/app'),
                (4, 0, exe + ' --user-data-dir=/elsewhere/app')]
        self.assertEqual(side.copies(app, Path(root), rows), {'home': [2]})

    def test_descendants_follow_helpers(self):
        rows = [(2, 1, 'a'), (3, 2, 'b'), (4, 3, 'c'), (5, 1, 'd')]
        self.assertEqual(sorted(side.descendants([2], rows)), [3, 4])


if __name__ == '__main__':
    unittest.main()
