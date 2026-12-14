"""Side-by-side copies, and the 2.1 review fixes around switching and limits."""
import base64
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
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
ORG = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc'
ENGINE = ROOT / 'bin/codex-account-switch'


def chat(n, activity, **extra):
    sid = 'local_%08d-0000-4000-8000-000000000000' % n
    return sid, dict({'sessionId': sid, 'cliSessionId': '%08d-1111-4111-8111-111111111111' % n,
                      'lastActivityAt': activity, 'title': 'chat %d' % n}, **extra)


def engine_function(name):
    """One zsh function from the engine, to run it on its own."""
    text = ENGINE.read_text()
    return re.search(r'^%s\(\) \{.*?^\}' % name, text, re.S | re.M).group(0)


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

    def test_side_window_shares_chats_settings_and_skills(self):
        main = self.home / '.codex'
        (main / 'config.toml').write_text('model = "x"\n')
        (main / 'AGENTS.md').write_text('house rules\n')
        for skill in ('.system', 'review', 'gone'):
            (main / 'skills' / skill).mkdir(parents=True)
        self.p.open_side('home')
        env = self.launched[0][1]
        self.assertEqual(env['CODEX_SQLITE_HOME'], str(main))  # One thread list for both windows.
        self.assertEqual((self.side_home / 'config.toml').read_text(), 'model = "x"\n')
        self.assertEqual((self.side_home / 'AGENTS.md').read_text(), 'house rules\n')
        links = self.side_home / 'skills'
        self.assertEqual(sorted(p.name for p in links.iterdir()), ['gone', 'review'])
        self.assertEqual(os.readlink(links / 'review'), str(main / 'skills/review'))
        (main / 'skills/gone').rmdir()
        self.p.open_side('home')                      # Not running: opens again.
        self.assertEqual(sorted(p.name for p in links.iterdir()), ['review'])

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

    def chats(self):
        """Claude (on B) has three chats; A's folder exists, as after any earlier use."""
        main = self.env.data / 'claude-code-sessions' / B / ORG
        main.mkdir(parents=True)
        (self.env.data / 'claude-code-sessions' / A / ORG).mkdir(parents=True)
        for n, activity, extra in ((1, 5, {'bridgeSessionIds': ['b-only'], 'interruptedUnseenResume': True}),
                                   (2, 6, {'isArchived': True}), (3, 7, {})):
            sid, row = chat(n, activity, **extra)
            write_json(main / (sid + '.json'), row)
        write_json(main / 'deleted_local_00000003-0000-4000-8000-000000000000.json', {})
        write_json(main / 'scheduled-tasks.json', {'scheduledTasks': [{'id': 'nightly'}]})
        return main, self.env.side_root / A[:8] / 'claude-code-sessions' / A / ORG

    def test_a_side_window_opens_with_every_chat_but_nothing_resumes_by_itself(self):
        self.setup_profiles(); self.make()
        main, mine = self.chats()
        self.assertEqual(self.handler.open_side(A)['chats'], 2)
        one = read_json(mine / (chat(1, 0)[0] + '.json'))
        self.assertEqual(one['cliSessionId'], chat(1, 0)[1]['cliSessionId'])   # Same transcript.
        self.assertEqual(one['bridgeSessionIds'], [])                       # B's Remote Control stays with B.
        self.assertNotIn('interruptedUnseenResume', one)
        self.assertFalse((mine / (chat(3, 0)[0] + '.json')).exists())        # Deleted chats stay deleted.
        self.assertFalse((mine / 'scheduled-tasks.json').exists())          # Schedules run in one window only.
        self.assertEqual(read_json(mine / 'archived-sessions.idx')['archived'], [chat(2, 0)[0]])

    def test_new_chats_reach_the_other_window_and_a_running_one_is_only_added_to(self):
        self.setup_profiles(); self.make()
        main, mine = self.chats()
        self.handler.open_side(A)
        self.copies = {A[:8]: [77]}
        sid4, row4 = chat(4, 9)
        write_json(mine / (sid4 + '.json'), row4)                           # Started in the side window.
        sid5, row5 = chat(5, 9)
        write_json(main / (sid5 + '.json'), row5)                           # Started in Claude.
        sid1, row1 = chat(1, 8, title='renamed in Claude')
        write_json(main / (sid1 + '.json'), row1)
        self.handler.status()
        self.assertEqual(read_json(main / (sid4 + '.json'))['title'], 'chat 4')
        self.assertEqual(read_json(mine / (sid5 + '.json'))['title'], 'chat 5')
        self.assertEqual(read_json(mine / (sid1 + '.json'))['title'], 'chat 1')  # Never rewritten while it runs.
        self.copies = {}
        self.handler.status()
        self.handler.open_side(A)                                          # Reopening brings the newer record.
        self.assertEqual(read_json(mine / (sid1 + '.json'))['title'], 'renamed in Claude')

    def test_settings_come_along_but_permission_settings_stay_the_copys_own(self):
        self.setup_profiles(); self.make()
        write_json(self.env.data / 'claude_desktop_config.json', {'coworkUserFilesPath': '/files', 'preferences': {
            'bypassPermissionsModeEnabled': True, 'localAgentModeTrustedFolders': ['/x'], 'sidebarMode': 'epitaxy',
            'epitaxyPrefs': {'ccd-effort-level': 'high', 'cc-landing-draft-permission-mode': 'auto',
                             'epitaxy-auto-mode-consented.' + B: True, 'code-projects-order.' + B: ['p1', 'p2'],
                             'dframe-code-sections': {B: {'s': ['p1']}}}}})
        folder = self.env.side_root / A[:8]
        folder.mkdir(parents=True)
        write_json(folder / 'claude_desktop_config.json', {'preferences': {
            'bypassPermissionsModeEnabled': False, 'epitaxyPrefs': {'epitaxy-perm-mode-acks-v2.' + A: ['mine']}}})
        self.handler.open_side(A)
        data = read_json(folder / 'claude_desktop_config.json')
        prefs, code = data['preferences'], data['preferences']['epitaxyPrefs']
        self.assertEqual(data['coworkUserFilesPath'], '/files')
        self.assertEqual(prefs['sidebarMode'], 'epitaxy')
        self.assertFalse(prefs['bypassPermissionsModeEnabled'])            # The copy's own choice stays.
        self.assertNotIn('localAgentModeTrustedFolders', prefs)
        self.assertEqual(code['ccd-effort-level'], 'high')
        self.assertEqual(code['code-projects-order.' + A], ['p1', 'p2'])   # Layout follows Claude's account.
        self.assertEqual(code['dframe-code-sections'][A], {'s': ['p1']})
        self.assertNotIn('cc-landing-draft-permission-mode', code)
        self.assertNotIn('epitaxy-auto-mode-consented.' + B, code)
        self.assertEqual(code['epitaxy-perm-mode-acks-v2.' + A], ['mine'])

    def test_undo_refuses_a_login_a_side_copy_renewed_after_the_switch(self):
        self.setup_profiles(); self.make()
        self.handler.switch('personal')                                     # Claude: B -> A.
        self.handler.open_side(B)
        folder = self.env.side_root / B[:8]
        self.copies = {B[:8]: [77]}
        c = read_json(folder / 'config.json'); c['oauth:tokenCacheV2'] = base64.b64encode(b'renewed-B').decode()
        write_json(folder / 'config.json', c)
        self.handler.status()
        self.copies = {}
        with self.assertRaisesRegex(SafetyError, 'used side by side after the switch'):
            self.handler.undo()
        self.assertEqual(read_json(self.env.config)['lastKnownAccountUuid'], A)

    def test_remove_refuses_while_the_accounts_folder_runs_under_any_login(self):
        self.setup_profiles(); self.make()
        self.handler.open_side(A)
        folder = self.env.side_root / A[:8]
        c = read_json(folder / 'config.json'); c['lastKnownAccountUuid'] = 'dddddddd-dddd-4ddd-8ddd-dddddddddddd'
        write_json(folder / 'config.json', c)                               # Signed in to someone else there.
        self.copies = {A[:8]: [77]}
        with self.assertRaisesRegex(SafetyError, 'side-by-side'):
            self.handler.remove(A)

    def test_a_closed_copy_is_marked_saved_only_after_a_real_capture(self):
        self.setup_profiles(); self.make()
        self.handler.open_side(A)
        self.copies = {}
        with patch.object(anthropic_mod.Anthropic, '_track', return_value=False):
            self.handler.status()
        self.assertFalse(read_json(self.env.store / 'side.json')[A[:8]]['synced'])
        self.handler.status()
        self.assertTrue(read_json(self.env.store / 'side.json')[A[:8]]['synced'])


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

    def test_running_processes_leave_out_limit_checks(self):
        comm = '  5 /Applications/Claude.app/Contents/MacOS/Claude\n  6 /Applications/Claude.app/Contents/MacOS/Claude\n'
        args = '  5 /Applications/Claude.app/Contents/MacOS/Claude --print\n  6 /Applications/Claude.app/Contents/MacOS/Claude\n'
        with patch.object(anthropic_mod.subprocess, 'check_output', side_effect=[comm, args]), \
                patch.object(anthropic_mod, 'limit_checks', return_value={5}):
            self.assertEqual(anthropic_mod.running_processes(), [6])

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

    def test_a_chat_open_in_two_windows_is_found_through_its_parents(self):
        app, root = Path('/Applications/Claude.app'), '/u/Library/Application Support/Claude-Side'
        exe, cli = '/Applications/Claude.app/Contents/MacOS/Claude', '/x/claude.app/Contents/MacOS/claude'
        one, two = '%s-1111-4111-8111-111111111111' % ('1' * 8), '%s-1111-4111-8111-111111111111' % ('2' * 8)
        rows = [(1, 0, exe), (2, 0, exe + ' --user-data-dir=' + root + '/aaaaaaaa'),
                (10, 1, 'disclaimer -- ' + cli + ' --resume=' + one), (11, 10, cli + ' --resume=' + one),
                (12, 2, cli + ' --resume=' + one), (13, 1, cli + ' --resume=' + two), (14, 99, cli + ' --resume=' + two)]
        self.assertEqual(side.shared_chats(app, Path(root), rows), [one])

    def test_quit_never_signals_a_reused_pid(self):
        tables = iter([[(4, 1, 'main'), (5, 4, 'helper')]] + [[(5, 1, 'someone else')]] * 10)
        with patch.object(side, 'table', side_effect=lambda: next(tables)), \
                patch.object(side.subprocess, 'run'), patch.object(side, 'alive', side_effect=lambda p: p != 4), \
                patch.object(side.os, 'kill') as kill:
            self.assertTrue(side.quit_copy([4], wait=1))
        kill.assert_not_called()

    def test_descendants_follow_helpers(self):
        rows = [(2, 1, 'a'), (3, 2, 'b'), (4, 3, 'c'), (5, 1, 'd')]
        self.assertEqual(sorted(side.descendants([2], rows)), [3, 4])


