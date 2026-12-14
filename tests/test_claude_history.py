"""Cold history publication and account round trips with native-shaped records."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from account_switcher.claude_history import CodeHistory
from account_switcher.common import SafetyError, digest, read_json, write_json

A = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
B = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
O = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc'
S = 'local_dddddddd-dddd-4ddd-8ddd-dddddddddddd'
C = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee'
T = 'local_ffffffff-ffff-4fff-8fff-ffffffffffff'

class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.home = Path(self.tmp.name).resolve()
        self.env = SimpleNamespace(home=self.home, data=self.home/'desktop', store=self.home/'store')
        self.env.store.mkdir(); self.h = CodeHistory(self.env, self.stopped, self.safe)
        self.a = self.h.root/A/O; self.b = self.h.root/B/O
        self.a.mkdir(parents=True); self.b.mkdir(parents=True)
        self.running = False
        self.transcript = self.home/'.claude/projects/project'/f'{C}.jsonl'
        self.transcript.parent.mkdir(parents=True); self.transcript.write_text('{"type":"user","message":"original"}\n')
        self.record(self.a, S, cliSessionId=C, title='Original', bridgeSessionIds=['ses_old'], lastActivityAt=10,
                    forkedFromSessionId=T, worktreePath='/unchanged/worktree', permissionMode='default')
        self.record(self.b, T, title='New account chat', lastActivityAt=20, isArchived=True)

    def tearDown(self): self.tmp.cleanup()
    def stopped(self):
        if self.running: raise SafetyError('still running')
    def safe(self, p):
        if any(x.is_symlink() for x in [Path(p), *Path(p).parents]): raise SafetyError('symbolic link')
    def record(self, directory, sid, **values):
        write_json(directory/(sid+'.json'), {'sessionId':sid, **values})
    def sync(self, account=B, outgoing=A):
        root=self.h.prepare(account,outgoing); self.h.apply(root); return root

    def test_union_retains_ids_archives_worktrees_and_original_transcript(self):
        original=(self.a/(S+'.json')).read_bytes(); transcript=digest(self.transcript)
        root=self.sync(); row=read_json(self.b/(S+'.json'))
        self.assertEqual(row['cliSessionId'], C); self.assertEqual(row['forkedFromSessionId'],T)
        self.assertEqual(row['worktreePath'],'/unchanged/worktree'); self.assertEqual(row['bridgeSessionIds'],[])
        self.assertEqual(read_json(self.b/'archived-sessions.idx')['archived'],[T])
        self.assertEqual((self.a/(S+'.json')).read_bytes(),original); self.assertEqual(digest(self.transcript),transcript)
        self.assertEqual(read_json(root/'journal.json')['phase'],'complete')

    def test_progress_title_archive_and_clear_follow_round_trip(self):
        self.sync(); row=read_json(self.b/(S+'.json')); row.update(title='Renamed',isArchived=True,cliSessionId=O)
        write_json(self.b/(S+'.json'),row); self.sync(A,B)
        self.assertEqual(read_json(self.a/(S+'.json'))['cliSessionId'],O)
        self.assertEqual(read_json(self.a/(S+'.json'))['title'],'Renamed')
        self.assertTrue(read_json(self.a/(S+'.json'))['isArchived'])
        self.assertTrue((self.a/(T+'.json')).exists())

    def test_same_activity_uses_active_edits_instead_of_inactive_mtime(self):
        self.sync(); row=read_json(self.b/(S+'.json'));row['title']='Active edit';write_json(self.b/(S+'.json'),row)
        os.utime(self.a/(S+'.json'),(9999999999,9999999999));self.sync(A,B)
        self.assertEqual(read_json(self.a/(S+'.json'))['title'],'Active edit')

    def test_remote_control_and_artifacts_stay_with_their_owning_account(self):
        row=read_json(self.a/(S+'.json'));row['publishedArtifacts']=[{'id':'old-account-artifact'}]
        row['remoteMcpServersConfig']=[{'uuid':'old-account-connector'}]
        write_json(self.a/(S+'.json'),row)
        self.sync()
        self.assertEqual(read_json(self.b/(S+'.json'))['bridgeSessionIds'],[])
        self.assertEqual(read_json(self.b/(S+'.json'))['publishedArtifacts'],[])
        self.assertNotIn('remoteMcpServersConfig',read_json(self.b/(S+'.json')))
        row=read_json(self.b/(S+'.json'));row.update(bridgeSessionIds=['ses_new'],publishedArtifacts=[{'id':'new-account-artifact'}],title='Latest progress')
        write_json(self.b/(S+'.json'),row);self.sync(A,B)
        self.assertEqual(read_json(self.a/(S+'.json'))['bridgeSessionIds'],['ses_old'])
        self.assertEqual(read_json(self.a/(S+'.json'))['publishedArtifacts'],[{'id':'old-account-artifact'}])
        self.assertEqual(read_json(self.a/(S+'.json'))['remoteMcpServersConfig'],[{'uuid':'old-account-connector'}])
        self.assertEqual(read_json(self.a/(S+'.json'))['title'],'Latest progress')
        self.sync(B,A)
        self.assertEqual(read_json(self.b/(S+'.json'))['bridgeSessionIds'],['ses_new'])
        self.assertEqual(read_json(self.b/(S+'.json'))['publishedArtifacts'],[{'id':'new-account-artifact'}])

    def test_cold_backup_is_verified_before_any_publication(self):
        self.record(self.b,S,title='Stale target',lastActivityAt=1)
        original=(self.b/(T+'.json')).read_bytes(); root=self.h.prepare(B,A)
        j=read_json(root/'journal.json'); saved=Path(j['backup']);next((saved/'data').iterdir()).write_text('corrupt')
        with self.assertRaisesRegex(SafetyError,'verification failed'): self.h.apply(root)
        self.assertEqual((self.b/(T+'.json')).read_bytes(),original)
        self.assertEqual(read_json(self.b/(S+'.json'))['title'],'Stale target')

    def test_running_app_blocks_before_writes(self):
        self.running=True
        with self.assertRaisesRegex(SafetyError,'still running'):self.h.prepare(B,A)
        self.assertFalse((self.b/(S+'.json')).exists())

    def test_changed_source_blocks_publication(self):
        root=self.h.prepare(B,A);self.record(self.a,S,title='New work')
        with self.assertRaisesRegex(SafetyError,'changed before'): self.h.apply(root)
        self.assertFalse((self.b/(S+'.json')).exists())

    def test_partial_failure_rolls_back_exact_metadata(self):
        before=self.h.files();root=self.h.prepare(B,A)
        from account_switcher import claude_history
        original=claude_history.atomic; failed=[]
        def fail(path,data):
            if Path(path).parent==self.b and Path(path).name=='archived-sessions.idx' and not failed:
                failed.append(1);raise OSError('disk full')
            original(path,data)
        with patch.object(claude_history,'atomic',fail):
            with self.assertRaises(OSError):self.h.apply(root)
        self.assertEqual(self.h.files(),before)

    def test_recovery_does_not_overwrite_post_switch_work(self):
        root=self.sync();self.record(self.b,S,title='User progress')
        with self.assertRaisesRegex(SafetyError,'New work is kept'):self.h.rollback(root)
        self.assertEqual(read_json(self.b/(S+'.json'))['title'],'User progress')

    def test_pending_cold_recovery_is_automatic(self):
        before=self.h.files();root=self.h.prepare(B,A);j=read_json(root/'journal.json');j['phase']='applying';write_json(root/'journal.json',j)
        action=j['actions'][0];p=self.h.root/action['path'];p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes((root/action['payload']).read_bytes())
        self.h.recover();self.assertEqual(self.h.files(),before);self.assertEqual(self.h.pending(),[])

    def test_invalid_record_and_symlinks_fail_closed(self):
        self.record(self.a,S,cliSessionId='../escape')
        with self.assertRaisesRegex(SafetyError,'identity'): self.h.prepare(B,A)
        (self.a/(S+'.json')).unlink();(self.a/(S+'.json')).symlink_to(self.transcript)
        with self.assertRaisesRegex(SafetyError,'symbolic link'):self.h.prepare(B,A)

    def test_deleted_record_is_not_resurrected(self):
        (self.a/('deleted_'+S.removeprefix('local_'))).write_text('')
        self.sync();self.assertFalse((self.b/(S+'.json')).exists())

    def test_queue_and_attachment_follow_session_and_do_not_replay(self):
        q=self.a/'waiting-input'/(S+'.json');q.parent.mkdir();q.write_text('queued native input')
        blob=self.a/'waiting-input'/S/'blob';blob.parent.mkdir();blob.write_bytes(b'attachment')
        self.sync();self.assertEqual((self.b/'waiting-input'/S/'blob').read_bytes(),b'attachment')
        (self.b/'waiting-input'/(S+'.json')).unlink();(self.b/'waiting-input'/S/'blob').unlink()
        self.sync(A,B);self.assertFalse(q.exists());self.assertFalse(blob.exists())

    def test_scheduler_receipts_and_backlog_follow_once(self):
        write_json(self.a/'scheduled-tasks.json',{'scheduledTasks':[{'id':'task','notifySessionId':S,'enabled':True}], 'recordedSkips':{'task':'ran'}})
        (self.a/'backlog').mkdir();write_json(self.a/'backlog/tasks.json',{'version':1,'items':[{'id':'todo','originSessionId':S}]})
        self.sync();self.assertEqual(len(read_json(self.b/'scheduled-tasks.json')['scheduledTasks']),1)
        self.assertEqual(read_json(self.b/'scheduled-tasks.json')['recordedSkips'],{'task':'ran'})
        self.assertEqual(len(read_json(self.b/'backlog/tasks.json')['items']),1)
        write_json(self.b/'scheduled-tasks.json',{'scheduledTasks':[]});write_json(self.b/'backlog/tasks.json',{'version':1,'items':[]})
        self.sync(A,B);self.assertEqual(read_json(self.a/'scheduled-tasks.json')['scheduledTasks'],[])
        self.assertEqual(read_json(self.a/'backlog/tasks.json')['items'],[])

    def test_only_outgoing_quit_marks_can_resume(self):
        row=read_json(self.a/(S+'.json'));row['interruptedByQuitAt']=123;write_json(self.a/(S+'.json'),row)
        self.sync();self.assertEqual(read_json(self.b/(S+'.json'))['interruptedByQuitAt'],123)
        row=read_json(self.b/(S+'.json'));row.pop('interruptedByQuitAt');write_json(self.b/(S+'.json'),row)
        self.sync(A,B);self.assertNotIn('interruptedByQuitAt',read_json(self.a/(S+'.json')))

    def test_first_native_login_is_seeded_without_user_setup(self):
        self.assertTrue(self.h.initial_sync_needed(B));self.sync();self.assertFalse(self.h.initial_sync_needed(B))
        self.assertIsNone(self.h.prepare(O,A))

    def test_multiple_orgs_are_not_guessed(self):
        (self.h.root/B/A).mkdir()
        with self.assertRaisesRegex(SafetyError,'several organizations'):self.h.prepare(B,A)
        write_json(self.home/'.claude.json',{'oauthAccount':{'accountUuid':B,'organizationUuid':O}})
        self.assertEqual(self.h.namespace(B),self.b)
