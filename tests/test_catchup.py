import contextlib
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import thread  # noqa: E402

spec = importlib.util.spec_from_file_location("catchup", ROOT / "skill" / "thread-catchup" / "catchup.py")
catchup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(catchup)


def msg(sid, role, content):
    return json.dumps({"type": role, "sessionId": sid, "timestamp": "2026-01-01T00:00:00.000Z",
                       "message": {"content": content}}) + "\n"


def bash(sid, cmd, desc=""):
    return msg(sid, "assistant", [{"type": "tool_use", "id": f"t{abs(hash(cmd))}", "name": "Bash",
                                   "input": {"command": cmd, **({"description": desc} if desc else {})}}])


class CatchupCase(unittest.TestCase):
    """Logs are written by the real thread.py from fake transcripts, so a change of the log format fails here."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = root = Path(self.tmp.name)
        (root / "claude" / "projects" / "p").mkdir(parents=True)
        self.env = {"THREADS_HOME": str(root / "threads"), "CLAUDE_CONFIG_DIR": str(root / "claude"),
                    "CLAUDE_CODE_SESSION_ID": "sess-1", "HOME": str(root / "home"), "USERPROFILE": str(root / "home")}
        self.old = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)

    def tearDown(self):
        for k, v in self.old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        self.tmp.cleanup()

    def session(self, sid):
        os.environ["CLAUDE_CODE_SESSION_ID"] = sid
        (self.root / "claude" / "projects" / "p" / f"{sid}.jsonl").touch()

    def say(self, *lines):
        with open(self.root / "claude" / "projects" / "p" / f"{os.environ['CLAUDE_CODE_SESSION_ID']}.jsonl", "a") as f:
            f.writelines(lines)

    def cli(self, *argv, stdin=""):
        old = sys.stdin
        sys.stdin = io.StringIO(stdin)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                thread.main(list(argv))
        finally:
            sys.stdin = old

    def build(self):
        self.session("sess-1")
        self.cli("new", "demo work")
        self.say(bash("sess-1", "echo early"))
        self.cli("checkpoint", stdin="## Next steps\n1. fix the bug\n")
        self.say(msg("sess-1", "user", "fix the bug\nsecond line"),
                 msg("sess-1", "assistant", [{"type": "tool_use", "id": "w1", "name": "Write",
                                              "input": {"file_path": "/r/a.py", "content": "x = 1\n"}}]),
                 bash("sess-1", "pytest -q", "Run the tests"),
                 bash("sess-1", "thread grep 'bug'"),
                 bash("sess-1", "git add -A && git commit -q -m \"fix: a\""),
                 msg("sess-1", "assistant", [{"type": "text", "text": "Fixed and committed."}]))
        self.cli("note", stdin="decided: keep a.py small")
        self.session("sess-2")
        self.cli("open", "demo")
        self.say(bash("sess-2", "ls -la", "List files"))
        self.cli("list")  # does not capture: the next command does
        self.cli("hook", stdin=json.dumps({"session_id": "sess-2", "hook_event_name": "Stop",
                                           "transcript_path": str(self.root / "claude/projects/p/sess-2.jsonl")}))
        return Path(self.env["THREADS_HOME"]) / "demo-work"

    def test_sessions_after_the_checkpoint(self):
        self.build()
        out = catchup.catchup("demo-work")
        one, two = out.split("## session sess-1")[1].split("## session sess-2")
        self.assertIn("after checkpoint", out.splitlines()[0])
        self.assertNotIn("echo early", out)
        self.assertIn("- fix the bug", one)
        self.assertNotIn("second line", one)
        self.assertIn("- /r/a.py", one)
        self.assertIn("commits:\n     - fix: a", one)
        self.assertIn("- pytest -q # Run the tests", one)
        self.assertNotIn("thread grep", one)
        self.assertIn("- decided: keep a.py small", one)
        self.assertIn("last said: Fixed and committed.", one)
        self.assertNotIn("left no note", one)
        self.assertIn("left no note and no checkpoint", two)
        self.assertIn("- ls -la # List files", two)

    def test_clip_hints_lead_to_the_whole_entry(self):
        self.build()
        self.session("sess-2")
        long_note = "why: " + "x" * 450 + " END-OF-NOTE"
        self.cli("note", stdin=long_note)
        self.say(bash("sess-2", "python3 - <<'PY'\nprint('second line of the script')\nPY", "Run a script"))
        self.cli("note", stdin="short note")
        out = catchup.catchup("demo-work")
        hints = re.findall(r"\[clipped; thread show -t demo-work (\d+)\]", out)
        # the user message (two lines), the long note, the heredoc command; not the short items
        self.assertEqual(len(hints), 3, out)
        self.assertNotIn("pytest -q # Run the tests [clipped", out)
        self.assertNotIn("short note [clipped", out)
        self.assertRegex(out.splitlines()[0], r"after checkpoint \S+ \(log line \d+\)")
        whole = []
        for n in hints:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                thread.main(["show", "-t", "demo-work", n])
            whole.append(buf.getvalue())
        self.assertIn("second line\n", whole[0])
        self.assertIn("END-OF-NOTE", whole[1])
        self.assertIn("second line of the script", whole[2])
        cp = re.search(r"\(log line (\d+)\)", out)[1]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            thread.main(["show", "-t", "demo-work", cp])
        self.assertIn("checkpoint ===\n  ## Next steps", buf.getvalue())

    def test_back_and_empty_and_read_only(self):
        d = self.build()
        before = {p: p.read_bytes() for p in Path(self.env["THREADS_HOME"]).rglob("*") if p.is_file()}
        self.assertIn("echo early", catchup.catchup("demo-work", back=0))
        self.assertIn("after the start of the log", catchup.catchup("demo-work", back=5))
        with open(d / "log.txt", "a") as f:
            f.write("=== 2026-01-02T00:00:00Z sess-3 note ===\n")
        self.assertIn("(EMPTY NOTE)", catchup.catchup("demo-work"))
        self.cli("checkpoint", "-t", "demo-work", "all done")
        self.assertIn("nothing after it", catchup.catchup("demo-work"))
        after = {p: p.read_bytes() for p in Path(self.env["THREADS_HOME"]).rglob("*") if p.is_file()}
        self.assertEqual(set(before), set(after))  # catchup made no file, also no session state

    def test_closed_empty_and_commit_words(self):
        self.session("sess-1")
        self.cli("new", "closed one")
        self.say(bash("sess-1", "git log --oneline | grep commit", "Look for commits"),
                 bash("sess-1", "git -C ../x commit -am 'area: done'"))
        self.cli("close", stdin="Outcome: done")
        # the `closed` event after the closing checkpoint is no session that left no note
        self.assertIn("nothing after it: the summary is current", catchup.catchup("closed-one"))
        out = catchup.catchup("closed-one", back=0)
        self.assertIn("commits:\n     - area: done", out)
        self.assertIn("- git log --oneline | grep commit # Look for commits", out)
        self.assertIn("(it has 1 checkpoints)", catchup.catchup("closed-one", back=3))

        self.cli("new", "fresh one")  # only the `created` event: no entries, no checkpoint
        out = catchup.catchup("fresh-one")
        self.assertIn("0 entries after the start of the log (no checkpoint yet)", out)
        self.assertIn("the log holds no entries", out)
        (Path(self.env["THREADS_HOME"]) / "fresh-one" / "log.txt").unlink()
        self.assertIn("the log holds no entries", catchup.catchup("fresh-one"))

    def test_heredoc_bodies_and_own_calls(self):
        # field test: a script that wrote a test containing `git commit -m "fix: a"` was listed as a commit
        self.session("sess-1")
        self.cli("new", "here doc")
        self.say(bash("sess-1", "python3 - <<'EOF'\nt = 'git add -A && git commit -q -m \"fix: a\"'\nEOF", "Write a test"),
                 bash("sess-1", "cat > x.sh <<-END\n\tgit commit -m 'not run'\n\tEND\ngit commit -m 'real one'"),
                 bash("sess-1", "git commit -F - <<'MSG'\narea: from a heredoc\nMSG"),
                 bash("sess-1", "thread note <<'EOF'\nkept\nEOF", "Note it"),
                 bash("sess-1", "thread show -t x 12"))
        self.cli("note", stdin="end")  # a thread command captures the transcript so far
        out = catchup.catchup("here-doc", back=0)
        commits = out.split("commits:")[1].split("commands:")[0]
        self.assertNotIn("fix: a", commits)
        self.assertNotIn("not run", commits)
        self.assertIn("- real one", commits)
        self.assertIn("- git commit -F - <<'MSG' [clipped; thread show -t here-doc", commits)
        self.assertIn("python3 - <<'EOF' # Write a test", out)
        self.assertNotIn("thread note", out)
        self.assertNotIn("thread show -t x", out)

    def test_resolve(self):
        self.session("sess-1")
        self.cli("new", "alpha one")
        self.cli("new", "alpha two")
        self.assertEqual(catchup.resolve("alpha-o"), "alpha-one")
        with self.assertRaises(SystemExit):
            catchup.resolve("alpha")
        with self.assertRaises(SystemExit):
            catchup.resolve("nope")


if __name__ == "__main__":
    unittest.main()
