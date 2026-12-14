"""2.1 behaviour: quiet snapshots, retention to Trash, layout carry, limits, remove."""
import base64
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from account_switcher import usage
from account_switcher.common import SafetyError, read_json, write_json
from account_switcher.providers import anthropic as anthropic_mod
from account_switcher.providers.openai import OpenAI, claims
import test_combined_switcher as tcs
A, B = tcs.A, tcs.B


class ClaudeFixture(unittest.TestCase):
    # Reuse the proven isolated fixture without re-running its tests here.
    setUp = tcs.ClaudeTests.setUp
    tearDown = tcs.ClaudeTests.tearDown
    login = tcs.ClaudeTests.login
    write_runtime = tcs.ClaudeTests.write_runtime
    setup_profiles = tcs.ClaudeTests.setup_profiles
    history = tcs.ClaudeTests.history


class ClaudeRetentionTests(ClaudeFixture):
    def add_cookie(self, name, value):
        with sqlite3.connect(self.env.data / 'Cookies') as db:
            db.execute('INSERT INTO cookies VALUES(?,?,?)', ('.claude.ai', name, value))

    def autos(self):
        return sorted(p.parent.name for p in (self.env.store / 'profiles').glob('auto-*/profile.json'))

    def test_rotating_non_login_cookies_do_not_create_snapshots(self):
        self.handler.track_current()
        first = self.autos()
        for i in range(5):
            self.add_cookie('cf_clearance', ('rotating-%d' % i).encode())
            self.handler.track_current()
        self.assertEqual(self.autos(), first)

    def test_new_login_cookie_creates_a_snapshot(self):
        self.handler.track_current(); first = self.autos()
        with sqlite3.connect(self.env.data / 'Cookies') as db:
            db.execute("UPDATE cookies SET encrypted_value=? WHERE name='sessionKey'", (b'new-session',))
        self.handler.track_current()
        self.assertEqual(len(self.autos()), len(first) + 1)

    def test_old_snapshots_move_to_trash_and_newest_stay(self):
        for i in range(6):
            c = read_json(self.env.config); c['oauth:tokenCacheV2'] = base64.b64encode(b'rotated-%d' % i).decode()
            write_json(self.env.config, c)
            self.handler.track_current()
            time.sleep(0.002)
        kept = self.autos()
        self.assertEqual(len(kept), anthropic_mod.KEEP_SNAPSHOTS)
        tracked = read_json(self.env.store / 'tracked.json')['accounts'][A]['profile']
        self.assertIn(tracked, kept)
        trash = list((self.home / '.Trash').iterdir())
        self.assertTrue(trash)
        self.assertEqual(sum(1 for t in trash for _ in t.glob('auto-*/profile.json')), 6 - anthropic_mod.KEEP_SNAPSHOTS)

    def test_named_profiles_are_never_pruned(self):
        self.handler.save('mine')
        for i in range(5):
            c = read_json(self.env.config); c['oauth:tokenCacheV2'] = base64.b64encode(b'r-%d' % i).decode()
            write_json(self.env.config, c); self.handler.track_current()
        self.assertTrue((self.env.store / 'profiles/mine/profile.json').exists())

    def test_layout_follows_the_user_and_undo_restores_it(self):
        self.setup_profiles()  # live account is B
        layout = self.env.data / 'claude_desktop_config.json'
        prefs = {'code-projects-order.' + B: ['/p/one', '/p/two'], 'code-projects-order.' + A: ['/p/two'],
                 'dframe-code-sections': {B: {'sections': [{'id': 's1'}], 'prefsSeeded': True}}}
        write_json(layout, {'preferences': {'epitaxyPrefs': prefs, 'keep': 1}, 'other': 'é'})
        self.handler.switch('personal')
        after = read_json(layout)['preferences']['epitaxyPrefs']
        self.assertEqual(after['code-projects-order.' + A], ['/p/one', '/p/two'])
        self.assertEqual(after['dframe-code-sections'][A], {'sections': [{'id': 's1'}], 'prefsSeeded': True})
        self.assertEqual(read_json(layout)['other'], 'é')
        self.assertIn('é', layout.read_text(encoding='utf-8'))  # Same encoding Claude writes.
        self.handler.undo()
        restored = read_json(layout)['preferences']['epitaxyPrefs']
        self.assertEqual(restored['code-projects-order.' + A], ['/p/two'])
        self.assertNotIn(A, restored['dframe-code-sections'])

    def test_remove_moves_login_to_trash_and_keeps_chats(self):
        self.setup_profiles(); self.handler.track_current(); before = self.history()
        with self.assertRaisesRegex(SafetyError, 'Switch to another account'):
            self.handler.remove(B)
        result = self.handler.remove(A)
        self.assertNotIn(A, read_json(self.env.store / 'tracked.json')['accounts'])
        self.assertFalse(any(read_json(p).get('identity') == A for p in (self.env.store / 'profiles').glob('*/profile.json')))
        self.assertTrue(Path(result['path']).is_dir())
        self.assertEqual(self.history(), before)

    def test_status_rows_carry_email_plan_limits_and_freshness(self):
        self.setup_profiles(); self.handler.track_current()
        cache = usage.Cache(self.home / '.ai-account-switcher/usage.json')
        future = int(time.time()) + 3600
        cache.put('anthropic', A, {'email': 'a@example.com', 'plan': 'Max', 'at': 100, 'source': 'live',
                                   'windows': [{'label': '5h', 'used': 40, 'resets_at': future}, {'label': 'Week', 'used': 90, 'resets_at': 5}]})
        rows = {r['identity']: r for r in self.handler.status()['profiles']}
        self.assertEqual(rows[A]['email'], 'a@example.com')
        self.assertEqual(rows[A]['plan'], 'Max')
        self.assertEqual(rows[A]['windows'][0]['resets_at'], future)
        self.assertEqual(rows[A]['windows'][1]['used'], 0)  # Reset time passed.
        self.assertTrue(rows[B]['active'])
        self.assertEqual(self.handler.status()['profiles'][0]['identity'], B)  # Active first.

    def test_desktop_samples_fill_limits_for_its_accounts(self):
        self.setup_profiles(); self.handler.track_current()
        (self.env.data / 'claude-code-sessions' / B / 'org-b').mkdir(parents=True)
        write_json(self.env.data / 'plan-usage-history.json', {'samples': [
            {'t': (time.time() - 900) * 1000, 'org': 'org-b', 'u': {'fh': 10, 'sd': 20}},
            {'t': (time.time() - 60) * 1000, 'org': 'org-b', 'u': {'fh': 30, 'sd': 70}}]})
        rows = {r['identity']: r for r in self.handler.status()['profiles']}
        self.assertEqual([w['used'] for w in rows[B]['windows']], [30, 70])
        self.assertEqual(rows[B]['source'], 'app')
        self.assertFalse(rows[B]['stale'])
        self.assertEqual(rows[A]['windows'], [])


