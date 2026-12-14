"""Blast-radius tests: real isolated files, SQLite cookies and failure recovery."""
import base64
import hashlib
import json
import os
from pathlib import Path
import plistlib
import sqlite3
import subprocess
import struct
import tempfile
import unittest
from unittest.mock import patch
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from account_switcher import backup
from account_switcher.common import SafetyError, digest, read_json, write_json
from account_switcher.providers.anthropic import Anthropic, Environment
from account_switcher.providers.openai import OpenAI

A = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
B = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'


class ClaudeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.home = self.root / 'home'
        self.app = self.root / 'Claude.app'
        (self.app / 'Contents').mkdir(parents=True)
        (self.app / 'Contents/Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': 'com.anthropic.claudefordesktop', 'CFBundleShortVersionString': '4.16336.0'}))
        resources = self.app / 'Contents/Resources'
        resources.mkdir()
        self.runtime_source = ('"oauth:tokenCache" "oauth:tokenCacheV2" lastKnownAccountUuid '
                               'safeStorage.encryptString safeStorage.decryptString '
                               'claude-code-sessions cliSessionId lastActivityAt local_')
        self.write_runtime(self.runtime_source)
        self.env = Environment(self.home, self.app, self.home / '.ai-account-switcher/anthropic', 'test-machine')
        self.env.data.mkdir(parents=True)
        (self.home / '.claude/projects/project').mkdir(parents=True)
        (self.home / '.claude/projects/project/session.jsonl').write_text('unmodified private history\n')
        (self.env.data / 'claude-code-sessions/account-a/org-a').mkdir(parents=True)
        (self.env.data / 'claude-code-sessions/account-a/org-a/local_1.json').write_text('{"bridgeSessionId":"do-not-reassign"}')
        self.processes = []
        self.handler = Anthropic(self.env, lambda: self.processes)
        self.login(A)
        self.backups = self.root / 'backups'; self.backups.mkdir()

    def write_runtime(self, source):
        payload = source.encode()
        header = json.dumps({'files': {'.vite': {'files': {'build': {'files': {
            'main.js': {'offset': '0', 'size': len(payload)}}}}}}}).encode()
        (self.app / 'Contents/Resources/app.asar').write_bytes(
            struct.pack('<4I', 4, len(header) + 8, len(header) + 4, len(header)) + header + payload)

    def tearDown(self):
        self.temp.cleanup()

    def login(self, identity):
        write_json(self.env.config, {'lastKnownAccountUuid': identity, 'oauth:tokenCacheV2': base64.b64encode(('encrypted-' + identity).encode()).decode(), 'theme': 'dark', 'unrelated': {'must': 'stay'}})
        p = self.env.data / 'Cookies'
        if p.exists(): p.unlink()
        with sqlite3.connect(p) as db:
            db.execute('CREATE TABLE cookies(host_key TEXT, name TEXT, encrypted_value BLOB)')
            db.execute('INSERT INTO cookies VALUES(?,?,?)', ('.claude.ai', 'sessionKey', ('encrypted-cookie-' + identity).encode()))

    def setup_profiles(self):
        self.handler.make_backup(self.backups)
        self.handler.save('personal')
        self.login(B)
        self.handler.save('work')

    def history(self):
        return {str(p.relative_to(self.home)): digest(p) for p in self.home.rglob('*') if p.is_file() and (p.suffix == '.jsonl' or p.name == 'local_1.json')}

    def test_cold_backup_covers_history_and_preserves_source(self):
        before = self.history(); result = self.handler.make_backup(self.backups)
        root = Path(result['path']); manifest = backup.verify(root)
        self.assertEqual(before, self.history())
        self.assertTrue(any(e['path'].endswith('session.jsonl') for e in manifest['entries']))
        self.assertEqual((root.stat().st_mode & 0o777), 0o700)
        self.assertEqual(((root / 'data/desktop/config.json').stat().st_mode & 0o777), 0o600)

    def test_switch_round_trip_preserves_histories_and_preferences(self):
        self.setup_profiles(); before = self.history()
        result = self.handler.switch('personal')
        self.assertEqual(read_json(self.env.config)['lastKnownAccountUuid'], A)
        self.assertEqual(read_json(self.env.config)['theme'], 'dark')
        self.assertEqual(read_json(self.env.config)['unrelated'], {'must': 'stay'})
        self.assertEqual(self.history(), before)
        self.handler.switch('work')
        self.assertEqual(read_json(self.env.config)['lastKnownAccountUuid'], B)
        self.assertEqual(self.history(), before)
        self.assertTrue((self.env.store / 'transactions' / result['transaction'] / 'config.json').exists())
        self.assertEqual(len(list((self.env.store / 'profiles').glob('recovery-*/profile.json'))), 2)

    def test_undo_keeps_new_preferences_and_history(self):
        self.setup_profiles(); before = self.history(); self.handler.switch('personal')
        c = read_json(self.env.config); c['theme'] = 'light'; write_json(self.env.config, c)
        self.handler.undo()
        self.assertEqual(read_json(self.env.config)['lastKnownAccountUuid'], B)
        self.assertEqual(read_json(self.env.config)['theme'], 'light')
        self.assertEqual(self.history(), before)

    def test_save_automatically_captures_login_without_manual_backup(self):
        before = self.env.config.read_bytes()
        self.handler.save('personal')
        root, meta, fields = self.handler.capsule('personal')
        self.assertEqual(fields['lastKnownAccountUuid'], A)
        self.assertEqual(before, self.env.config.read_bytes())
        self.assertEqual(digest(root / 'Cookies'), meta['cookies_sha256'])

    def test_running_workers_block_save_backup_switch(self):
        self.setup_profiles(); before = self.env.config.read_bytes(); self.processes[:] = [123, 456]
        for operation in [lambda: self.handler.save('new'), lambda: self.handler.make_backup(self.backups), lambda: self.handler.switch('personal')]:
            with self.assertRaisesRegex(SafetyError, 'still running a task'): operation()
        self.assertEqual(self.env.config.read_bytes(), before)

    def test_app_updates_switch_old_profiles_and_undo_automatically(self):
        self.setup_profiles()
        before = self.history()
        for version in ('5.11492.5', '99.0.0'):
            info = self.app / 'Contents/Info.plist'
            data = plistlib.loads(info.read_bytes())
            data['CFBundleShortVersionString'] = version
            info.write_bytes(plistlib.dumps(data))
            self.handler.preflight('personal')
            self.handler.switch('personal')
            self.handler.undo()
            self.assertEqual(read_json(self.env.config)['lastKnownAccountUuid'], B)
            self.assertEqual(before, self.history())

    def test_changed_runtime_contract_blocks_before_any_write(self):
        self.setup_profiles()
        before = self.env.config.read_bytes()
        for source in (self.runtime_source + ' "oauth:tokenCacheV3"',
                       self.runtime_source.replace('safeStorage.decryptString', ''),
                       self.runtime_source.replace('cliSessionId', 'newSessionId')):
            self.write_runtime(source)
            with self.assertRaisesRegex(SafetyError, 'storage format changed'):
                self.handler.preflight('personal')
            self.assertEqual(before, self.env.config.read_bytes())

    def test_staged_update_blocks_account_changes(self):
        self.handler.make_backup(self.backups); c = read_json(self.env.config); c['updaterBannerStagedAt'] = {'version': 'new'}; write_json(self.env.config, c)
        with self.assertRaisesRegex(SafetyError, 'pending update'): self.handler.save('personal')
        self.assertFalse(self.handler.status()['ready'])

    def test_unknown_auth_schema_is_blocked(self):
        self.handler.make_backup(self.backups); c = read_json(self.env.config); c['oauth:tokenCacheV3'] = 'unknown'; write_json(self.env.config, c)
        with self.assertRaisesRegex(SafetyError, 'unknown authentication'): self.handler.save('personal')

    def test_bad_profile_name_cannot_escape(self):
        self.handler.make_backup(self.backups)
        for name in ['../escape', '/absolute', '.', '..', 'has space', '-bad']:
            with self.assertRaises(SafetyError): self.handler.save(name)

    def test_profiles_never_overwritten(self):
        self.setup_profiles(); p = self.env.store / 'profiles/personal/auth.json'; before = p.read_bytes()
        with self.assertRaisesRegex(SafetyError, 'already exists'): self.handler.save('personal')
        self.assertEqual(p.read_bytes(), before)

    def test_cross_machine_capsule_blocked(self):
        self.setup_profiles(); self.env.machine = 'different-machine'
        # Receipt is bound to the same machine too.
        with self.assertRaises(SafetyError): self.handler.switch('personal')

    def test_corrupt_capsule_blocked_before_live_write(self):
        self.setup_profiles(); before = self.env.config.read_bytes()
        (self.env.store / 'profiles/personal/Cookies').write_bytes(b'corrupt')
        with self.assertRaisesRegex(SafetyError, 'verification failed'): self.handler.switch('personal')
        self.assertEqual(before, self.env.config.read_bytes())

    def test_cookie_sidecars_are_retained_for_undo(self):
        self.setup_profiles(); sidecar = self.env.data / 'Cookies-shm'; sidecar.write_bytes(b'old-shm')
        self.handler.switch('personal'); self.assertFalse(sidecar.exists())
        self.handler.undo(); self.assertEqual(sidecar.read_bytes(), b'old-shm')

    def test_failure_after_config_write_rolls_back(self):
        self.setup_profiles(); before = self.env.config.read_bytes(); cookies = (self.env.data / 'Cookies').read_bytes()
        from account_switcher.providers import anthropic
        original = anthropic.atomic
        calls = []
        def fail_once(path, data):
            if Path(path) == self.env.data / 'Cookies' and not calls:
                calls.append(True); raise OSError('simulated disk failure')
            return original(path, data)
        with patch.object(anthropic, 'atomic', fail_once):
            with self.assertRaises(OSError): self.handler.switch('personal')
        self.assertEqual(json.loads(before), read_json(self.env.config))
        self.assertEqual(cookies, (self.env.data / 'Cookies').read_bytes())
        self.assertFalse(self.handler.pending())

    def test_reopen_mid_switch_leaves_recoverable_journal(self):
        self.setup_profiles(); from account_switcher.providers import anthropic
        original = anthropic.write_json
        def reopen(path, value):
            original(path, value)
            if Path(path) == self.env.config and value.get('lastKnownAccountUuid') == A:
                self.processes[:] = [123]
        with patch.object(anthropic, 'write_json', reopen):
            with self.assertRaisesRegex(SafetyError, 'Recovery files are retained'): self.handler.switch('personal')
        self.assertTrue(self.handler.pending()); self.assertFalse(self.handler.status()['ready'])
        self.processes[:] = []; self.handler.undo()
        self.assertEqual(read_json(self.env.config)['lastKnownAccountUuid'], B)

    def test_insufficient_disk_space_keeps_data(self):
        before = self.history()
        with patch('account_switcher.backup.shutil.disk_usage', return_value=type('Usage', (), {'free': 0})()):
            with self.assertRaisesRegex(SafetyError, 'Not enough backup space'): self.handler.make_backup(self.backups)
        self.assertEqual(before, self.history()); self.assertEqual(list(self.backups.iterdir()), [])

    def test_backup_destination_cannot_recurse(self):
        with self.assertRaisesRegex(SafetyError, 'outside Claude data'): self.handler.make_backup(self.env.data)

    def test_backup_corruption_detected(self):
        result = self.handler.make_backup(self.backups)
        (Path(result['path']) / 'data/code/projects/project/session.jsonl').write_text('changed')
        with self.assertRaisesRegex(SafetyError, 'verification failed'): self.handler.verify_backup()

    def test_symlink_profile_rejected(self):
        self.setup_profiles(); p = self.env.store / 'profiles/link'; p.symlink_to(self.env.store / 'profiles/personal', target_is_directory=True)
        with self.assertRaisesRegex(SafetyError, 'symbolic link'): self.handler.switch('link')

    def test_status_never_returns_secrets(self):
        self.setup_profiles(); s = json.dumps(self.handler.status())
        self.assertNotIn('encrypted-', s); self.assertNotIn('oauth:', s)
        self.assertIn('personal', s)

    def test_no_keychain_access_or_runtime_stop(self):
        with patch('subprocess.run', side_effect=AssertionError('no external commands')), patch('subprocess.check_output', side_effect=AssertionError('no external commands')):
            self.setup_profiles(); self.handler.switch('personal'); self.handler.undo()

    def test_optional_history_backup_does_not_block_auth_only_switch(self):
        self.setup_profiles(); before = self.history()
        receipt = read_json(self.env.store / 'backup.json')
        (Path(receipt['path']) / 'data/code/projects/project/session.jsonl').write_text('corruption')
        self.handler.switch('personal')
        self.assertEqual(read_json(self.env.config)['lastKnownAccountUuid'], A)
        self.assertEqual(before, self.history())
        with self.assertRaisesRegex(SafetyError, 'verification failed'): self.handler.verify_backup()

    def test_switch_automatically_backs_up_complete_write_set(self):
        self.handler.save('personal'); self.login(B); self.handler.save('work')
        before_config = self.env.config.read_bytes(); before_cookies = (self.env.data / 'Cookies').read_bytes(); before_history = self.history()
        result = self.handler.switch('personal')
        transaction = self.env.store / 'transactions' / result['transaction']
        self.assertEqual((transaction / 'config.json').read_bytes(), before_config)
        self.assertEqual((transaction / 'Cookies').read_bytes(), before_cookies)
        self.assertEqual(before_history, self.history())
        self.handler.undo(); self.assertEqual(read_json(self.env.config)['lastKnownAccountUuid'], B)

    def test_preflight_checks_compatibility_before_requesting_quit(self):
        self.handler.save('personal'); self.processes[:] = [123]
        # A running app is normal before native lifecycle handling, not a manual blocker.
        self.assertEqual(self.handler.preflight('personal')['message'], 'Ready.')
        c = read_json(self.env.config); c['updaterBannerStagedAt'] = {'version': 'new'}; write_json(self.env.config, c)
        with self.assertRaisesRegex(SafetyError, 'pending update'): self.handler.preflight('personal')
        self.assertEqual(self.processes, [123])

    def test_missing_target_is_rejected_in_preflight(self):
        before = self.env.config.read_bytes()
        with self.assertRaises(SafetyError): self.handler.preflight('missing')
        self.assertEqual(before, self.env.config.read_bytes())

    def test_concurrent_change_before_commit_is_not_overwritten(self):
        self.setup_profiles()
        from account_switcher.providers import anthropic
        original = anthropic.write_json
        def change_after_prepare(path, value):
            original(path, value)
            if Path(path).name == 'journal.json' and value.get('phase') == 'prepared':
                c = read_json(self.env.config); c['concurrent'] = 'preserve'; original(self.env.config, c)
        with patch.object(anthropic, 'write_json', change_after_prepare):
            with self.assertRaisesRegex(SafetyError, 'changed before'): self.handler.switch('personal')
        self.assertEqual(read_json(self.env.config)['concurrent'], 'preserve')
        self.assertEqual(read_json(self.env.config)['lastKnownAccountUuid'], B)
        self.assertFalse(self.handler.pending())

    def test_concurrent_preference_edit_during_capture_is_kept(self):
        self.setup_profiles()
        original = self.handler._capture
        def edit_after_capture(name, config):
            result = original(name, config)
            current = read_json(self.env.config); current['concurrent'] = 'keep'; write_json(self.env.config, current)
            return result
        with patch.object(self.handler, '_capture', edit_after_capture):
            with self.assertRaisesRegex(SafetyError, 'changed before'): self.handler.switch('personal')
        self.assertEqual(read_json(self.env.config)['concurrent'], 'keep')
        self.assertEqual(read_json(self.env.config)['lastKnownAccountUuid'], B)

    def test_recovery_preimages_all_verified_before_any_restore(self):
        self.setup_profiles(); self.handler.switch('personal'); before = self.env.config.read_bytes()
        p = next((self.env.store / 'transactions').glob('*/Cookies')); p.write_bytes(b'corrupt')
        with self.assertRaisesRegex(SafetyError, 'verification failed'): self.handler.undo()
        self.assertEqual(before, self.env.config.read_bytes())


    def test_auto_capture_runs_without_quitting_or_changing_live_files(self):
        self.processes[:] = [123, 456]
        before = {p: p.read_bytes() for p in [self.env.config, self.env.data / 'Cookies']}
        histories = self.history()
        state = self.handler.status()
        self.assertEqual(len(state['profiles']), 1)
        self.assertTrue(state['active'])
        self.assertEqual(self.processes, [123, 456])
        for p, value in before.items(): self.assertEqual(p.read_bytes(), value)
        self.assertEqual(histories, self.history())
        root, meta, fields = self.handler.capsule(state['active'])
        self.assertEqual(fields['lastKnownAccountUuid'], A)
        self.assertEqual((root / 'auth.json').stat().st_mode & 0o777, 0o600)

    def test_auto_capture_repeated_refresh_does_not_duplicate_accounts_or_snapshots(self):
        first = self.handler.status()
        again = self.handler.status()
        self.assertEqual(first['active'], again['active'])
        self.assertEqual(len(again['profiles']), 1)
        self.assertEqual(len(list((self.env.store / 'profiles').iterdir())), 1)

    def test_auto_capture_tracks_A_B_A_without_manual_save(self):
        first = self.handler.status(); first_name = first['active']
        self.login(B); second = self.handler.status()
        self.assertEqual(len(second['profiles']), 2)
        self.assertNotEqual(first_name, second['active'])
        self.login(A); third = self.handler.status()
        self.assertEqual(third['active'], first_name)
        self.assertEqual(len(third['profiles']), 2)

    def test_auto_capture_refreshes_tokens_and_retains_previous_snapshot(self):
        first = self.handler.status(); original = self.handler.profile_dir(first['active'])
        config = read_json(self.env.config); config['oauth:tokenCacheV2'] = base64.b64encode(b'fresh-encrypted-cache').decode(); write_json(self.env.config, config)
        second = self.handler.status()
        self.assertNotEqual(first['active'], second['active'])
        self.assertTrue(original.exists())
        self.assertEqual(len(second['profiles']), 1)
        self.assertEqual(self.handler.capsule(second['active'])[2]['oauth:tokenCacheV2'], config['oauth:tokenCacheV2'])

    def test_auto_capture_ignores_cookie_last_access_changes(self):
        with sqlite3.connect(self.env.data / 'Cookies') as db:
            db.execute('ALTER TABLE cookies ADD COLUMN last_access_utc INTEGER DEFAULT 1')
        first = self.handler.status()
        with sqlite3.connect(self.env.data / 'Cookies') as db: db.execute('UPDATE cookies SET last_access_utc=2')
        self.assertEqual(first['active'], self.handler.status()['active'])
        self.assertEqual(len(list((self.env.store / 'profiles').iterdir())), 1)

    def test_auto_capture_observes_cookie_credential_rotation(self):
        first = self.handler.status()
        with sqlite3.connect(self.env.data / 'Cookies') as db: db.execute('UPDATE cookies SET encrypted_value=?', (b'rotated-cookie',))
        second = self.handler.status()
        self.assertNotEqual(first['active'], second['active']); self.assertEqual(len(second['profiles']), 1)

    def test_auto_capture_is_not_blocked_by_a_pending_update(self):
        c = read_json(self.env.config); c['updaterBannerStagedAt'] = {'version': 'new'}; write_json(self.env.config, c)
        self.processes[:] = [123]
        state = self.handler.status()
        self.assertEqual(len(state['profiles']), 1); self.assertFalse(state['ready'])
        self.assertTrue(state['active'])
        with self.assertRaisesRegex(SafetyError, 'pending update'): self.handler.preflight(state['active'])

    def test_auto_capture_discards_an_account_change_during_snapshot(self):
        fields = self.handler.auth(read_json(self.env.config)); changed = dict(fields); changed['lastKnownAccountUuid'] = B
        with patch.object(self.handler, 'auth', side_effect=[fields, changed]): self.handler.track_current()
        self.assertFalse((self.env.store / 'tracked.json').exists())
        self.assertEqual(list(self.env.store.glob('.tracking-*')), [])
        self.assertFalse((self.env.store / 'profiles').exists())

    def test_auto_capture_uses_only_a_matching_account_email(self):
        write_json(self.home / '.claude.json', {'oauthAccount': {'accountUuid': A, 'emailAddress': 'personal@example.com'}})
        state = self.handler.status(); self.assertEqual(state['profiles'][0]['display_name'], 'personal@example.com')
        self.login(B); state = self.handler.status()
        active = next(p for p in state['profiles'] if p['name'] == state['active'])
        self.assertNotEqual(active['display_name'], 'personal@example.com')

    def test_auto_capture_works_when_optional_account_label_is_corrupt(self):
        (self.home / '.claude.json').write_text('invalid JSON')
        state = self.handler.status(); self.assertEqual(len(state['profiles']), 1)

    def test_auto_capture_uses_committed_wal_snapshot(self):
        with sqlite3.connect(self.env.data / 'Cookies') as db:
            db.execute('PRAGMA journal_mode=WAL'); db.execute('UPDATE cookies SET encrypted_value=?', (b'committed-in-wal',)); db.commit()
            state = self.handler.status()
            root, _, _ = self.handler.capsule(state['active'])
            with sqlite3.connect(root / 'Cookies') as copy:
                self.assertEqual(copy.execute('SELECT encrypted_value FROM cookies').fetchone()[0], b'committed-in-wal')

    def test_auto_capture_keeps_saved_accounts_when_live_cookie_db_is_invalid(self):
        first = self.handler.status()
        self.login(B); (self.env.data / 'Cookies').write_bytes(b'not-sqlite')
        state = self.handler.status(); self.assertEqual(len(state['profiles']), 1)
        self.assertEqual(state['profiles'][0]['name'], first['active'])

    def test_auto_capture_recovers_visible_accounts_without_the_index(self):
        self.handler.status(); self.login(B); self.handler.status()
        (self.env.store / 'tracked.json').write_text('broken-index')
        state = self.handler.status()
        self.assertEqual(len(state['profiles']), 2)
        self.assertTrue(state['active'])

    def test_auto_capture_after_app_update_does_not_create_repeated_revisions(self):
        self.handler.status()
        info = self.app / 'Contents/Info.plist'; data = plistlib.loads(info.read_bytes()); data['CFBundleShortVersionString'] = '99.0.0'; info.write_bytes(plistlib.dumps(data))
        first = self.handler.status(); again = self.handler.status()
        self.assertEqual(first['active'], again['active'])
        self.assertEqual(len(first['profiles']), 1)
        self.assertEqual(len(list((self.env.store / 'profiles').iterdir())), 2)
        self.assertTrue(first['ready'])

    def test_auto_capture_repairs_corrupt_revision_once_without_overwriting_it(self):
        first = self.handler.status(); damaged = self.handler.profile_dir(first['active']) / 'Cookies'; damaged.write_bytes(b'corrupt-retained')
        repaired = self.handler.status(); again = self.handler.status()
        self.assertNotEqual(first['active'], repaired['active'])
        self.assertEqual(repaired['active'], again['active'])
        self.assertEqual(damaged.read_bytes(), b'corrupt-retained')
        self.assertEqual(len(list((self.env.store / 'profiles').iterdir())), 2)

    def test_auto_capture_and_outgoing_recovery_do_not_duplicate_menu_rows(self):
        first = self.handler.status(); self.login(B); self.handler.status()
        self.handler.switch(first['active']); state = self.handler.status()
        self.assertEqual(len(state['profiles']), 2)
        self.assertEqual(len({p['identity'] for p in state['profiles']}), 2)


    def test_add_account_preserves_all_non_auth_config_and_history(self):
        before = read_json(self.env.config); cookies = (self.env.data / 'Cookies').read_bytes(); history = self.history()
        result = self.handler.begin_login()
        after = read_json(self.env.config)
        self.assertEqual(after, {k:v for k,v in before.items() if k not in ['oauth:tokenCache', 'oauth:tokenCacheV2', 'lastKnownAccountUuid']})
        self.assertFalse((self.env.data / 'Cookies').exists())
        journal = self.env.store / 'transactions' / result['transaction']
        self.assertEqual((journal / 'Cookies').read_bytes(), cookies)
        self.assertEqual(read_json(journal / 'config.json'), before)
        self.assertEqual(history, self.history())
        self.assertEqual(len(read_json(self.env.store / 'tracked.json')['accounts']), 1)

    def test_add_account_failure_rolls_back_login(self):
        before = read_json(self.env.config)
        from account_switcher.providers import anthropic
        original = anthropic.write_json
        called = []
        def fail_once(path, value):
            if Path(path) == self.env.config and not called:
                called.append(True); raise OSError('simulated write failure')
            return original(path, value)
        with patch.object(anthropic, 'write_json', fail_once):
            with self.assertRaises(OSError): self.handler.begin_login()
        self.assertEqual(before, read_json(self.env.config)); self.assertFalse(self.handler.pending())

    def test_undo_new_login_works_while_signed_out(self):
        before = read_json(self.env.config); cookies = (self.env.data / 'Cookies').read_bytes()
        self.handler.begin_login(); self.handler.undo()
        self.assertEqual(before, read_json(self.env.config)); self.assertEqual(cookies, (self.env.data / 'Cookies').read_bytes())

    def test_switch_saved_account_works_from_signed_out_state(self):
        self.handler.save('personal'); self.handler.begin_login()
        self.handler.preflight('personal'); self.handler.switch('personal')
        self.assertEqual(read_json(self.env.config)['lastKnownAccountUuid'], A)

    def test_add_login_preflight_accepts_a_first_signed_out_login(self):
        write_json(self.env.config, {'theme':'dark'})
        self.assertEqual(self.handler.preflight(adding=True)['message'], 'Ready.')

    def test_stale_update_banner_for_current_version_does_not_block_switching(self):
        c = read_json(self.env.config); c['updaterBannerStagedAt']={'version':'Claude 4.16336.0'}; c['updaterStagedPayloadKind']={'version':'4.16336.0'}; write_json(self.env.config,c)
        self.assertEqual(self.handler.preflight(adding=True)['message'], 'Ready.')

    def test_compatible_runtime_reuses_captures_across_versions(self):
        info = self.app / 'Contents/Info.plist'; data = plistlib.loads(info.read_bytes()); data['CFBundleShortVersionString'] = '5.1231.0'; info.write_bytes(plistlib.dumps(data))
        self.handler.save('personal'); self.login(B)
        data['CFBundleShortVersionString'] = '5.1231.2'; info.write_bytes(plistlib.dumps(data))
        self.handler.preflight('personal'); self.handler.switch('personal')
        self.assertEqual(read_json(self.env.config)['lastKnownAccountUuid'], A)
        data['CFBundleShortVersionString'] = '4.16336.0'; info.write_bytes(plistlib.dumps(data))
        self.assertEqual(self.handler.capsule('personal')[2]['lastKnownAccountUuid'], A)

    def test_browser_native_hosts_do_not_block_closed_desktop(self):
        from account_switcher.providers.anthropic import running_processes
        with patch('subprocess.check_output', return_value='123 /Applications/Claude.app/Contents/Helpers/chrome-native-host\n'):
            self.assertEqual(running_processes(), [])
        with patch('subprocess.check_output', return_value='123 /Applications/Claude.app/Contents/MacOS/Claude\n456 /Users/fixture/Library/Application Support/Claude/claude-code/2.1.317/cli/claude.app/Contents/MacOS/claude\n'):
            self.assertEqual(running_processes(), [123,456])

    def test_shutdown_helpers_do_not_claim_a_task_is_running(self):
        from account_switcher.providers.anthropic import running_processes
        helpers = ('/Applications/Claude.app/Contents/Frameworks/Electron Framework.framework/Helpers/chrome_crashpad_handler',
                   '/Applications/Claude.app/Contents/Helpers/disclaimer',
                   '/Applications/Claude.app/Contents/Helpers/chrome-native-host')
        snapshot = ''.join('%d %s\n' % (100 + i, exe) for i, exe in enumerate(helpers))
        with patch('subprocess.check_output', return_value=snapshot):
            self.assertEqual(running_processes(), [])

    def test_ignoring_launchers_still_blocks_real_workers_and_unknown_helpers(self):
        from account_switcher.providers.anthropic import running_processes
        snapshot = ('100 /Applications/Claude.app/Contents/Helpers/disclaimer\n'
                    '101 /Users/fixture/Library/Application Support/Claude/claude-code/2.1.330/4262a1273231/claude.app/Contents/MacOS/claude\n'
                    '102 /Applications/Claude.app/Contents/Helpers/unknown-helper\n'
                    '103 /Applications/Claude.app/Contents/MacOS/Claude\n'
                    '104 /Applications/Claude.app/Contents/Frameworks/Claude Helper (Renderer).app/Contents/MacOS/Claude Helper (Renderer)\n')
        with patch('subprocess.check_output', return_value=snapshot):
            self.assertEqual(running_processes(), [101, 102, 103, 104])

    def native_history(self):
        org = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc'
        sid = 'local_dddddddd-dddd-4ddd-8ddd-dddddddddddd'
        roots = [self.env.data / 'claude-code-sessions' / account / org for account in (A, B)]
        for root in roots: root.mkdir(parents=True)
        write_json(roots[0] / (sid + '.json'), {'sessionId': sid, 'title': 'Original', 'lastActivityAt': 1})
        return roots[0] / (sid + '.json'), roots[1] / (sid + '.json')

    def test_switch_automatically_carries_native_history(self):
        self.setup_profiles(); a,b=self.native_history()
        self.handler.switch('personal'); self.handler.switch('work')
        self.assertEqual(read_json(b)['title'],'Original')
        write_json(b,{**read_json(b),'title':'New account progress'})
        self.handler.switch('personal')
        self.assertEqual(read_json(a)['title'],'New account progress')

    def test_history_failure_restores_login_and_preserves_source(self):
        self.setup_profiles(); a,b=self.native_history();before=self.env.config.read_bytes()
        with patch.object(self.handler.history,'apply',side_effect=OSError('simulated disk failure')):
            with self.assertRaises(OSError):self.handler.switch('personal')
        self.assertEqual(self.env.config.read_bytes(),before)
        self.assertEqual(read_json(a)['title'],'Original');self.assertFalse(b.exists())

    def test_completed_undo_keeps_newer_history_progress(self):
        self.setup_profiles(); a,b=self.native_history();self.handler.switch('personal')
        write_json(a,{**read_json(a),'title':'Progress after switch'})
        self.handler.undo()
        self.assertEqual(read_json(self.env.config)['lastKnownAccountUuid'],B)
        self.assertEqual(read_json(b)['title'],'Progress after switch')

    def test_new_login_status_automatically_requests_one_time_history_seed(self):
        self.native_history()
        self.login(B)
        self.assertTrue(self.handler.status()['history_pending'])
        self.handler.sync_history()
        self.assertFalse(self.handler.status()['history_pending'])

    def test_status_does_not_auto_recover_a_concurrent_history_operation(self):
        from account_switcher.common import locked
        self.native_history();self.login(B)
        with locked(self.env.store):
            state=self.handler.status()
        self.assertFalse(state['history_pending'])
        self.assertFalse(state['ready'])


class CodexCompatibilityTests(unittest.TestCase):
    def test_proven_engine_is_byte_identical(self):
        expected = {'bin/codex-account-switch': '79d8a9f62c7ed5fab0c57a79016655b0fc363f00508a9459444cbeae845d50cd', 'bin/codex-project-state.py': '852d0aea258e51d05e21ab52cfe8a58cb21056314f50b4b61366d560a2921d7c'}
        for path, value in expected.items(): self.assertEqual(digest(ROOT / path), value)

    def test_openai_adapter_delegates_exact_switch_command(self):
        result = subprocess.CompletedProcess([], 0, 'done', '')
        with patch('subprocess.run', return_value=result) as call:
            OpenAI(ROOT / 'bin').action('switch', 'personal')
        self.assertEqual(call.call_args.args[0], ['/bin/zsh', str(ROOT / 'bin/codex-account-switch'), 'switch', 'personal', '--launch'])

    def test_entrypoint_version(self):
        result = subprocess.run(['/usr/bin/python3', str(ROOT / 'bin/account-switcher'), 'version'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0); self.assertEqual(json.loads(result.stdout)['version'], '2.1.0')


if __name__ == '__main__': unittest.main()
