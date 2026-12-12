"""Synthetic fixtures only. No real profiles, accounts or running agents."""
from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import archive
from sources import inventory


def database(path, schema, values):
    db = sqlite3.connect(path)
    try:
        db.executescript(schema)
        for sql, entries in values:
            db.executemany(sql, entries)
        db.commit()
    finally:
        db.close()


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name).resolve()
        self.root = self.home / "app"
        self.root.mkdir()
        self.bundle = self.home / "export"
        self.base = self.home / "documents"
        self.workspace = self.base / "2025-01-01" / "example"
        self.workspace.mkdir(parents=True)
        self.current = "current"
        self.options = ["--root", self.root, "--current", self.current]

    def cli(self, *args, fail=False, env=None):
        result = subprocess.run([sys.executable, "-B", SCRIPTS / "archive.py", *args],
                                text=True, capture_output=True, env=env)
        if fail:
            self.assertNotEqual(result.returncode, 0)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def codex(self):
        database(self.root / "state_5.sqlite",
                 "CREATE TABLE threads(id,source,cwd,title,created_at,archived,project_id);",
                 [("INSERT INTO threads VALUES (?,?,?,?,?,?,?)", [
                     ("old", "vscode", str(self.workspace), "Old", 1, 0, None),
                     ("project", "vscode", str(self.home / "repo"), "Project", 1, 0, "p"),
                     ("unmarked", "vscode", "", "Legacy", 1, 0, None),
                     ("current", "vscode", "", "Active", 1, 0, None)])])
        database(self.root / ".codex-global-state.sqlite", "CREATE TABLE settings(scope,key,value);",
                 [("INSERT INTO settings VALUES (?,?,?)", [
                     ("global", "projectless-thread-ids", '["old","current"]')])])
        database(self.root / "thread_history_1.sqlite",
                 "CREATE TABLE thread_items(thread_id,item_type,item_json,rollout_ordinal);",
                 [("INSERT INTO thread_items VALUES (?,?,?,?)", [
                     ("old", "agentMessage", '{"type":"agentMessage","text":"answer"}', 2),
                     ("old", "userMessage", '{"type":"userMessage","content":[{"type":"text","text":"hello"}]}', 1),
                     ("old", "commandExecution", '{"text":"tool-private"}', 3)])])

    def export(self, app, sid, *extra, fail=False):
        self.cli("export", app, *self.options, "--id", sid, "--out", self.bundle,
                 "--summary", "Synthetic example", "--base", self.base, *extra, fail=fail)

    def test_codex_scope_and_restore(self):
        self.codex()
        for sid in ["project", "current", "unmarked"]:
            self.export("codex", sid, fail=True)
        raw = os.urandom(1100000)
        nested = self.workspace / "artifacts"
        nested.mkdir()
        source = nested / "样本.bin"
        source.write_bytes(raw)
        self.export("codex", "old", "--files", "--part-mib", "1")
        chat = (self.bundle / "chat.md").read_text(encoding="utf-8")
        self.assertLess(chat.index("hello"), chat.index("answer"))
        self.assertNotIn("tool-private", chat)
        check = ["check-workspace", self.bundle, *self.options, "--base", self.base]
        self.cli(*check, fail=True)
        with closing(sqlite3.connect(self.root / "state_5.sqlite")) as db:
            db.execute("UPDATE threads SET archived=1 WHERE id='old'")
            db.commit()
        self.cli(*check)
        source.write_bytes(b"changed")
        self.cli(*check, fail=True)
        out = self.home / "restore"
        self.cli("restore", self.bundle, "--to", out)
        self.assertEqual((out / "example" / "artifacts" / source.name).read_bytes(), raw)
        self.cli("restore", self.bundle, "--to", out, fail=True)
        (self.bundle / "workspace.zip.000002").write_bytes(b"broken")
        self.cli("verify", self.bundle, fail=True)

    def test_overlap(self):
        self.codex()
        with closing(sqlite3.connect(self.root / "state_5.sqlite")) as db:
            db.execute("UPDATE threads SET cwd=? WHERE id='project'", (str(self.workspace / "sub"),))
            db.commit()
        self.export("codex", "old", "--files", fail=True)
        self.assertFalse(self.bundle.exists())

    def test_changed_messages(self):
        self.codex()
        self.export("codex", "old", "--files")
        with closing(sqlite3.connect(self.root / "state_5.sqlite")) as db:
            db.execute("UPDATE threads SET archived=1 WHERE id='old'")
            db.commit()
        with closing(sqlite3.connect(self.root / "thread_history_1.sqlite")) as db:
            db.execute("INSERT INTO thread_items VALUES (?,?,?,?)",
                       ("old", "agentMessage", '{"type":"agentMessage","text":"new"}', 4))
            db.commit()
        self.cli("check-workspace", self.bundle, *self.options, "--base", self.base, fail=True)

    def test_antigravity(self):
        database(self.root / "conversation_summaries.db", """
            CREATE TABLE conversation_summaries(conversation_id,title,last_modified_time,
                workspace_uris,project_id,parent_conversation_id,status);
            CREATE TABLE conversations_fts(conversation_id,chunk_index,archived,user_body,
                agent_body,user_step_byte_offsets,agent_step_byte_offsets);
            """, [
            ("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?)", [
                ("test", "Example", "2025-01-01", "", "outside-of-project", "", "CASCADE_RUN_STATUS_IDLE"),
                ("child", "", "2025-01-01", "", "outside-of-project", "test", "CASCADE_RUN_STATUS_IDLE")]),
            ("INSERT INTO conversations_fts VALUES (?,?,?,?,?,?,?)", [
                ("test", -1, 0, "", "", "", ""),
                ("test", 0, 0, "一\n二", "答", b"[[0,0],[2,4]]", b"[[1,0]]")])])
        (self.root / "conversations").mkdir()
        database(self.root / "conversations" / "test.db", "CREATE TABLE steps(idx);", [])
        brain = self.root / "brain" / "test"
        brain.mkdir(parents=True)
        (brain / "sample").write_text("artifact")
        self.assertEqual(len(inventory("antigravity", self.root)), 1)
        self.export("antigravity", "test", "--native", "--files")
        self.cli("verify", self.bundle)
        chat = (self.bundle / "chat.md").read_text(encoding="utf-8")
        self.assertLess(chat.index("一"), chat.index("答"))
        self.assertLess(chat.index("答"), chat.index("二"))
        self.assertTrue((self.bundle / "conversation.db").exists())

    def test_archive_state(self):
        before = dict(id="old", metadata={"projectId": "outside-of-project"},
                      state={"runState": "RUN_STATE_IDLE"}, annotations={})
        after = dict(before, annotations={"archived": True})
        with patch.object(archive, "service", side_effect=[before, after, after]) as service:
            archive.agy_archive("old", "current")
            self.assertEqual(service.call_args_list[1].args,
                             ("UpdateConversation", {"conversationId":"old", "annotations":{"archived":True}}))
        with patch.object(archive, "service", return_value=before), self.assertRaises(RuntimeError):
            archive.agy_archive("old", "current")
        with patch.object(archive, "service", side_effect=[after, before, before]) as service:
            archive.agy_archive("old", "current", undo=True)
            self.assertEqual(service.call_args_list[1].args,
                             ("UpdateConversation", {"conversationId":"old", "annotations":{"archived":False}}))

    def test_antigravity_guards(self):
        with patch.object(archive, "service") as service:
            with self.assertRaises(ValueError):
                archive.agy_archive("current", "current")
            service.assert_not_called()
        for project, state in [("outside-of-project", "RUN_STATE_RUNNING"), ("project", "RUN_STATE_IDLE")]:
            record = dict(id="old", metadata={"projectId": project}, state={"runState": state})
            with patch.object(archive, "service", return_value=record) as service:
                with self.assertRaises(ValueError):
                    archive.agy_archive("old", "current")
                service.assert_called_once_with("GetConversation", {"conversationId": "old"})

    @unittest.skipUnless(shutil.which("rclone"), "rclone not available")
    def test_local_remote(self):
        self.codex()
        self.export("codex", "old")
        env = dict(os.environ, RCLONE_CONFIG_FIXTURE_TYPE="local", RCLONE_CONFIG=str(self.home / "rclone.conf"))
        remote = "fixture:" + (self.home / "private").as_posix()
        self.cli("upload", self.bundle, "--remote", remote, env=env)
        self.cli("upload", self.bundle, "--remote", remote, env=env)
        file = next((self.home / "private").rglob("chat.md"))
        file.write_bytes(b"tampered")
        self.cli("check-remote", self.bundle, "--remote", remote, fail=True)


if __name__ == "__main__":
    unittest.main()
