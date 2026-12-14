import argparse
import base64
import copy
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("project_state", Path(__file__).resolve().parents[1] / "bin/codex-project-state.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def auth(user, account, token="fixture"):
    claims = {"https://api.openai.com/auth": {"chatgpt_user_id": user}}
    encoded = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return json.dumps({"tokens": {"id_token": "fixture." + encoded + ".fixture", "account_id": account, "access_token": token}}).encode()


class ProjectStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve() / "home"
        self.store = Path(self.tmp.name).resolve() / "profiles"
        self.home.mkdir()
        self.store.mkdir()
        self.old_auth, self.new_auth = auth("old", "a"), auth("new", "b")
        self.old, self.new = m.identity(self.old_auth), m.identity(self.new_auth)
        self.project = {"id": "local-one", "name": "Example", "rootPaths": ["/fixture"], "createdAt": 1, "updatedAt": 2}
        self.source = {"local-projects": {"local-one": self.project}, "project-order": ["local-one"],
                       m.KEYS[2]: {"local:" + str(self.home): {"local-one": "server-one"}},
                       m.KEYS[3]: {"chat-one": {"projectKind": "local", "projectId": "local-one"}},
                       m.KEYS[4]: {"chat-one": "local"}}
        self.state = {m.SCOPE: {"owner": self.new, "inactive": {self.old: {"atoms": {"private-old": 1}, "globals": copy.deepcopy(self.source)}}},
                      "electron-persisted-atom-state": {"private-new": 2}, "unrelated": {"keep": 1},
                      "projectless-thread-ids": ["new-chat"]}
        self.state_file = self.home / ".codex-global-state.json"
        self.state_file.write_text(json.dumps(self.state))
        (self.home / "auth.json").write_bytes(self.new_auth)
        for name, raw in [("old", self.old_auth), ("new", self.new_auth)]:
            (self.store / name).mkdir()
            (self.store / name / "auth.json").write_bytes(raw)
        (self.store / "active").write_text("new\n")
        self.database = self.home / "state_5.sqlite"
        with sqlite3.connect(self.database) as c:
            c.execute("create table projects(id text, name text)")
            c.execute("create table project_roots(project_id text, position integer, path text)")
            c.execute("insert into projects values ('server-one', 'Example')")
            c.execute("insert into project_roots values ('server-one', 0, '/fixture')")
        self.db_before = self.database.read_bytes()

    def args(self, command="repair", profile="old", apply=False):
        return argparse.Namespace(home=self.home, store=self.store, command=command, profile=profile, apply=apply)

    def test_repair_plan_never_writes(self):
        before = self.state_file.read_bytes()
        result = m.run(self.args())
        self.assertEqual(result["projects"], 1)
        self.assertEqual(result["chatLinks"], 1)
        self.assertFalse(result["applied"])
        self.assertEqual(self.state_file.read_bytes(), before)

    def test_repair_keeps_owner_atoms_inactive_and_unrelated_state(self):
        planned, _ = m.plan(self.state, self.home, self.new, self.new, self.old)
        for key in self.state:
            self.assertEqual(planned[key], self.state[key])
        self.assertEqual(planned[m.KEYS[3]], self.source[m.KEYS[3]])
        self.assertEqual(self.state_file.read_text(), json.dumps(self.state))

    def test_switch_seeds_inactive_target_and_preserves_current(self):
        current, _ = m.plan(self.state, self.home, self.new, self.new, self.old)
        current[m.SCOPE]["inactive"].pop(self.old)
        prepared, summary = m.plan(current, self.home, self.new, self.old)
        self.assertEqual(prepared[m.SCOPE]["owner"], self.new)
        self.assertEqual(prepared[m.SCOPE]["inactive"][self.old]["globals"][m.KEYS[0]], self.source[m.KEYS[0]])
        for key in current:
            if key != m.SCOPE:
                self.assertEqual(prepared[key], current[key])
        self.assertEqual(summary["projects"], 1)

    def test_conflicting_project_rejected_without_mutation(self):
        target = copy.deepcopy(self.state)
        target[m.KEYS[0]] = {"local-one": dict(self.project, name="Different")}
        before = copy.deepcopy(target)
        with self.assertRaisesRegex(ValueError, "conflicting"):
            m.plan(target, self.home, self.new, self.new, self.old)
        self.assertEqual(target, before)

    def test_merge_is_idempotent_and_keeps_target_only_entries(self):
        target = dict(self.state, **{m.KEYS[0]: {"target-only": {"id": "target-only"}}, m.KEYS[1]: ["target-only"]})
        merged = m.merge_local(target, self.source, self.home)
        self.assertIn("target-only", merged[m.KEYS[0]])
        self.assertEqual(merged, m.merge_local(merged, self.source, self.home))

    def test_cloud_backing_and_remote_membership_are_not_copied(self):
        source = copy.deepcopy(self.source)
        source[m.KEYS[0]]["local-one"]["chatGptBacking"] = {"accountId": "private-old"}
        source[m.KEYS[3]]["remote-chat"] = {"projectKind": "remote", "projectId": "remote-project"}
        source[m.KEYS[4]]["remote-chat"] = "remote-host"
        merged = m.merge_local({}, source, self.home)
        self.assertNotIn("chatGptBacking", merged[m.KEYS[0]]["local-one"])
        self.assertNotIn("remote-chat", merged[m.KEYS[3]])
        self.assertNotIn("remote-chat", merged[m.KEYS[4]])

    def test_existing_target_cloud_backing_is_preserved(self):
        target = {m.KEYS[0]: {"local-one": dict(self.project, chatGptBacking={"accountId": "target"})}}
        self.assertEqual(m.merge_local(target, self.source, self.home)[m.KEYS[0]], target[m.KEYS[0]])

    def test_unknown_schema_is_rejected(self):
        for mutation in [{"electron-account-renderer-state-v2": {}}, {m.SCOPE: {"owner": self.new, "inactive": {}, "newField": True}}]:
            with self.subTest(mutation=mutation):
                with self.assertRaises(ValueError):
                    m.plan(dict(self.state, **mutation), self.home, self.new, self.old)

    def test_wrong_owner_and_missing_source_are_rejected(self):
        with self.assertRaises(ValueError):
            m.plan(self.state, self.home, self.old, self.new)
        with self.assertRaises(ValueError):
            m.plan(self.state, self.home, self.new, self.new, "missing")

    def test_database_mismatch_prevents_repair(self):
        with sqlite3.connect(self.database) as c:
            c.execute("update projects set name='Different'")
        with self.assertRaisesRegex(ValueError, "differs from database"):
            m.run(self.args())

    def test_apply_refuses_running_app(self):
        before = self.state_file.read_bytes()
        table = ["10 1 /Applications/ChatGPT.app/Contents/MacOS/ChatGPT\n", ""]
        with patch.object(m.subprocess, "check_output", side_effect=table):
            with self.assertRaisesRegex(ValueError, "running"):
                m.run(self.args(apply=True))
        self.assertEqual(self.state_file.read_bytes(), before)

    def test_writers_ignore_second_copies_and_other_homes(self):
        home = Path("/u/.codex")
        app = "/Applications/ChatGPT.app/Contents/MacOS/ChatGPT"
        agent = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex app-server"
        rows = {
            10: (1, app, ""),                                            # main window
            11: (10, app + " --type=utility", ""),                       # its helper
            12: (11, agent, agent + " HOME=/u"),                         # its agent: a writer
            20: (1, app + " --user-data-dir=/u/Side/a/app", ""),         # second copy
            21: (20, app + " --type=utility --user-data-dir=/u/Side/a/app", ""),
            22: (21, agent, agent + " HOME=/u"),                         # second copy's agent, via a helper
            30: (1, agent, agent + " CODEX_HOME=/u/Side/b/codex HOME=/u"),   # orphaned side agent
            31: (1, agent, agent + " CODEX_HOME=/u/.codex HOME=/u"),          # agent on this home
            40: (1, "/bin/zsh /x/Resources/codex-account-switch switch a", ""),
        }
        self.assertEqual(sorted(m.writers(rows, home)), [10, 12, 31])
        self.assertEqual(m.writers({k: v for k, v in rows.items() if k >= 20}, home), [31])

    def test_apply_backup_and_metadata_only(self):
        before = self.state_file.read_bytes()
        with patch.object(m, "stopped"), patch.object(m.subprocess, "check_output", return_value=""):
            result = m.run(self.args(apply=True))
        self.assertTrue(result["applied"])
        folder = Path(result["backup"])
        self.assertEqual((folder / "0-.codex-global-state.json").read_bytes(), before)
        self.assertEqual((self.home / "auth.json").read_bytes(), self.new_auth)
        self.assertEqual(self.database.read_bytes(), self.db_before)
        self.assertEqual(os.stat(self.state_file).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(folder).st_mode & 0o777, 0o700)

    def test_failed_transaction_rolls_back_all_written_files(self):
        first, second = self.home / "one", self.home / "two"
        first.write_bytes(b"before-one")
        second.write_bytes(b"before-two")
        original = m.atomic_write
        failed = False
        def fail_once(path, raw):
            nonlocal failed
            if path == second and not failed:
                failed = True
                raise OSError("fixture write failure")
            return original(path, raw)
        with patch.object(m, "atomic_write", side_effect=fail_once):
            with self.assertRaises(OSError):
                m.transaction({first: b"after-one", second: b"after-two"}, self.store / "backups", guard=lambda: None)
        self.assertEqual(first.read_bytes(), b"before-one")
        self.assertEqual(second.read_bytes(), b"before-two")

    def test_failure_after_replace_also_rolls_back(self):
        p = self.home / "one"
        p.write_bytes(b"before")
        original = m.atomic_write
        def fail_after_replace(path, raw):
            original(path, raw)
            if path == p and raw == b"after":
                raise OSError("fixture fsync failure")
        with patch.object(m, "atomic_write", side_effect=fail_after_replace):
            with self.assertRaises(OSError):
                m.transaction({p: b"after"}, self.store / "backups", guard=lambda: None)
        self.assertEqual(p.read_bytes(), b"before")

    def test_switch_refreshes_outgoing_and_installs_target(self):
        fresh = auth("new", "b", "fresh-fixture")
        (self.home / "auth.json").write_bytes(fresh)
        with patch.object(m, "stopped"), patch.object(m.subprocess, "check_output", return_value=""):
            m.run(self.args(command="switch", apply=True))
        self.assertEqual((self.store / "new/auth.json").read_bytes(), fresh)
        self.assertEqual((self.home / "auth.json").read_bytes(), self.old_auth)
        self.assertEqual((self.store / "active").read_text(), "old\n")
        self.assertEqual(self.database.read_bytes(), self.db_before)

    def test_same_account_switch_keeps_fresh_live_auth(self):
        fresh = auth("new", "b", "fresh-fixture")
        (self.home / "auth.json").write_bytes(fresh)
        with patch.object(m, "stopped"), patch.object(m.subprocess, "check_output", return_value=""):
            m.run(self.args(command="switch", profile="new", apply=True))
        self.assertEqual((self.home / "auth.json").read_bytes(), fresh)

    def test_marker_mismatch_never_overwrites_a_profile(self):
        (self.store / "active").write_text("old\n")
        with patch.object(m, "stopped"):
            with self.assertRaisesRegex(ValueError, "active profile"):
                m.run(self.args(command="switch", apply=True))
        self.assertEqual((self.store / "old/auth.json").read_bytes(), self.old_auth)
        self.assertEqual((self.home / "auth.json").read_bytes(), self.new_auth)

    def test_profile_traversal_is_rejected(self):
        for name in ["..", ".", "../old", "/tmp", "-old"]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                m.run(self.args(profile=name))

    def test_whole_shell_switch_uses_checked_transaction(self):
        import subprocess
        folder = Path(self.tmp.name) / "shell"
        folder.mkdir()
        wrapper = folder / "codex-project-state.py"
        helper = str(Path(m.__file__))
        wrapper.write_text("import importlib.util\ns=importlib.util.spec_from_file_location('state', " + repr(helper) + ")\nm=importlib.util.module_from_spec(s)\ns.loader.exec_module(m)\nm.subprocess.check_output=lambda *a,**kw: ''\nraise SystemExit(m.main())\n")
        script = Path(m.__file__).with_name("codex-account-switch").read_text()
        prefix = script.split('\ncase "${1:-}" in')[0]
        events = folder / "events"
        harness = folder / "harness.zsh"
        harness.write_text(prefix + '\nSCRIPT_DIR=' + repr(str(folder)) +
                           '\nfind_app() { print /fixture.app; }\napp_is_running() { return 0; }\nstop_app() { print stop >> "$EVENTS"; }\nopen() { print launch >> "$EVENTS"; }\ncmd_switch old\n')
        env = dict(os.environ, CODEX_HOME=str(self.home), CODEX_ACCOUNTS_DIR=str(self.store), EVENTS=str(events))
        result = subprocess.run(["/bin/zsh", str(harness)], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(events.read_text(), "stop\nlaunch\n")
        self.assertEqual((self.home / "auth.json").read_bytes(), self.old_auth)
        self.assertEqual((self.store / "active").read_text(), "old\n")
        self.assertEqual(self.database.read_bytes(), self.db_before)

    def test_shell_repair_plan_has_no_process_control(self):
        import subprocess
        env = dict(os.environ, CODEX_HOME=str(self.home), CODEX_ACCOUNTS_DIR=str(self.store))
        command = Path(m.__file__).with_name("codex-account-switch")
        before = self.state_file.read_bytes()
        result = subprocess.run(["/bin/zsh", str(command), "repair-projects", "old", "--plan"],
                                env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(json.loads(result.stdout)["applied"])
        self.assertEqual(self.state_file.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
