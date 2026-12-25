import contextlib
import fcntl
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("agent_msg", str(REPO / "bin/agent-msg"))
spec = importlib.util.spec_from_loader("agent_msg", loader)
am = importlib.util.module_from_spec(spec)
loader.exec_module(am)

ALPHA, BETA = "aaaaaaaa-0000-4000-8000-000000000001", "bbbbbbbb-0000-4000-8000-000000000002"
CODEX = "01a00000-0000-7000-8000-00000000c0de"


class Case(unittest.TestCase):
    def setUp(self):
        # A short path: Unix socket paths are limited to about 104 bytes.
        self.home = Path(tempfile.mkdtemp(prefix="am", dir="/tmp"))
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        env = {"AGENT_MSG_HOME": str(self.home), "PATH": f"{self.home}/bin:{os.environ['PATH']}"}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "CODEX_THREAD_ID",
                     "AGENT_MSG_STATE", "AGENT_MSG_MAX_TURNS"):
            os.environ.pop(name, None)
        wait = mock.patch.object(am, "DELIVERY_WAIT", 0)
        wait.start()
        self.addCleanup(wait.stop)
        self.inbox = {}

    def claude(self, profile, sid, name, pid=1, listen=True):
        folder = self.home / f".{profile}"
        (folder / "sessions").mkdir(parents=True, exist_ok=True)
        path = str(self.home / f"{sid[:8]}.sock")
        received = self.inbox[sid] = []
        if listen:
            server = socket.socket(socket.AF_UNIX)
            server.bind(path)
            server.listen()
            self.addCleanup(server.close)

            def serve():
                while True:
                    try:
                        conn, _ = server.accept()
                    except OSError:
                        return
                    with conn:
                        data = b"".join(iter(lambda: conn.recv(65536), b""))
                    if data:
                        received.append(json.loads(data))
            threading.Thread(target=serve, daemon=True).start()
        (folder / "sessions" / f"{sid[:8]}.json").write_text(json.dumps({
            "pid": pid, "sessionId": sid, "messagingSocketPath": path, "name": name,
            "status": "idle", "cwd": str(self.home / "code")}))
        return folder

    def codex(self, live=True, source="cli"):
        folder = self.home / ".codex"
        (folder / "thread-writer-locks").mkdir(parents=True)
        rollout = folder / "rollout.jsonl"
        rollout.touch()
        with contextlib.closing(sqlite3.connect(folder / "state_5.sqlite")) as con:
            con.execute("CREATE TABLE threads (id, name, title, cwd, rollout_path, source)")
            con.execute("INSERT INTO threads VALUES (?,?,?,?,?,?)",
                        (CODEX, None, "Fix the build\nmore", "/x", str(rollout), source))
            con.commit()
        lock = open(folder / "thread-writer-locks" / f"{CODEX}.lock", "w")
        self.addCleanup(lock.close)
        if live:
            fcntl.flock(lock, fcntl.LOCK_EX)
        (self.home / "bin").mkdir()
        fake = self.home / "bin/codex"
        fake.write_text('#!/bin/sh\nprintf "%s\\n" "$CODEX_HOME" "$@" > "$CODEX_HOME/called"\n')
        fake.chmod(0o755)
        return folder

    def run_as(self, sid, *argv, stdin=None):
        """Run a command as the session SID, or as a plain shell when SID is None."""
        def me(sessions):
            return next((s for s in sessions if s["id"] == sid), None)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(am, "whoami", me), \
                mock.patch("sys.stdin", io.StringIO(stdin or "")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = am.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def last_id(self):
        return am.read_log()[-1]["id"]

    def received(self, sid, count=1):
        for _ in range(200):
            if len(self.inbox[sid]) >= count:
                break
            threading.Event().wait(0.01)
        return [m["message"]["content"] for m in self.inbox[sid]]


class Discovery(Case):
    def test_lists_every_profile_and_codex(self):
        self.claude("claude", ALPHA, "one")
        self.claude("claude-work", BETA, "two")
        self.codex()
        self.assertEqual({am.address(s) for s in am.all_sessions()},
                         {"claude:aaaaaaaa", "claude-work:bbbbbbbb", "codex:0000c0de"})

    def test_skips_dead_sessions_and_broken_files(self):
        folder = self.claude("claude", ALPHA, "gone", listen=False)
        (folder / "sessions/bad.json").write_text("{")
        self.codex(live=False)
        self.assertEqual(am.all_sessions(), [])

    def test_skips_codex_exec_runs(self):
        self.codex(source="exec")
        self.assertEqual(am.all_sessions(), [])

    def test_symlinked_profile_is_listed_once(self):
        self.claude("claude", ALPHA, "one")
        (self.home / ".claude-alias").symlink_to(self.home / ".claude")
        self.assertEqual(len(am.all_sessions()), 1)

    def test_resolve(self):
        self.claude("claude", ALPHA, "same")
        self.claude("claude-work", BETA, "Same")
        sessions = am.all_sessions()
        for target in ("claude-work:bbbbbbbb", "bbbbbbbb", BETA, "claude-work:same"):
            self.assertEqual(am.resolve(target, sessions)["id"], BETA)
        for target, text in (("same", "matches 2"), ("nobody", "no live session"),
                             ("claude:bbbbbbbb", "no live session"), ("claude:", "no session")):
            with self.assertRaisesRegex(am.Error, text):
                am.resolve(target, sessions)


class Identity(Case):
    def who(self, chain, thread=None):
        if thread:
            os.environ["CODEX_THREAD_ID"] = thread
        with mock.patch.object(am, "ancestors", lambda: iter(chain)):
            found = am.whoami(am.all_sessions())
        return found and found["id"]

    def test_nearest_agent_wins(self):
        self.claude("claude", ALPHA, "one", pid=500)
        self.codex()
        shell = [(900, "python3"), (899, "zsh")]
        self.assertEqual(self.who(shell + [(500, "claude")]), ALPHA)
        self.assertEqual(self.who(shell + [(600, "codex"), (500, "claude")], CODEX), CODEX)
        self.assertEqual(self.who(shell + [(500, "claude"), (600, "codex")], CODEX), ALPHA)
        self.assertIsNone(self.who(shell, CODEX))

    def test_unlisted_codex_run_is_not_taken_for_its_parent(self):
        self.claude("claude", ALPHA, "one", pid=500)
        self.assertIsNone(self.who([(600, "codex"), (500, "claude")], "other"))


class Messages(Case):
    def setUp(self):
        super().setUp()
        self.claude("claude", ALPHA, "one")
        self.work = self.claude("claude-work", BETA, "two")

    def test_round_trip(self):
        code, _, err = self.run_as(ALPHA, "send", "two", "-", stdin='Use "$HOME" and `x`?\n')
        self.assertEqual((code, err), (0, ""))
        mid = self.last_id()
        text = self.received(BETA)[0]
        self.assertTrue(text.startswith(f'[agent-msg {mid} | from claude:aaaaaaaa "one" | turn 1/6]'))
        self.assertIn('Use "$HOME" and `x`?', text)
        self.assertIn(f"agent-msg reply {mid}", text)
        self.assertEqual(self.run_as(BETA, "reply", mid, "yes")[0], 0)
        self.assertIn("turn 2/6]\nyes", self.received(ALPHA)[0])

    def test_reply_only_by_receiver_and_only_once(self):
        self.run_as(ALPHA, "send", "two", "hi")
        mid = self.last_id()
        self.assertIn("not sent to this session", self.run_as(ALPHA, "reply", mid, "x")[2])
        self.run_as(BETA, "reply", mid, "x")
        self.assertIn("already has a reply", self.run_as(BETA, "reply", mid, "x")[2])

    def test_turn_limit(self):
        os.environ["AGENT_MSG_MAX_TURNS"] = "2"
        self.run_as(ALPHA, "send", "two", "1")
        self.run_as(BETA, "reply", self.last_id(), "2")
        self.assertIn("last turn", self.received(ALPHA)[0])
        code, _, err = self.run_as(ALPHA, "reply", self.last_id(), "3")
        self.assertEqual(code, 1)
        self.assertIn("limit of 2 turns", err)

    def test_rate_limit_stops_new_conversations_too(self):
        with mock.patch.object(am, "RATE_LIMIT", 2):
            codes = [self.run_as(ALPHA, "send", "two", "x")[0] for _ in range(3)]
        self.assertEqual(codes, [0, 0, 1])
        self.assertEqual(len(am.read_log()), 2)

    def test_refuses_self_empty_and_huge(self):
        for argv, text in ((("one", "x"), "this session"), (("two", " "), "empty"),
                           (("two", "x" * 32_001), "limit is 32000")):
            self.assertIn(text, self.run_as(ALPHA, "send", *argv)[2])
        self.assertEqual(am.read_log(), [])

    def test_shell_message_cannot_be_replied_to(self):
        self.run_as(None, "send", "two", "hi")
        self.assertIn("no session to reply to", self.received(BETA)[0])
        self.assertIn("came from a shell", self.run_as(BETA, "reply", self.last_id(), "x")[2])

    def test_delivery_state_comes_from_the_transcript(self):
        self.run_as(ALPHA, "send", "two", "hi")
        entry = am.read_log()[-1]
        self.assertEqual(am.delivery_state(entry), "waiting")
        folder = self.work / "projects/x"
        folder.mkdir(parents=True)
        mark = f"agent-msg {entry['id']} | from claude:aaaaaaaa"
        rows = [({"type": "system", "content": f"Held peer message — preview: «{mark}»"}, "held"),
                ({"type": "queue-operation", "content": f"[{mark}"}, "waiting"),
                ({"type": "user", "message": {"content": f"[{mark}"}}, "delivered")]
        for row, state in rows:
            with open(folder / f"{BETA}.jsonl", "a") as handle:
                handle.write(json.dumps(row) + "\n")
            self.assertEqual(am.delivery_state(entry), state)

    def test_log_is_private_and_filters_by_conversation(self):
        self.run_as(ALPHA, "send", "two", "first")
        self.run_as(ALPHA, "send", "two", "second")
        self.assertEqual(am.log_path().stat().st_mode & 0o777, 0o600)
        out = self.run_as(None, "log", self.last_id())[1]
        self.assertIn("second", out)
        self.assertNotIn("first", out)

    def test_codex_gets_the_message_through_its_queue(self):
        folder = self.codex()
        self.assertEqual(self.run_as(ALPHA, "send", "Fix the build", "--", "--hi")[0], 0)
        called = (folder / "called").read_text()
        self.assertTrue(called.startswith(f"{folder}\nqueue\n--thread\n{CODEX}\n--message=[agent-msg "))
        self.assertIn("\n--hi\n", called)

    def test_doctor_explains_bypass(self):
        (self.work / "settings.json").write_text(
            '{"permissions": {"defaultMode": "bypassPermissions"}}')
        self.assertIn("claude-work: 1 live. starts in bypass mode", self.run_as(None, "doctor")[1])


class Install(Case):
    def test_install_twice_then_uninstall(self):
        (self.home / ".claude/skills").mkdir(parents=True)
        (self.home / ".claude-work").mkdir()
        (self.home / ".claude-work/skills").symlink_to(self.home / ".claude/skills")
        (self.home / ".codex").mkdir()
        env = dict(os.environ, HOME=str(self.home))
        links = [self.home / p for p in
                 (".local/bin/agent-msg", ".claude/skills/agent-msg", ".codex/skills/agent-msg")]
        for _ in range(2):
            subprocess.run([REPO / "install.sh"], env=env, check=True, capture_output=True)
            self.assertTrue(all(link.exists() for link in links))
        subprocess.run([REPO / "install.sh", "--uninstall"], env=env, check=True, capture_output=True)
        self.assertFalse(any(link.is_symlink() for link in links))

    def test_install_never_overwrites(self):
        (self.home / ".local/bin").mkdir(parents=True)
        (self.home / ".local/bin/agent-msg").write_text("mine")
        done = subprocess.run([REPO / "install.sh"], env=dict(os.environ, HOME=str(self.home)),
                              capture_output=True)
        self.assertEqual(done.returncode, 1)
        self.assertEqual((self.home / ".local/bin/agent-msg").read_text(), "mine")


if __name__ == "__main__":
    unittest.main()