class EngineSideTests(unittest.TestCase):
    def zsh(self, script, home, **env):
        return subprocess.run(['/bin/zsh', '-f', '-c', script], capture_output=True, text=True,
                              env={'HOME': str(home), 'PATH': '/usr/bin:/bin', **env})

    def test_take_lock_creates_its_lock_file(self):
        with tempfile.TemporaryDirectory() as t:
            state = Path(t) / 'state'
            r = self.zsh('err() { print -u2 -- "$*"; exit 1 }\n%s\ntake_lock && print taken' % engine_function('take_lock'),
                         t, ACCOUNT_SWITCHER_STATE=str(state))
            self.assertEqual(r.stdout.strip(), 'taken', r.stderr)
            self.assertEqual((state / '.lock').stat().st_mode & 0o777, 0o600)

    def test_switch_refuses_a_login_renewed_in_a_side_window(self):
        with tempfile.TemporaryDirectory() as t:
            store, side_home = Path(t) / 'store', Path(t) / 'Library/Application Support/Codex-Side/home/codex'
            (store / 'home').mkdir(parents=True); side_home.mkdir(parents=True)
            (store / 'home/auth.json').write_text('{}')
            (side_home / 'auth.json').write_text('{}')
            old = time.time() - 60
            os.utime(store / 'home/auth.json', (old, old))
            script = 'err() { print -u2 -- "$*"; exit 1 }\nSTORE=%s\n%s\nside_guard home && print ok' % (store, engine_function('side_guard'))
            r = self.zsh(script, t)
            self.assertIn('newer login', r.stderr)
            self.assertEqual(self.zsh(script, t, ACCOUNT_SWITCHER_LOCK_HELD='1').stdout.strip(), 'ok')


if __name__ == '__main__':
    unittest.main()