class OtherCopyTests(unittest.TestCase):
    def test_only_a_different_data_folder_is_another_copy(self):
        canon = anthropic_mod.CANONICAL_DATA
        self.assertFalse(anthropic_mod.other_copy('/Applications/Claude.app/Contents/MacOS/Claude'))
        self.assertFalse(anthropic_mod.other_copy('Claude Helper --type=renderer --user-data-dir=%s --lang=en' % canon))
        self.assertTrue(anthropic_mod.other_copy('/Applications/Claude.app/Contents/MacOS/Claude --user-data-dir=/Users/x/Claude B'))
        self.assertTrue(anthropic_mod.other_copy('Claude Helper --type=gpu --user-data-dir=/Users/x/Claude B --flag'))


class UsageParsingTests(unittest.TestCase):
    def test_codex_reply(self):
        limits = {'rateLimits': {'planType': 'plus', 'primary': {'usedPercent': 12, 'windowDurationMins': 300, 'resetsAt': 1900000000},
                                 'secondary': {'usedPercent': 55, 'windowDurationMins': 10080, 'resetsAt': 1900500000}}}
        r = usage.parse_codex(limits, {'account': {'email': 'x@example.com', 'planType': 'plus'}})
        self.assertEqual(r['plan'], 'Plus'); self.assertEqual(r['email'], 'x@example.com')
        self.assertEqual([(w['label'], w['used'], w['resets_at']) for w in r['windows']],
                         [('5h', 12.0, 1900000000), ('Week', 55.0, 1900500000)])

    def test_codex_free_single_window(self):
        r = usage.parse_codex({'rateLimits': {'primary': {'usedPercent': 0, 'windowDurationMins': 43200, 'resetsAt': 1900000000}}}, {})
        self.assertEqual(r['windows'][0]['label'], '30d')

    def test_claude_reply(self):
        r = usage.parse_claude({'subscription_type': 'max', 'rate_limits': {
            'five_hour': {'utilization': 71, 'resets_at': '2026-12-14T23:00:00Z'}, 'seven_day': {'utilization': 77}}})
        self.assertEqual(r['plan'], 'Max')
        self.assertEqual(r['windows'][0]['resets_at'], 1797289200)
        self.assertNotIn('resets_at', r['windows'][1])
        self.assertIsNone(usage.parse_claude({'rate_limits': None}))

    def test_old_readings_renew_and_go_stale(self):
        t = 1_800_000_000
        w = usage.settle([{'label': '5h', 'used': 100, 'minutes': 300}, {'label': 'Week', 'used': 54, 'minutes': 10080}],
                         observed=t - 4 * 86400, at=t)
        self.assertEqual((w[0]['used'], w[0].get('renewed')), (0.0, True))
        self.assertEqual(w[1]['used'], 54)  # Week may not have renewed yet.
        self.assertTrue(usage.stale(t - 4 * 3600, at=t))
        self.assertFalse(usage.stale(t - 600, at=t))
        self.assertTrue(usage.stale(None))

    def test_rollout_reading_respects_switch_time(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / '2026/12/14'; p.mkdir(parents=True)
            line = {'timestamp': '2026-12-14T10:00:00Z', 'payload': {'type': 'token_count', 'rate_limits': {
                'primary': {'used_percent': 33, 'window_minutes': 300, 'resets_at': 1900000000}}}}
            (p / 'rollout-x.jsonl').write_text(json.dumps(line) + '\n')
            self.assertEqual(usage.codex_rollout_reading(d)['windows'][0]['used'], 33)
            self.assertIsNone(usage.codex_rollout_reading(d, since=1797300000))


def token(email, account, user='user-1', plan='plus'):
    body = base64.urlsafe_b64encode(json.dumps({'email': email, 'https://api.openai.com/auth': {
        'chatgpt_plan_type': plan, 'chatgpt_account_id': account, 'chatgpt_user_id': user}}).encode()).decode().rstrip('=')
    return json.dumps({'tokens': {'id_token': 'h.' + body + '.s', 'account_id': account, 'refresh_token': 'secret-refresh'}})


FAKE_SERVER = r"""#!/usr/bin/python3
import json, os, sys
home = os.environ['CODEX_HOME']
with open(os.path.join(os.path.dirname(os.path.dirname(home)), 'seen.json'), 'w') as f:  # probe env is cleaned
    f.write(open(os.path.join(home, 'auth.json')).read())
for line in sys.stdin:
    m = json.loads(line)
    if m.get('id') == 1:
        print(json.dumps({'id': 1, 'result': {}}), flush=True)
    elif m.get('id') == 2:
        print(json.dumps({'id': 2, 'result': {'rateLimits': {'planType': 'pro', 'primary': {
            'usedPercent': 40, 'windowDurationMins': 10080, 'resetsAt': 1900000000}}}}), flush=True)
    elif m.get('id') == 3:
        print(json.dumps({'id': 3, 'result': {'account': {'email': 'p@example.com'}}}), flush=True)
"""


class ReadOnlyProbeTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.temp = tempfile.TemporaryDirectory(); self.root = Path(self.temp.name)
        self.server = self.root / 'codex'; self.server.write_text(FAKE_SERVER); self.server.chmod(0o755)
        (self.root / 'live').mkdir(); (self.root / 'work').mkdir()
        self.patches = [patch.object(usage, 'codex_cli', return_value=str(self.server))]
        for p in self.patches: p.start()

    def tearDown(self):
        for p in self.patches: p.stop()
        self.temp.cleanup()

    def live(self, expires_in):
        access = 'h.' + base64.urlsafe_b64encode(json.dumps({'exp': int(time.time()) + expires_in}).encode()).decode().rstrip('=') + '.s'
        data = json.loads(token('p@example.com', 'acct-p')); data['tokens']['access_token'] = access
        path = self.root / 'live/auth.json'; path.write_text(json.dumps(data)); return path

    def test_in_use_login_is_read_without_its_refresh_token(self):
        path = self.live(3600); before = path.read_bytes()
        reading, refreshed = usage.probe_codex(path, read_only=True, workdir=self.root / 'work')
        self.assertEqual(reading['windows'][0]['used'], 40.0)
        self.assertIsNone(refreshed)
        seen = json.loads((self.root / 'seen.json').read_text())
        self.assertEqual(seen['tokens']['refresh_token'], '')
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(list((self.root / 'work').iterdir()), [])  # Temporary copy removed.

    def test_nearly_expired_in_use_login_is_left_to_codex(self):
        path = self.live(60)
        self.assertEqual(usage.probe_codex(path, read_only=True, workdir=self.root / 'work'), (None, None))
        self.assertFalse((self.root / 'seen.json').exists())


class OpenAITests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name)
        self.store = self.home / '.codex-accounts'
        for name, email, acct in (('work', 'w@example.com', 'acct-w'), ('home', 'h@example.com', 'acct-h')):
            (self.store / name).mkdir(parents=True)
            (self.store / name / 'auth.json').write_text(token(email, acct))
        (self.store / 'backups').mkdir()
        (self.store / 'active').write_text('work\n')
        (self.home / '.codex').mkdir()
        (self.home / '.codex/auth.json').write_text(token('w@example.com', 'acct-w'))
        env = {'CODEX_ACCOUNTS_DIR': str(self.store), 'CODEX_HOME': str(self.home / '.codex')}
        self.patch = patch.dict(os.environ, env); self.patch.start()
        self.p = OpenAI(ROOT / 'bin', self.home)

    def tearDown(self):
        self.patch.stop(); self.temp.cleanup()

    def test_claims_never_return_tokens(self):
        c = claims((self.store / 'work/auth.json').read_bytes())
        self.assertEqual(c['email'], 'w@example.com'); self.assertEqual(c['plan'], 'Plus')
        self.assertNotIn('secret', json.dumps(c))

    def test_status_lists_emails_active_first_and_no_secrets(self):
        s = self.p.status()
        self.assertEqual([r['email'] for r in s['profiles']], ['w@example.com', 'h@example.com'])
        self.assertTrue(s['profiles'][0]['active'])
        self.assertNotIn('secret', json.dumps(s))
        self.assertEqual(s['blockers'], [])

    def test_status_flags_an_unsaved_live_login(self):
        (self.home / '.codex/auth.json').write_text(token('n@example.com', 'acct-new'))
        self.assertTrue(self.p.status()['blockers'])

    def test_remove_moves_to_trash_and_refuses_active(self):
        with self.assertRaisesRegex(SafetyError, 'Switch to another'):
            self.p.remove('work')
        with self.assertRaises(SafetyError):
            self.p.remove('backups')
        r = self.p.remove('home')
        self.assertFalse((self.store / 'home').exists())
        self.assertTrue((Path(r['path']) / 'auth.json').exists())
        self.assertTrue(str(r['path']).startswith(str(self.home / '.Trash')))

    def test_probe_writes_refreshed_login_back_for_same_account_only(self):
        fresh = token('h@example.com', 'acct-h').replace('secret-refresh', 'rotated')
        reading = {'windows': [{'label': '5h', 'used': 5.0}], 'plan': 'Plus', 'email': 'h@example.com'}
        with patch.object(usage, 'probe_codex', return_value=(reading, fresh.encode())):
            self.p.refresh_usage(force=True)
        self.assertIn('rotated', (self.store / 'home/auth.json').read_text())
        self.assertIn('secret-refresh', (self.store / 'work/auth.json').read_text())  # In-use login never rewritten.
        other = token('x@example.com', 'acct-other').encode()
        with patch.object(usage, 'probe_codex', return_value=(reading, other)):
            self.p.refresh_usage(force=True)
        self.assertIn('acct-h', (self.store / 'home/auth.json').read_text())
        row = [r for r in self.p.status()['profiles'] if r['name'] == 'home'][0]
        self.assertEqual(row['windows'][0]['used'], 5.0); self.assertEqual(row['source'], 'live')

    def test_failed_probe_marks_sign_in_needed(self):
        with patch.object(usage, 'probe_codex', return_value=(None, None)):
            self.p.refresh_usage(force=True)
        row = [r for r in self.p.status()['profiles'] if r['name'] == 'home'][0]
        self.assertTrue(row['needs_login'])


if __name__ == '__main__':
    unittest.main()
