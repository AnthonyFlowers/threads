import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import thread  # noqa: E402

SID = "sess-1"


def msg(role, content, **kw):
    return json.dumps({"type": role, "sessionId": SID, "timestamp": "2026-01-01T00:00:00.000Z",
                       "message": {"content": content}, **kw}) + "\n"


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.transcript = root / "claude" / "projects" / "p" / f"{SID}.jsonl"
        self.transcript.parent.mkdir(parents=True)
        self.transcript.write_text("")
        # HOME too: if the code under test ever ignored THREADS_HOME, it must still not reach the real home
        self.env = {"THREADS_HOME": str(root / "threads"), "CLAUDE_CONFIG_DIR": str(root / "claude"),
                    "CLAUDE_CODE_SESSION_ID": SID, "HOME": str(root / "home"), "USERPROFILE": str(root / "home")}
        self.old = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)
        # a test's transcripts are seconds old: taken as live, nothing would read as recovered
        self.live, thread.LIVE = thread.LIVE, 0

    def tearDown(self):
        thread.LIVE = self.live
        for k, v in self.old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        self.tmp.cleanup()

    def say(self, *lines):
        with open(self.transcript, "a") as f:
            f.writelines(lines)

    def run_cli(self, *argv, stdin=""):
        out, old = io.StringIO(), sys.stdin
        sys.stdin = io.StringIO(stdin)
        try:
            with contextlib.redirect_stdout(out):
                thread.main(list(argv))
        finally:
            sys.stdin = old
        return out.getvalue()

    def hook(self, event="Stop", source="compact", **more):
        sid = os.environ.get("CLAUDE_CODE_SESSION_ID", SID)
        return self.run_cli("hook", stdin=json.dumps(
            {"session_id": sid, "transcript_path": str(self.transcript.with_name(f"{sid}.jsonl")),
             "hook_event_name": event, **({"source": source} if event == "SessionStart" else {}), **more}))

    def log(self, tid):
        return (thread.home() / tid / "log.txt").read_text(encoding="utf-8")

    def test_backfill_capture_and_switch(self):
        self.say(msg("user", "before any thread"))
        self.run_cli("new", "Fix", "Login!", "--kind", "bug")
        self.assertIn("before any thread", self.log("fix-login"))  # backfilled from session start
        self.say(msg("assistant", [
            {"type": "text", "text": "looking"},
            {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}},
            {"type": "image"}]),
            msg("user", [{"type": "tool_result", "content": [{"type": "text", "text": "x" * 9000}]}]),
            msg("assistant", "sidechain", isSidechain=True))
        self.hook()
        self.hook()  # second run must not duplicate
        log = self.log("fix-login")
        self.assertEqual(log.count("looking"), 1)
        self.assertIn("tool_use Bash - ===\ncommand: ls\n", log)
        self.assertIn("x" * 9000, log)  # lossless: nothing truncated
        self.assertIn("[image]", log)
        self.assertNotIn("sidechain", log)

        self.say(msg("user", "still about login"))
        self.run_cli("new", "Other")
        self.say(msg("user", "about other"))
        self.hook()
        self.assertIn("still about login", self.log("fix-login"))
        self.assertNotIn("about other", self.log("fix-login"))
        self.assertIn("about other", self.log("other"))
        self.assertNotIn("still about login", self.log("other"))

    def test_detach_skips_then_rebinding_does_not_backfill(self):
        self.run_cli("new", "A")
        self.run_cli("detach")
        self.say(msg("user", "secret stuff"))
        self.hook()
        self.run_cli("open", "a")
        self.say(msg("user", "back on a"))
        self.hook()
        self.assertNotIn("secret stuff", self.log("a"))
        self.assertIn("back on a", self.log("a"))

    def test_checkpoint_stale_tail_close_reopen(self):
        self.run_cli("new", "A")
        with self.assertRaises(SystemExit):
            self.run_cli("close", stdin="  ")  # close needs a final summary
        self.run_cli("checkpoint", stdin="State: halfway\n")
        self.run_cli("note", "found", "the", "cause")
        self.say(msg("user", "later message"))
        self.hook()
        out = self.run_cli("open", "a")
        self.assertIn("State: halfway", out)
        self.assertIn("-- 2 entries since the last checkpoint (1 note, 1 user); notes and latest messages: --", out)
        self.assertIn("found the cause", out)
        self.assertIn("later message", out)

        self.run_cli("close", "done: fixed")
        self.assertEqual(thread.meta("a")["status"], "closed")
        self.assertIsNone(thread.active(SID))
        self.assertIn("(no threads)", self.run_cli("list"))
        self.assertIn("read-only", self.run_cli("open", "a"))
        self.assertIsNone(thread.active(SID))  # opening a closed thread does not bind
        self.run_cli("reopen", "a")
        self.assertEqual(thread.active(SID), "a")
        self.assertIn("found the cause", self.run_cli("export", "a"))

    def test_grep_paging_count_all(self):
        self.run_cli("new", "A")
        for i in range(12):
            self.run_cli("note", f"Needle {i}")
        self.run_cli("note", "=== looks like a header ===")
        self.assertEqual(self.run_cli("grep", "needle", "--count").strip(), "12")
        page = self.run_cli("grep", "needle")
        self.assertIn("[matches 1-10 of 12; next page: --offset 10]", page)
        self.assertIn("[matches 11-12 of 12]", self.run_cli("grep", "needle", "--offset", "10"))
        self.assertEqual(sum(1 for e in thread.entries("a") if e[3] == "note"), 13)  # fake header escaped
        self.run_cli("new", "B")
        self.assertEqual(self.run_cli("grep", "needle", "--count").strip(), "0")
        self.assertEqual(self.run_cli("grep", "needle", "--count", "--all"), "12\n[by thread: a 12]\n")
        self.assertLessEqual(len(self.run_cli("grep", ".", "--all", "--max", "30")), thread.CAP + 200)

    def test_hook_reinjects_after_compaction_and_never_raises(self):
        self.assertEqual(self.hook("SessionStart"), "")  # unbound session: silent
        self.run_cli("new", "A")
        self.run_cli("checkpoint", "Goal: x")
        out = self.hook("SessionStart")
        self.assertIn("Goal: x", out)
        self.assertIn("thread grep", out)
        self.run_cli("hook", stdin="not json")  # logged, not raised
        self.assertTrue((thread.home() / "errors.log").exists())
        old, real_home = thread.json.loads, os.environ["THREADS_HOME"]
        try:
            thread.json.loads = lambda *a, **k: (_ for _ in ()).throw(ValueError("bad \udcff"))
            self.run_cli("hook", stdin="{}")  # a surrogate in the traceback is written replaced
            self.assertIn("bad", (thread.home() / "errors.log").read_text())
            os.environ["THREADS_HOME"] = "relative"  # the handler's own home() dies: still nothing escapes
            self.run_cli("hook", stdin="{}")
        finally:
            thread.json.loads, os.environ["THREADS_HOME"] = old, real_home


    def test_bad_transcript_line_does_not_stop_capture(self):
        self.run_cli("new", "A")
        self.say(json.dumps({"type": "user", "sessionId": SID, "message": "plain string"}) + "\n",
                 msg("user", [{"type": "tool_result", "content": 7}]),
                 msg("user", "cut \ud83d here"),
                 msg("user", "after the bad lines"))
        self.hook()
        self.assertFalse((thread.home() / "errors.log").exists())
        log = self.log("a")
        self.assertIn("capture skipped transcript line", log)
        self.assertIn("after the bad lines", log)
        self.run_cli("note", "still works")

    def test_grep_cap_ends_page_early_and_footer_is_true(self):
        self.run_cli("new", "A")
        for i in range(12):
            self.run_cli("note", stdin=f"{'x' * 500}\nneedle {i}\n{'y' * 500}\n")
        seen, offset = [], 0
        while True:
            page = self.run_cli("grep", "needle", "--offset", str(offset))
            self.assertLessEqual(len(page), thread.CAP + 200)
            seen += [re.sub(r"^> \d+: ", "> ", l) for l in page.splitlines() if l.startswith("> ")]
            nxt = page.rsplit("--offset ", 1)
            if len(nxt) == 1:
                break
            offset = int(nxt[1].rstrip("]\n"))
        self.assertEqual(seen, [f"> needle {i}" for i in reversed(range(12))])  # every match, newest first
        self.assertIn("[matches 0-0 of 12]", self.run_cli("grep", "needle", "--offset", "99"))
        self.assertIn("[matches 1-", self.run_cli("grep", "needle", "--offset", "-5"))

    def test_close_from_another_session_stops_capture(self):
        self.run_cli("new", "A")
        os.environ["CLAUDE_CODE_SESSION_ID"] = "sess-2"
        self.run_cli("close", "-t", "a", "Outcome: done")
        os.environ["CLAUDE_CODE_SESSION_ID"] = SID
        self.assertIsNone(thread.active(SID))
        self.say(msg("user", "after close"))
        self.hook()
        self.assertNotIn("after close", self.log("a"))
        self.assertIn("-- 0 entries since", self.run_cli("open", "a"))  # events do not count

    def test_note_text_with_flags_modes_and_no_session(self):
        self.run_cli("new", "A")
        self.run_cli("note", "use", "--max", "30", "or", "-t", "x")
        self.assertIn("use --max 30 or -t x", self.log("a"))
        with self.assertRaises(SystemExit):
            self.run_cli("new", "  ")
        if os.name == "posix":
            mode = lambda p: p.stat().st_mode & 0o777
            self.assertEqual(mode(thread.home()), 0o700)
            self.assertEqual(mode(thread.home() / "a" / "log.txt"), 0o600)
            self.run_cli("hook", stdin="not json")
            self.assertEqual(mode(thread.home() / "errors.log"), 0o600)
        del os.environ["CLAUDE_CODE_SESSION_ID"]
        self.assertIn("nothing bound", self.run_cli("new", "B"))
        self.run_cli("note", "-t", "b", "by hand")
        self.assertIn("by hand", self.log("b"))
        with self.assertRaises(SystemExit):
            self.run_cli("note", "no thread")


    def as_session(self, sid):
        os.environ["CLAUDE_CODE_SESSION_ID"] = sid

    def test_grep_paging_survives_capture_of_its_own_calls(self):
        self.run_cli("new", "zzz")
        for i in range(25):
            self.run_cli("note", f"needle item{i:03d}")
        self.run_cli("new", "aaa")  # the active thread sorts before the one holding the matches
        seen, offset, pages = [], 0, 0
        while pages < 10:
            pages += 1
            page = self.run_cli("grep", "needle item", "--all", "--offset", str(offset))
            seen += re.findall(r"^> \d+: (needle item\d+)$", page, re.M)
            # the call and its output land in the transcript, and a hook captures them
            self.say(msg("assistant", [{"type": "tool_use", "id": f"t{pages}", "name": "Bash", "input":
                         {"command": f'thread grep "needle item" --all --offset {offset}'}}]),
                     msg("user", [{"type": "tool_result", "tool_use_id": f"t{pages}", "content": page}]))
            self.hook()
            nxt = re.search(r"--offset (\d+)\]", page)
            if not nxt:
                break
            offset = int(nxt[1])
        self.assertEqual(seen, [f"needle item{i:03d}" for i in reversed(range(25))])
        self.assertLess(pages, 10)  # the footer stops offering pages
        self.assertRegex(self.log("aaa"), r"> \d+: needle item000")  # calls and output are logged, not searched

    def test_open_backfills_a_never_bound_session_and_a_fork_starts_at_the_fork(self):
        self.say(msg("user", "parent line"))
        self.run_cli("new", "A")
        # a second session, never bound: lines of another session's id, then its own; `open`
        # captures its own from its start, after the view, which they do not fill
        other = self.transcript.with_name("sess-2.jsonl")
        other.write_text(self.transcript.read_text() + msg("user", "before open").replace(SID, "sess-2"))
        self.as_session("sess-2")
        out = self.run_cli("open", "a")
        self.assertTrue(out.endswith("\n(1 earlier transcript lines of this session were captured into a)\n"), out)
        self.assertEqual(out.count("before open"), 0)
        with open(other, "a") as f:
            f.write(msg("user", "after open").replace(SID, "sess-2"))
        self.hook()
        log = self.log("a")
        self.assertEqual(log.count("parent line"), 1)
        self.assertEqual(log.count("before open"), 1)
        self.assertIn("after open", log)
        # bound before (detached since): `open` captures from this point on, and says nothing of it
        self.run_cli("detach")
        with open(other, "a") as f:
            f.write(msg("user", "while detached").replace(SID, "sess-2"))
        self.assertNotIn("earlier transcript lines", self.run_cli("open", "a"))
        self.assertNotIn("while detached", self.log("a"))
        # a fork: its file starts with the parent's lines under the fork's own id and old timestamps
        fork = self.transcript.with_name("sess-3.jsonl")
        fork.write_text(msg("user", "copied from the parent").replace(SID, "sess-3"))
        self.as_session("sess-3")
        self.assertIn("None is active", self.hook("SessionStart", source="fork"))
        with open(fork, "a") as f:
            f.write(msg("user", "said in the fork").replace(SID, "sess-3").replace("2026-01-01", "2099-01-01"))
        self.assertIn("1 earlier transcript lines", self.run_cli("new", "Forked work"))
        self.assertNotIn("copied from the parent", self.log("forked-work"))
        self.assertIn("said in the fork", self.log("forked-work"))

    def test_session_start_reminder_type_filter_and_readable_tool_calls(self):
        self.run_cli("new", "A")
        here = os.getcwd()
        self.as_session("sess-2")
        start = lambda **kw: self.hook("SessionStart", **kw)
        self.assertEqual(start(source="startup", cwd=here),
                         "Open threads for this folder: a. None is active, so this session is not captured. "
                         "Open one only if you are asked to continue that work (`thread open <id>`). "
                         "Load the `thread` skill before you run a `thread` command.\n")
        self.assertIn("a. None is active", start(source="clear", cwd=os.path.join(here, "sub")))
        self.assertEqual(start(source="startup", cwd=os.path.join(os.path.dirname(here), "no-such-sibling")), "")
        self.assertEqual(start(source="startup", cwd=here, agent_id="x"), "")  # a subagent's start
        self.as_session(SID)
        self.assertEqual(start(source="resume", cwd=here), "Active thread: a (A). This session is captured into it.\n")
        self.assertEqual(self.hook("Stop", cwd=here), "")
        cmd = 'pytest -k "batch and not slow" C:\\work\\app\\batch.py\necho done'
        self.say(msg("user", "we decided to keep batch size 50"),
                 msg("assistant", [{"type": "tool_use", "id": "t1", "name": "Bash",
                                    "input": {"command": cmd, "timeout": 5}}]),
                 msg("user", [{"type": "tool_result", "tool_use_id": "t1", "content": "def batch_50(): pass"}]))
        self.hook()
        self.assertIn(" tool_use Bash t1 ===\ncommand: " + cmd + "\ntimeout: 5\n", self.log("a"))
        hit = self.run_cli("grep", 'pytest -k "batch', "--context", "0")
        self.assertIn(" tool_use Bash t1 ===", hit)  # the command is found as typed
        self.assertIn("[matches 1-1 of 1]", self.run_cli("grep", r"C:\\work\\app\\batch\.py"))
        self.assertEqual(self.run_cli("grep", "batch", "--count"),
                         "3\n[by type: user 1, tool_use 1, tool_result 1]\n")
        self.assertIn(" tool_result t1 ===  <- Bash: command: pytest -k", self.run_cli("grep", "def batch_50"))
        self.assertEqual(self.run_cli("grep", "batch", "--count", "--type", "user,note").strip(), "1")
        self.assertRegex(self.run_cli("grep", "batch", "--type", "user"), r"\n> \d+: we decided")
        older = self.run_cli("grep", "batch", "--oldest", "--context", "0")
        self.assertLess(older.index("we decided"), older.index("def batch_50"))
        self.assertIn("[by type: ", older)
        # newest first, across threads
        self.run_cli("new", "B")
        self.run_cli("note", "batch again, later, in another thread")
        page = self.run_cli("grep", "batch", "--all", "--context", "0")
        # what was said or noted comes first, newest first; tool output after it
        self.assertLess(page.index("batch again"), page.index("we decided"))
        self.assertLess(page.index("we decided"), page.index("def batch_50"))
        self.assertIn("[matches 1-4 of 4; notes and messages first]", page)
        second = self.run_cli("grep", "batch", "--all", "--context", "0", "--max", "2", "--offset", "2")
        self.assertIn("[matches 3-4 of 4; notes and messages first]", second)  # paging follows the same order
        self.assertNotIn("we decided", second)
        self.assertIn("def batch_50", second)
        self.assertNotIn("first]", self.run_cli("grep", "batch", "--all", "--type", "user,tool_result"))

    def test_closed_thread_accepts_notes_only_and_stale_binding_clears(self):
        self.run_cli("new", "A")
        self.as_session("sess-2")
        self.run_cli("close", "-t", "a", "Outcome: done")
        for cmd in ("checkpoint", "close"):
            with self.assertRaises(SystemExit):
                self.run_cli(cmd, "-t", "a", "overwrite")
        self.assertIn("Outcome: done", thread.summary("a"))
        self.run_cli("note", "-t", "a", "late remark")
        self.assertIn("late remark", self.log("a"))
        self.as_session(SID)
        self.run_cli("detach")  # bound to a thread closed elsewhere: detach still clears it
        self.assertIsNone(thread.state(SID)["thread"])
        # lines written while closed stay out, even when the same session reopens it
        self.as_session("sess-2")
        self.run_cli("open", "a")
        self.as_session(SID)
        self.run_cli("new", "B")
        self.as_session("sess-2")
        self.run_cli("close", "-t", "b", "Outcome: done")
        self.as_session(SID)
        self.say(msg("user", "while b was closed"))
        self.run_cli("reopen", "b")
        self.assertNotIn("while b was closed", self.log("b"))

    def test_close_of_another_thread_keeps_binding_and_ids_resolve(self):
        self.run_cli("new", "Alpha one")
        self.run_cli("new", "Alpha one")  # same title: suffixed id
        self.assertTrue((thread.home() / "alpha-one-2").is_dir())
        self.run_cli("new", "Beta", "--kind", "bug")
        self.run_cli("close", "-t", "alpha-one-2", "Outcome: done")
        self.assertEqual(thread.active(SID), "beta")
        self.run_cli("note", "--", "--starts with a dash")
        self.assertIn("\n--starts with a dash\n", self.log("beta"))
        self.assertIn("Beta", self.run_cli("open", "be"))  # unique prefix
        def fails(*argv):
            err = io.StringIO()
            with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
                self.run_cli(*argv)
            return err.getvalue().strip()
        self.assertEqual(fails("open", "al"), "thread: 'al' is ambiguous: alpha-one, alpha-one-2; "
                         "give the full id, e.g. `thread open alpha-one`")
        self.assertEqual(fails("open", "nosuch"), "thread: no thread 'nosuch': `thread list --all` shows the ids")
        self.assertEqual(fails("open", "12"), "thread: no thread '12': `thread list --all` shows the ids; "
                         "a log line is read with `thread show 12`")
        for cmd in (("open", ""), ("reopen", " "), ("export", ""), ("note", "-t", "", "x")):
            self.assertEqual(fails(*cmd), "thread: give a thread id; `thread list` shows them", cmd)
        self.run_cli("new", "2024 plan")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertIn("2024 plan", self.run_cli("open", "20"))  # digits that only start an id
            self.assertEqual(err.getvalue(), "thread: '20' taken as a prefix of thread 2024-plan; "
                             "a log line is read with `thread show 20`\n")
            self.run_cli("open", "2024-plan")  # an exact id says nothing
            self.assertEqual(err.getvalue().count("\n"), 1)
        self.run_cli("open", "beta")
        listed = self.run_cli("list", "--kind", "bug")
        self.assertIn("beta", listed)
        self.assertNotIn("alpha", listed)
        self.run_cli("checkpoint", "Goal: beta")
        out = self.run_cli("export", "beta")
        self.assertIn("--starts with a dash", out)
        self.assertNotIn("created: Beta", out)  # notes only, no other entries
        self.assertIsNone(thread.state_path("../evil"))

    def test_half_written_line_blank_line_and_invalid_json(self):
        self.run_cli("new", "A")
        whole = msg("user", "complete at last")
        self.say("\n", "{not json\n", whole[:-20])
        self.hook()
        self.assertNotIn("complete at last", self.log("a"))
        self.assertEqual(self.log("a").count("capture skipped transcript line"), 1)
        self.say(whole[-20:])
        self.hook()
        self.assertEqual(self.log("a").count("complete at last"), 1)

    def test_grep_flags_are_clamped_and_long_lines_clipped(self):
        self.run_cli("new", "A")
        for i in range(40):
            body = "".join(f"b{n} {i}\n" for n in range(5))
            self.run_cli("note", stdin=f"{body}{'z' * 2000} needle {i} {'z' * 2000}\n{body}")
        page = self.run_cli("grep", "needle", "--max", "99", "--context", "9")
        first = page.split("\n--\n")[0].splitlines()
        self.assertEqual(len(first), 1 + 7)  # location line + match with 3 lines either side
        self.assertEqual([re.sub(r"^  \d+: ", "", l) for l in first[1:4] + first[5:]],
                         [f"b{n} 39" for n in (2, 3, 4, 0, 1, 2)])
        hit = next(l for l in first if l.startswith("> "))
        self.assertIn("needle 39", hit)
        self.assertLess(len(hit), 500)
        self.assertRegex(hit, r"^> (\d+): .*… \[clipped; thread show \1\]$")
        whole = self.run_cli("show", re.match(r"> (\d+)", hit)[1])
        self.assertIn(f"{'z' * 2000} needle 39 {'z' * 2000}", whole)  # the line uncut
        self.assertEqual(whole.count("\n"), 12)  # header, the 11 lines of the note, nothing else
        self.assertLessEqual(len(re.findall(r"^> ", page, re.M)), 30)
        self.assertEqual(len(re.findall(r"^> ", self.run_cli("grep", "needle", "--max", "0")[:9000], re.M)), 1)

    def test_show_prints_one_whole_entry(self):
        self.run_cli("new", "A")  # line 1-2: the `created` event
        self.run_cli("new", "B")
        self.run_cli("note", "-t", "a", stdin="first\nnote\n")  # lines 3-5
        self.run_cli("note", "-t", "a", "last one")  # lines 6-7
        self.assertRegex(self.run_cli("show", "1", "-t", "a"), r"^a:1  === \S+ sess-1 event ===\n  created: A\n$")
        for line in "345":  # the header, a middle line and the last line of the entry
            self.assertRegex(self.run_cli("show", line, "-t", "a"), r"^a:3  === \S+ sess-1 note ===\n  first\n  note\n$")
        self.assertRegex(self.run_cli("show", "-t", "a", "7"), r"^a:6  === \S+ sess-1 note ===\n  last one\n$")
        self.assertIn("created: B", self.run_cli("show", "2"))  # without -t: the active thread
        for bad in ("a", "1.5", "fix-login"):  # a thread id is not a line number: say what is
            err = io.StringIO()
            with self.assertRaises(SystemExit) as e, contextlib.redirect_stderr(err):
                self.run_cli("show", bad)
            self.assertEqual(e.exception.code, 1)
            self.assertEqual(err.getvalue().count("\n"), 1)
            for word in ("log line number", "thread grep", "thread open <id>", "thread export <id>"):
                self.assertIn(word, err.getvalue())
        for bad in ("0", "8", "-3"):
            err = io.StringIO()
            with self.assertRaises(SystemExit) as e, contextlib.redirect_stderr(err):
                self.run_cli("show", "-t", "a", "--", bad)
            self.assertNotEqual(e.exception.code, 0)
            self.assertTrue(err.getvalue().startswith(("thread: no line", "usage:")), err.getvalue())

    def test_hook_as_a_process_is_silent_exits_zero_and_caps_the_summary(self):
        self.run_cli("new", "A")
        self.run_cli("checkpoint", stdin="S" * 9000)
        self.say(msg("user", "ünïcödé ✓"))
        script = str(Path(thread.__file__).resolve())

        def hook(payload, **env):
            return subprocess.run([sys.executable, script, "hook"], input=payload.encode(),
                                  capture_output=True, env={**os.environ, **env})
        base = {"session_id": SID, "transcript_path": str(self.transcript)}
        for event in ("Stop", "PreCompact", "SessionEnd"):
            r = hook(json.dumps({**base, "hook_event_name": event}), PYTHONIOENCODING="cp1252")
            self.assertEqual((r.returncode, r.stdout), (0, b""), event)
        self.assertIn("ünïcödé ✓", self.log("a"))
        r = subprocess.run([sys.executable, script, "hook", "stray"], input=b"{}", capture_output=True, env=dict(os.environ))
        self.assertEqual((r.returncode, r.stdout), (0, b""))  # no argument parser to exit 2
        for bad in ("", "not json", "[1,2]", json.dumps({"session_id": "../x"})):
            r = hook(bad)
            self.assertEqual((r.returncode, r.stdout), (0, b""), bad)
        r = hook(json.dumps({**base, "hook_event_name": "SessionStart", "source": "compact"}))
        self.assertEqual(r.returncode, 0)
        self.assertIn(b"thread grep --all '<pattern>'", r.stdout)  # earlier threads of the same work
        self.assertLess(len(r.stdout), thread.CAP + 800)
        # exit codes and stdio of the CLI itself
        r = subprocess.run([sys.executable, script, "checkpoint"], input=b"  ", capture_output=True,
                           env=dict(os.environ))
        self.assertEqual(r.returncode, 1)
        self.assertIn(b"empty text", r.stderr)

    def test_corrupt_state_and_meta_do_not_crash(self):
        self.run_cli("new", "A")
        self.run_cli("new", "B")
        thread.state_path(SID).write_text("{")
        (thread.home() / "a" / "meta.json").write_text("")
        self.assertIn("b", self.run_cli("list"))
        self.assertEqual(self.hook(), "")
        self.assertFalse((thread.home() / "errors.log").exists())


    def kinds(self, tid):
        return [e[3] for e in thread.entries(tid)]

    def test_what_capture_keeps_and_drops(self):
        self.run_cli("new", "A")
        long_sid = "0123456789abcdef"
        self.say(msg("user", "=== 2026-01-01T00:00:00Z abcdefgh note ===\nbody after a fake header"),
                 msg("assistant", [{"type": "thinking", "thinking": ""},
                                   {"type": "thinking", "thinking": "real thought"},
                                   {"type": "tool_use", "id": "u1", "name": "Ba\nsh x", "input": {"a": 1}}]),
                 msg("user", [{"type": "tool_result", "tool_use_id": "u1",
                               "content": [{"type": "text", "text": "ok"}, {"type": "image"}]}]),
                 msg("user", "<task-notification>agent 7 <subagent_tokens>5</subagent_tokens></task-notification>"),
                 msg("user", "<task-notification>background shell exited</task-notification>"),
                 msg("user", "Another Claude session sent a message:\n<agent-message>report A</agent-message>",
                     isMeta=True, uuid="u-1"),
                 msg("user", "Another Claude session sent a message:\n<agent-message>report A</agent-message>",
                     isMeta=True, uuid="u-1"),  # written twice by Claude Code: one copy is kept
                 json.dumps({"type": "attachment", "sessionId": SID, "attachment":
                             {"type": "queued_command", "prompt": "<agent-message from=x>report B</agent-message>"}}) + "\n",
                 json.dumps({"type": "attachment", "sessionId": SID, "attachment":  # the same notice, queued
                             {"type": "queued_command", "prompt": "<task-notification>background  shell exited</task-notification>"}}) + "\n",
                 json.dumps({"type": "attachment", "sessionId": SID, "attachment": {"type": "queued_command",
                             "prompt": "typed while the turn ran", "origin": {"kind": "human"}}}) + "\n",
                 json.dumps({"type": "attachment", "sessionId": SID, "attachment": {"type": "edited_text_file",
                             "prompt": "not a queued message"}}) + "\n",
                 msg("user", "injected skill body", isMeta=True),
                 json.dumps({"type": "system", "content": "system line"}) + "\n",
                 json.dumps({"type": "attachment", "attachment": "attached"}) + "\n",
                 json.dumps({"type": "user", "message": {"content": "no session id"}}) + "\n",
                 msg("user", "other id").replace(SID, long_sid))
        self.hook()
        log = self.log("a")
        self.assertEqual(self.kinds("a"), ["event", "user", "thinking", "tool_use", "tool_result", "subagent", "notification", "subagent",
                          "subagent", "notification", "user", "user"])
        # nothing is de-duplicated by text: a notice that arrives queued and as a user line is kept twice
        self.assertEqual((log.count("report A"), log.count("report B"), log.count("shell exited")), (1, 1, 2))
        self.assertIn(" user ===\ntyped while the turn ran\n", log)  # the user's mid-turn message
        self.assertNotIn("not a queued message", log)
        # the same text again, queued or not, in this capture run or a later one, is never dropped
        self.say(json.dumps({"type": "attachment", "sessionId": SID, "attachment":
                             {"type": "queued_command", "prompt": "<agent-message>report C</agent-message>"}}) + "\n")
        self.hook()
        self.say(msg("user", "Another Claude session sent a message:\n<agent-message>report C</agent-message>",
                     isMeta=True),
                 msg("user", "<agent-message>report C</agent-message>"), msg("user", "go on"), msg("user", "go on"))
        self.hook()
        log = self.log("a")
        self.assertEqual(log.count("<agent-message>report C</agent-message>"), 3)
        self.assertEqual(log.count("\ngo on\n"), 2)
        queued = json.dumps({"type": "attachment", "sessionId": SID, "attachment":
                             {"type": "queued_command", "prompt": "yes", "origin": {"kind": "human"}}}) + "\n"
        self.say(queued, msg("user", "yes"))
        self.hook()
        self.say(msg("user", "yes"), msg("user", "yes"))
        self.hook()
        self.assertEqual(self.log("a").count(" user ===\nyes\n"), 4)
        self.assertIn("\n === 2026-01-01T00:00:00Z abcdefgh note ===\n", log)  # escaped, not an entry
        self.assertIn(" tool_use Ba_sh_x u1 ===\na: 1\n=== 2026-01-01T00:00:00.000Z sess-1 tool_result u1 ===", log)
        self.assertIn("ok\n[image]\n", log)
        self.assertIn("no session id", log)
        for dropped in ("injected skill body", "system line", "attached", "other id"):
            self.assertNotIn(dropped, log)
        self.as_session(long_sid)
        self.run_cli("note", "-t", "a", "x")
        self.assertIn(" 01234567 note ===", self.log("a"))
        self.assertNotIn("012345678", self.log("a"))

    def test_grep_call_detection(self):
        hit = ["thread grep x", "cd /r && thread grep x", "python3 thread.py grep x", "./thread.py grep x",
               "THREADS_HOME=/t thread grep x --all", 'py "C:/t/thread.py" grep x', "ls\nthread grep x"]
        miss = ['git commit -m "fix thread grep paging"', 'grep -rn "thread grep" README.md',
                "echo see the thread grep docs", 'thread note "use thread grep later"', "threads grep x"]
        hit += ["timeout 5 thread grep x", "{ thread grep x; }", "! thread grep x",
                "/usr/bin/env python3 ./thread.py grep x", "rtk thread grep foo", "env -u X THREADS_HOME=/tmp/t python3 thread.py grep foo",
                "for t in a b; do thread grep $t; done", "if true; then thread grep x; fi", "time thread grep x",
                "echo `thread grep x`", "ls | xargs thread grep", "uv run thread grep x", "thread grep 'a|b' --count"]
        miss += ["thread grep-like x", "git commit -m 'docs; thread grep is skipped'", "git commit -m 'one\nthread grep two'",
                 "echo 'see (thread grep x)'", "copy thread grep notes.txt", "cat <<'EOF'\nthread grep x\nEOF"]
        for c in hit:
            self.assertTrue("grep" in thread.thread_cmds(c), c)
        for c in miss:
            self.assertFalse("grep" in thread.thread_cmds(c), c)
        self.run_cli("new", "A")
        use = lambda i, c: msg("assistant", [{"type": "tool_use", "id": i, "name": "Bash", "input": {"command": c}}])
        res = lambda i, t: msg("user", [{"type": "tool_result", "tool_use_id": i, "content": t}])
        self.say(use("g1", "thread grep x"), use("c1", miss[0]))
        self.hook()  # the results arrive in a later capture than the calls
        self.say(res("c1", "commit output kept"), res("g1", "grep output dropped"),
                 res("g1", "same id again is kept"))
        self.hook()
        self.assertIn("grep output dropped", self.log("a"))  # stored: the log keeps everything
        count = lambda rx: self.run_cli("grep", rx, "--count").strip()
        self.assertEqual(count("commit output kept"), "1")
        self.assertEqual(count("grep output dropped|same id again"), "0")  # but not searched
        self.assertEqual(count("thread grep"), "1")  # the commit message; not the grep call itself

    def test_grep_output_shape_defaults_and_page_one_capture(self):
        self.run_cli("new", "A")
        for i in range(41):
            self.run_cli("note", f"line {i}")
        page = self.run_cli("grep", "line 7$").splitlines()
        self.assertRegex(page[0], r"^a:\d+  === \S+ sess-1 note ===$")
        self.assertEqual(page[1], f"> {self.log('a').splitlines().index('line 7') + 1}: line 7")
        self.assertEqual(len(page), 3)  # location, the match, footer: context stays inside the entry
        self.assertEqual(self.run_cli("grep", "^line", "--max", "99", "--context", "0").count("\n> "), 30)
        self.assertIn("[matches 1-30 of 41; next page: --offset 30]",
                      self.run_cli("grep", "^line", "--max", "99", "--context", "0"))
        self.assertIn("[matches 31-40 of 41; next page: --offset 40]",
                      self.run_cli("grep", "^line", "--offset", "30"))
        with self.assertRaises(SystemExit):
            self.run_cli("grep", "x", "--all", "-t", "a")
        self.say(msg("user", "fresh words"))
        self.assertIn("[matches 0-0 of 0]", self.run_cli("grep", "fresh words", "--offset", "1"))
        self.assertIn("[matches 1-1 of 1]", self.run_cli("grep", "fresh words"))  # page 1 captures
        # an earlier grep call holds its own pattern and is left out of later searches
        for n in range(3):
            self.say(msg("assistant", [{"type": "tool_use", "id": f"g{n}", "name": "Bash",
                                        "input": {"command": 'thread grep "fresh words" --max 1'}}]))
        self.assertIn("[matches 1-1 of 1]", self.run_cli("grep", "fresh words", "--max", "1"))

    def test_open_shows_only_what_follows_the_last_checkpoint(self):
        self.run_cli("new", "A")
        self.run_cli("note", "old note")
        self.run_cli("checkpoint", "  Goal: g  ")
        self.assertEqual(thread.summary("a"), "Goal: g\n")
        self.assertIn("checkpoint", self.kinds("a"))
        self.assertIn("\n-- 0 entries since the last checkpoint: the summary is current. --\n",
                      self.run_cli("open", "a"))
        self.say(*[msg("user", f"message {i} " + "w" * 700) for i in range(8)])
        self.run_cli("note", "new note")
        out = self.run_cli("open", "a")
        self.assertIn("9 entries since the last checkpoint (8 user, 1 note);", out)  # most frequent first
        self.assertNotIn("old note", out)
        self.assertIn("new note", out)
        self.assertNotIn("message 1 ", out)  # only the last 6 messages
        self.assertIn("message 2 ", out)
        self.assertNotIn("w" * 601, out)  # each clipped to 600 characters
        n = self.log("a").splitlines().index("message 7 " + "w" * 700) + 1
        self.assertIn(f"… [clipped; thread show {n - 1}]", out)  # the entry's header line
        self.assertNotIn("clipped", out.split("new note")[1])  # a short entry gets no hint
        self.assertLess(self.log("a").index("message 7"), self.log("a").index("new note"))  # captured first

    def test_binding_does_not_outlive_close_or_removal_by_another_session(self):
        self.run_cli("new", "A")
        self.as_session("sess-2")
        self.run_cli("close", "-t", "a", "Outcome: done")
        self.run_cli("reopen", "a")
        with self.assertRaises(SystemExit):
            self.run_cli("reopen", "a")  # already open
        self.assertEqual(self.kinds("a")[-2:], ["event", "event"])
        self.assertIn("closed\n", self.log("a"))
        self.assertIn("reopened\n", self.log("a"))
        self.as_session(SID)
        self.say(msg("user", "after close and reopen elsewhere"))
        self.assertNotIn("Active thread", self.hook("SessionStart"))  # no longer this session's thread
        self.assertNotIn("after close and reopen elsewhere", self.log("a"))
        self.run_cli("new", "B")
        import shutil
        shutil.rmtree(thread.home() / "b")
        self.as_session("sess-2")
        self.run_cli("new", "B")
        self.as_session(SID)
        self.say(msg("user", "meant for the removed thread"))
        self.hook()
        self.assertNotIn("meant for the removed thread", self.log("b"))

    def test_ids_list_order_and_file_modes(self):
        self.run_cli("new", "x" * 80)
        self.assertEqual(thread.active(SID), "x" * 50)
        self.run_cli("new", "First")
        self.run_cli("new", "Second one")
        with self.assertRaises(SystemExit):
            self.run_cli("open", "one")  # a prefix, not a substring
        import calendar
        # 00:30 and 23:30 UTC of one day: in any other time zone, one of them is another local day
        for tid, hour in (("second-one", 23), ("first", 0), ("x" * 50, -24)):
            t = calendar.timegm((2026, 1, 2, hour, 30, 0))
            os.utime(thread.home() / tid / "log.txt", (t, t))
        rows = self.run_cli("list").splitlines()
        self.assertEqual(rows[0], "* second-one  -  open  2026-01-02 23:30  Second one")
        self.assertEqual(rows[1], "  first  -  open  2026-01-02 00:30  First")
        self.assertEqual(rows[-1], "(dates: last log activity, UTC)")
        self.run_cli("checkpoint", "s")
        if os.name == "posix":
            for f in ("second-one/meta.json", "second-one/summary.md", f".sessions/{SID}.json"):
                self.assertEqual((thread.home() / f).stat().st_mode & 0o777, 0o600, f)
            os.chmod(thread.home(), 0o755)  # an existing folder keeps the mode its owner gave it
            self.run_cli("note", "x")
            self.assertEqual(thread.home().stat().st_mode & 0o777, 0o755)
            os.chmod(self.transcript, 0)  # capture fails; the note must still be written
            self.run_cli("note", "kept despite capture failure")
            os.chmod(self.transcript, 0o600)
            self.assertIn("kept despite capture failure", self.log("second-one"))

    def test_hook_reads_given_transcript_and_survives_damaged_state(self):
        self.run_cli("new", "A")
        elsewhere = Path(self.tmp.name) / "elsewhere.jsonl"
        elsewhere.write_text(msg("user", "from the given path"))
        self.run_cli("hook", stdin=json.dumps({"session_id": SID, "transcript_path": str(elsewhere)}))
        self.assertIn("from the given path", self.log("a"))
        st = thread.state(SID)
        st["offset"] = 99  # beyond the transcript: start again from the top
        thread.state_path(SID).write_text(json.dumps(st))
        self.say(msg("user", "after offset reset"))
        self.hook()
        self.assertIn("after offset reset", self.log("a"))
        for bad in ("[1]", '"x"', '{"thread": 5}'):
            thread.state_path(SID).write_text(bad)
            self.assertNotIn("Active thread", self.hook("SessionStart"))
            self.run_cli("list")
        (thread.home() / "a" / "meta.json").write_text("{}")
        self.run_cli("list", "--all")
        self.assertFalse((thread.home() / "errors.log").exists())
        self.run_cli("hook", stdin="x")
        self.run_cli("hook", stdin="y")
        self.assertEqual((thread.home() / "errors.log").read_text().count("Traceback"), 2)  # appended


    def test_feedback_and_what_is_printed_back(self):
        self.say(msg("user", "before the thread"))
        self.assertEqual(self.run_cli("new", "A"), "created thread a; 1 earlier transcript lines of this session "
                         "were captured into it\n")
        self.assertIn("now captured into it, no longer into a", self.run_cli("new", "B"))
        self.assertIn("write a fresh `thread checkpoint` now", self.hook("SessionStart"))  # none yet
        self.run_cli("checkpoint", "Goal: g")
        self.assertNotIn("out of date", self.hook("SessionStart"))
        self.assertEqual(self.run_cli("note", stdin="\ufeffwith a BOM \x1b]0;TITLE\x07 and escapes\n"),
                         "noted in b (1 since the last checkpoint)\n")
        self.assertIn("\nwith a BOM", self.log("b"))
        self.assertIn("1 entries (1 note) were logged after this summary", self.hook("SessionStart"))
        for out in (self.run_cli("grep", "BOM"), self.run_cli("open", "b")):
            self.assertIn("with a BOM ]0;TITLE and escapes", out)  # control characters removed
            self.assertNotIn("\x1b", out)
        self.say(msg("user", "Claude Code's own compaction summary", isCompactSummary=True))
        self.hook()
        self.assertIn(" compaction ===\nClaude Code's own compaction summary\n", self.log("b"))
        self.assertNotIn("errors.log", self.run_cli("list"))
        self.run_cli("hook", stdin="x")
        self.assertIn("hook errors are recorded in", self.run_cli("list"))
        old, sys.stdin = sys.stdin, None
        try:
            with self.assertRaises(SystemExit):
                thread.read_text([])
        finally:
            sys.stdin = old

    def test_grep_groups_an_entry_and_only_real_grep_calls_are_left_out(self):
        self.run_cli("new", "A")
        self.run_cli("note", stdin="alpha hit\nx1\nbeta hit\nx2\nx3\nx4\nx5\ngamma hit\n")
        page = self.run_cli("grep", "hit").splitlines()
        self.assertRegex(page[0], r"^a:3  === \S+ sess-1 note ===$")  # one header for the entry
        self.assertEqual([re.sub(r"\d+: ", "", l) for l in page[1:-1]],
                         ["> alpha hit", "  x1", "> beta hit", "  x2", "  --", "  x5", "> gamma hit"])
        self.assertEqual(page[-1], "[matches 1-3 of 3]")
        use = lambda i, tool, inp: msg("assistant", [{"type": "tool_use", "id": i, "name": tool, "input": inp}])
        res = lambda i, t: msg("user", [{"type": "tool_result", "tool_use_id": i, "content": t}])
        self.say(use("w1", "Write", {"file_path": "a.py", "content": 'run("thread grep foo")'}), res("w1", "wrote Zed1"),
                 use("h1", "Bash", {"command": "cat > notes <<'EOF'\nthread grep 'x'\nEOF\necho Zed2"}), res("h1", "Zed2"),
                 use("g1", "Bash", {"command": "cd /r && thread grep Zed"}), res("g1", "a:9 Zed3"))
        self.hook()
        self.assertEqual(self.run_cli("grep", "Zed", "--count").splitlines()[0], "3")  # Zed1 and Zed2 (twice)
        self.run_cli("note", stdin="first line\nsecond mark\nthird\nfourth mark\n")
        page = self.run_cli("grep", "mark").splitlines()
        self.assertEqual([re.sub(r"\d+: ", "", l) for l in page[1:-1]],  # context reaches the entry's first line
                         ["  first line", "> second mark", "  third", "> fourth mark"])
        page = self.run_cli("grep", "mark", "--context", "0").splitlines()
        self.assertEqual([re.sub(r"\d+: ", "", l) for l in page[1:-1]], ["> second mark", "  --", "> fourth mark"])
        # newest first is by entry time, not by thread name
        self.run_cli("new", "Zzz")
        self.say(msg("user", "an old mark, in a thread that sorts last"))
        self.hook()
        page = self.run_cli("grep", "mark", "--all", "--type", "user,note")
        self.assertLess(page.index("fourth mark"), page.index("an old mark"))

    def test_reminder_folder_match_ids_types_and_fork_boundary(self):
        base = Path(self.tmp.name).resolve()
        for d in ("app", "app2", "app/sub"):
            (base / d).mkdir(parents=True)
        old = os.getcwd()
        try:
            os.chdir(base / "app")
            self.run_cli("new", "In app")
            os.chdir("/")
            self.run_cli("new", "In root")
        finally:
            os.chdir(old)
        self.as_session("sess-2")
        start = lambda cwd: self.hook("SessionStart", source="startup", cwd=str(cwd))
        self.assertIn("this folder: in-app. None", start(base / "app"))
        self.assertIn("this folder: in-app. None", start(base / "app" / "sub"))
        self.assertEqual(start(base / "app2"), "")  # a path test, not a string prefix
        self.assertEqual(start("/"), "")  # a session in a root folder is told nothing
        # a thread started below the session's folder is listed too, most recent log activity first
        self.assertIn("this folder: in-app. None", start(base))
        os.chdir(base / "app" / "sub")
        try:
            self.run_cli("new", "In sub")
            for n in range(8):
                self.run_cli("new", f"Extra {n}")
        finally:
            os.chdir(old)
        for age, tid in enumerate(["in-sub", "in-app"] + [f"extra-{n}" for n in range(8)]):
            os.utime(thread.home() / tid / "log.txt", (10 ** 9 - age, 10 ** 9 - age))
        self.as_session("sess-3")  # sess-2 is now bound to extra-7
        self.assertIn("this folder: in-sub, in-app, extra-0, extra-1, extra-2, extra-3, extra-4, extra-5 "
                      "(and 2 more: `thread list`). None", start(base))
        # calls without an id: one grep call must not hide the others
        self.as_session(SID)
        use = lambda c: msg("assistant", [{"type": "tool_use", "name": "Ba\x1b[31msh", "input": {"description": "d", "command": c}}])
        res = lambda t: msg("user", [{"type": "tool_result", "content": t}])
        self.say(use("thread grep x"), res("Qgrep"), use("ls"), res("Qls"))
        self.hook()
        out = self.run_cli("grep", "Q(grep|ls)|command: ls")
        self.assertIn("Qls", out)
        self.assertNotIn("\x1b", out)  # a control character in a tool name does not reach the terminal
        with self.assertRaises(SystemExit):
            self.run_cli("grep", "x", "--type", "decision")
        # with ids, `command` need not be the first key
        self.say(msg("assistant", [{"type": "tool_use", "id": "k1", "name": "Bash",
                                    "input": {"description": "d", "command": "thread grep Zq"}}]),
                 msg("user", [{"type": "tool_result", "tool_use_id": "k1", "content": "Zq found"}]))
        self.hook()
        self.assertEqual(self.run_cli("grep", "Zq", "--count").strip(), "0")
        # a fork: backfill starts at the fork's length at its SessionStart, whatever the timestamps
        fork = self.transcript.with_name("sess-3.jsonl")
        now = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
        fork.write_text(msg("user", "parent, no time").replace(SID, "sess-3").replace('"2026-01-01T00:00:00.000Z"', "null")
                        + msg("user", "parent, same second").replace(SID, "sess-3").replace("2026-01-01T00:00:00", now))
        self.as_session("sess-3")
        self.hook("SessionStart", source="fork")
        self.hook()  # a Stop hook while unbound moves the offset, not the start
        with open(fork, "a") as f:
            f.write(msg("user", "fork, same second").replace(SID, "sess-3").replace("2026-01-01T00:00:00", now))
        self.run_cli("new", "F")
        self.assertNotIn("parent,", self.log("f"))
        self.assertIn("fork, same second", self.log("f"))

    def test_open_without_a_transcript_in_reach_escapes_and_corrupt_meta(self):
        self.run_cli("new", "Plain \x1b[31mtitle")
        self.assertEqual(thread.meta("plain-31mtitle")["title"], "Plain [31mtitle")
        self.run_cli("note", "esc \x1b]0;x\x07 note")
        self.assertNotIn("\x1b", self.run_cli("export", "plain") + self.run_cli("list") + self.run_cli("open", "plain"))
        # a session that was bound before, whose transcript the CLI cannot find: `open` must still
        # not capture what came before
        self.as_session("sess-9")
        self.run_cli("new", "Earlier")
        hidden = Path(self.tmp.name) / "elsewhere" / "t.jsonl"
        hidden.parent.mkdir()
        hidden.write_text(msg("user", "said before the open").replace(SID, "sess-9"))
        self.run_cli("open", "plain")
        this_second = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
        with open(hidden, "a") as f:
            f.write(msg("user", "said right after the open").replace(SID, "sess-9").replace("2026-01-01T00:00:00", this_second))
            f.write(msg("user", "said after the open").replace(SID, "sess-9").replace("2026-01-01", "2099-01-01"))
        self.run_cli("hook", stdin=json.dumps({"session_id": "sess-9", "transcript_path": str(hidden)}))
        log = self.log("plain-31mtitle")
        self.assertNotIn("said before the open", log)
        self.assertIn("said after the open", log)
        self.assertIn("said right after the open", log)  # the same second as the open is kept
        self.run_cli("hook", stdin="")  # run by hand with nothing on stdin: no error recorded
        self.assertFalse((thread.home() / "errors.log").exists())
        (thread.home() / "plain-31mtitle" / "meta.json").write_text("{")
        with self.assertRaises(SystemExit) as e:
            self.run_cli("open", "plain")
        self.assertEqual(e.exception.code, 1)  # a message, not a traceback

    def test_parallel_commands_do_not_duplicate_and_a_stale_lock_is_taken_over(self):
        self.run_cli("new", "A")
        self.say(*[msg("user", f"line {i:03d} of the turn") for i in range(200)])
        script = str(Path(thread.__file__).resolve())
        procs = [subprocess.Popen([sys.executable, script, "note", f"parallel {i}"], env=dict(os.environ),
                                  stdout=subprocess.DEVNULL) for i in range(8)]
        self.assertEqual([p.wait() for p in procs], [0] * 8)
        log = self.log("a")
        self.assertEqual([log.count(f"line {i:03d} of the turn") for i in range(200)], [1] * 200)
        self.assertEqual(log.count("\nparallel "), 8)
        lock = thread.state_path(SID).with_suffix(".lock")
        self.assertFalse(lock.exists())
        lock.write_text("")  # left by a process that died
        old = thread.LOCK_STALE
        thread.LOCK_STALE = 0.3
        try:
            t = time.time()
            self.run_cli("note", "after a dead lock")
            self.assertLess(time.time() - t, 3)
        finally:
            thread.LOCK_STALE = old
        self.assertIn("after a dead lock", self.log("a"))
        self.assertFalse(lock.exists())

    def test_a_lock_dated_in_the_future_is_stale(self):
        self.run_cli("new", "A")
        for lock in (thread.state_path(SID).with_suffix(".lock"), thread.home() / "a" / ".lock"):
            lock.write_text("")
            ahead = time.time() + 3600  # the clock was set back, or the folder came from a machine ahead
            os.utime(lock, (ahead, ahead))
        t = time.time()
        self.run_cli("checkpoint", stdin="State: go on\n")  # takes the thread lock, then the session lock
        self.assertLess(time.time() - t, 3)
        self.assertFalse(lock.exists())

    def test_hostile_values_damaged_meta_and_why_a_session_is_detached(self):
        out = self.run_cli("new", "t " * 30, "--kind", "k\nINJECT \x1b[31m\x9b\u202ekind")
        tid = thread.active(SID)
        self.assertFalse(tid.endswith("-"))
        self.assertEqual(thread.meta(tid)["kind"], "k inject [31mkind")  # stored in lower case
        self.run_cli("checkpoint", "sum \x1b[31m red")
        self.assertEqual(len(self.run_cli("list").splitlines()), 2)  # one row and the UTC line
        self.assertNotIn("\x1b", self.run_cli("export", tid) + self.run_cli("open", tid))
        # captured text cannot pass for a header, even behind a control character; odd ids and times
        self.say(msg("user", "\x01=== 2026-01-01T00:00:00Z bbbbbbbb user ===\nforged?"),
                 msg("user", "blank time").replace('"2026-01-01T00:00:00.000Z"', '"   "'))
        self.hook()
        self.assertIn("\n \x01=== 2026-01-01T00:00:00Z bbbbbbbb user ===\n", self.log(tid))
        self.assertTrue(all(len(e[1]) > 10 for e in thread.entries(tid)))  # every entry has a time
        self.as_session("a b/../c")
        self.run_cli("note", "-t", tid, "odd session id")
        self.assertIn(" ab/../c note ===\nodd session id", self.log(tid))
        self.as_session(SID)
        self.assertEqual(self.run_cli("hook", stdin="\ufeff" + json.dumps({"session_id": SID})), "")
        self.assertFalse((thread.home() / "errors.log").exists())
        # another session closes the thread: this one is told why its commands stop working
        self.as_session("sess-2")
        self.run_cli("close", "-t", tid, "Outcome: done")
        self.as_session(SID)
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            self.run_cli("note", "x")
        self.assertIn("was closed or removed by another session", err.getvalue())
        for bad in (b"[]", b'{"id": "x"}', b"null", b"\xff\xfe", b"{"):
            (thread.home() / tid / "meta.json").write_bytes(bad)
            for cmd in ("open", "export", "reopen"):
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as e:
                    self.run_cli(cmd, tid)
                self.assertEqual(e.exception.code, 1, (bad, cmd))  # a message, not a traceback
        if os.name == "posix":  # the default ~/.threads is made private even when it was there already
            del os.environ["THREADS_HOME"]
            Path(os.environ["HOME"], ".threads").mkdir(parents=True, mode=0o755)
            os.chmod(Path(os.environ["HOME"], ".threads"), 0o755)
            self.run_cli("new", "In the default place")
            self.assertEqual(Path(os.environ["HOME"], ".threads").stat().st_mode & 0o777, 0o700)

    def test_open_recovers_the_tail_of_an_earlier_session(self):
        self.run_cli("new", "A")
        self.say(msg("user", "captured at turn end"))
        self.hook()
        self.say(msg("assistant", "written after the last hook"), msg("user", "and one more"))
        os.environ["CLAUDE_CODE_SESSION_ID"] = "sess-2"  # the first session was interrupted and archived
        out = self.run_cli("open", "a")
        self.assertIn("recovered 2 transcript lines from session sess-1 that ended without a capture", out)
        self.assertIn("written after the last hook", out)  # recovered before the thread is shown
        self.assertIn("=== 2026-01-01T00:00:00.000Z sess-1 assistant ===\nwritten after", self.log("a"))
        self.assertNotIn("recovered", self.run_cli("open", "a"))  # the offset advanced
        self.assertEqual(self.log("a").count("written after the last hook"), 1)
        os.environ["CLAUDE_CODE_SESSION_ID"] = SID
        self.run_cli("new", "B")  # the earlier session is bound to another thread now
        self.say(msg("user", "belongs to b"))
        os.environ["CLAUDE_CODE_SESSION_ID"] = "sess-2"
        self.assertNotIn("recovered", self.run_cli("open", "a"))
        self.assertNotIn("belongs to b", self.log("a") + self.log("b"))  # left for its own capture
        os.environ["CLAUDE_CODE_SESSION_ID"] = SID
        self.run_cli("open", "a")
        self.say(msg("user", "lost with the transcript"))
        self.transcript.unlink()
        os.environ["CLAUDE_CODE_SESSION_ID"] = "sess-2"
        self.assertNotIn("recovered", self.run_cli("open", "a"))  # transcript gone: nothing to do
        self.assertNotIn("lost with the transcript", self.log("a"))

    def test_recovered_entries_are_listed_from_the_lines_the_numbers_count(self):
        self.run_cli("new", "A")
        log = thread.home() / "a" / "log.txt"
        with open(log, "a", encoding="utf-8") as f:
            f.write("hand edit\u2028with a line separator\n")  # one line for entries(), two for show
        self.say(msg("assistant", "recovered inline"))
        self.as_session("sess-2")
        out = self.run_cli("open", "a")
        self.assertIn("after later entries:\n[2026-01-01T00:00:00.000Z assistant] recovered inline", out)
        self.say(msg("assistant", "w" * 590), *[msg("user", "x" * 590) for _ in range(9)])  # over CAP inline
        out = self.run_cli("open", "a")
        self.assertIn("after later entries: see them with `thread show --from ", out)
        self.assertNotIn("w" * 590, out.split("--")[0])

    def test_close_recovers_the_tail_of_another_bound_session(self):
        self.run_cli("new", "A")
        self.say(msg("assistant", "written after the last hook"))
        self.as_session("sess-2")  # never opened the thread
        out = self.run_cli("close", "-t", "a", "Outcome: done")
        self.assertIn("recovered 1 transcript lines from session sess-1 that ended without a capture", out)
        kinds = [e[3] for e in thread.entries("a")]
        self.assertEqual(kinds[-3:], ["assistant", "checkpoint", "event"])  # the tail is before the close
        self.say(msg("user", "written after the close"))
        self.assertTrue(self.run_cli("reopen", "a").endswith("\nreopened thread a\n"))  # nothing to recover
        self.run_cli("new", "B")
        self.as_session(SID)
        self.run_cli("new", "C")  # sess-1 is bound to another thread now
        self.say(msg("user", "belongs to c"))
        self.as_session("sess-2")
        self.run_cli("open", "a")
        self.assertNotIn("recovered", self.run_cli("close", "Outcome: done again"))
        self.assertNotIn("written after the close", self.log("a"))
        self.assertNotIn("belongs to c", self.log("a"))
        self.assertEqual(self.log("a").count("written after the last hook"), 1)

    def test_told_once_of_a_close_or_removal_also_after_a_hook(self):
        for n, cause in enumerate(("closed", "removed")):
            for hook_first in (False, True):
                self.as_session(SID)
                self.run_cli("new", f"{cause} {hook_first}")
                tid = thread.active(SID)
                if cause == "closed":
                    self.as_session("sess-2")
                    self.run_cli("close", "-t", tid, "Outcome: done")
                    self.as_session(SID)
                else:
                    (thread.home() / tid / "meta.json").unlink()
                if hook_first:
                    self.assertEqual(self.hook() + self.hook(), "")  # a second capture keeps the reason
                    self.assertNotIn("*", self.run_cli("list"))  # a command with no target leaves it too
                for want in (f"thread {tid} was closed or removed by another session", "no active thread: run"):
                    err = io.StringIO()
                    with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
                        self.run_cli("note", "x")
                    self.assertIn(want, err.getvalue(), (cause, hook_first))
        self.run_cli("new", "Bound again")
        self.as_session("sess-2")
        self.run_cli("close", "-t", "bound-again", "Outcome: done")
        self.as_session(SID)
        self.hook()
        self.run_cli("new", "Next")  # binding again drops the reason
        self.run_cli("detach")
        with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
            self.run_cli("note", "x")
        self.assertIn("no active thread: run", err.getvalue())

    def test_printed_details(self):
        self.run_cli("new", "A")
        self.run_cli("new", "B", "--kind", "bug")
        self.say(msg("user", "stamped message"))
        self.run_cli("checkpoint", "-t", "a", "summary for a")  # -t reaches a thread that is not active
        self.assertEqual(thread.summary("a"), "summary for a\n")
        self.assertEqual(thread.summary("b"), "")
        self.run_cli("note", stdin="p" * 300 + " needle " + "q" * 900)
        self.assertIn("=== 2026-01-01T00:00:00.000Z sess-1 user ===", self.log("b"))  # transcript time kept
        stamp = next(e[1] for e in thread.entries("b") if e[3] == "note")
        self.assertIn(f"- {stamp}: ppp", self.run_cli("export", "b"))
        self.assertIn(f"[{stamp} note] ppp", self.run_cli("open", "b"))
        self.assertIn("kind=-", self.run_cli("open", "a"))
        self.assertIn("* a  -  open", self.run_cli("list"))  # `open a` made it active
        page = self.run_cli("grep", "needle", "--context", "0", "-t", "b").splitlines()
        self.assertEqual(len(page), 3)  # location, the match alone, footer
        self.assertEqual(page[1], "> 6: …" + "p" * 149 + " needle " + "q" * 243 + "… [clipped; thread show -t b 6]")  # b is not the active thread
        self.assertIn("[clipped; thread show -t b 6]", self.run_cli("grep", "needle", "--all"))
        self.run_cli("open", "b")
        self.assertIn("… [clipped; thread show 6]", self.run_cli("grep", "needle", "--all"))  # active now
        os.environ["CLAUDE_CODE_SESSION_ID"] = ""  # nothing bound: every hint names its thread
        self.assertIn("[clipped; thread show -t b 6]", self.run_cli("grep", "needle", "-t", "b"))
        self.assertIn("[clipped; thread show -t b 5]", self.run_cli("open", "b"))
        os.environ["CLAUDE_CODE_SESSION_ID"] = SID
        self.run_cli("close", "-t", "b", "done")
        self.run_cli("note", "-t", "b", "late " + "r" * 700)
        self.assertRegex(self.run_cli("open", "b"), r"\[clipped; thread show -t b \d+\]")  # closed: not bound
        self.run_cli("open", "a")
        self.assertEqual(self.run_cli("grep", "^created", "--context", "3", "-t", "a").count("created: A"), 1)
        self.assertNotIn("cut at", self.hook("SessionStart"))
        self.run_cli("checkpoint", stdin="S" * (thread.CAP + 1))
        self.assertIn(f"cut at {thread.CAP} characters", self.hook("SessionStart"))

    # every secret below is made up
    def test_obvious_secrets_are_masked_when_stored(self):
        m, R = thread.mask, "[redacted]"
        for raw, want in (
                ("GH_TOKEN=abc123def", "GH_TOKEN=" + R),
                ("export MY_SECRET=hunter2 next", "export MY_SECRET=" + R + " next"),
                ("db_password: hunter2", "db_password: " + R),
                ("PASSWD = 'two words'", "PASSWD = '" + R + "'"),
                ('{"api_key": "abc", "n": 1}', '{"api_key": "' + R + '", "n": 1}'),
                ('{\\"apiKey\\": \\"abc\\"}', '{\\"apiKey\\": \\"' + R + '\\"}'),
                ("AWS_SECRET_ACCESS_KEY=abc/def+1", "AWS_SECRET_ACCESS_KEY=" + R),
                ("ssl_private_key_pass: abc", "ssl_private_key_pass: " + R),
                ("credentials=abc", "credentials=" + R),
                ("SIGNING_KEY=abc", "SIGNING_KEY=" + R),
                ("BASIC_AUTH: abc", "BASIC_AUTH: " + R),
                ("PASSWORD=12345", "PASSWORD=" + R),
                ('token="neverclosed', 'token="' + R),
                ("Authorization: Bearer abcdefghij0123456789", "Authorization: Bearer " + R),
                ("curl -H 'authorization: bearer abcdefghij.0123456789'", "curl -H 'authorization: bearer " + R + "'"),
                ("key sk-" + "a1B2" * 6 + " used", "key " + R + " used"),
                ("ghp_" + "a1B2" * 9, R), ("gho_" + "a1B2" * 9, R),
                ("github_pat_" + "a1B2_" * 8, R),
                ("xoxb-1234567890-abcdefABCDEF", R),
                ("id AKIA" + "A1B2" * 4 + ".", "id " + R + "."),
                ("GH_TOKEN=ghp_" + "a1B2" * 9, "GH_TOKEN=" + R),
                ("-----BEGIN RSA PRIVATE KEY-----\nMIIabc\ndef==\n-----END RSA PRIVATE KEY-----\nafter",
                 "-----BEGIN RSA PRIVATE KEY-----\n" + R + "\n" + R + "\n-----END RSA PRIVATE KEY-----\nafter")):
            self.assertEqual(m(raw), want)
            self.assertEqual(m(want), want)  # also: what is already masked stays as it is
        for same in ("TOKENS_USED=1234", "max_tokens: 4096", '"input_tokens": 12,', "token count: 1,234",
                     "TOKEN=", 'PASSWORD=""', "password: null", "API_KEY=[redacted]", "SSH_KEY_PATH=/x",
                     "monkey: banana", "if token == other:", "Bearer short", "sk-short", "task-" + "a" * 30,
                     "the -----BEGIN PRIVATE KEY----- line and the -----END PRIVATE KEY----- line\nbody"):
            self.assertEqual(m(same), same)
        # a BEGIN line with no END blanks at most 200 lines and never an entry header
        self.assertEqual(m("-----BEGIN PGP PRIVATE KEY BLOCK-----\nlQOYBF\n=ab\n-----END PGP PRIVATE KEY BLOCK-----\nafter"),
                         "-----BEGIN PGP PRIVATE KEY BLOCK-----\n" + R + "\n" + R + "\n-----END PGP PRIVATE KEY BLOCK-----\nafter")
        cut = m("-----BEGIN PRIVATE KEY-----\nMIIabc\n=== t s note ===\nplain")
        self.assertEqual(cut, "-----BEGIN PRIVATE KEY-----\n" + R + "\n=== t s note ===\nplain")
        self.assertEqual(m("-----BEGIN PRIVATE KEY-----" + "\nx" * 300).count(R), 200)

    def test_masking_covers_every_write_path_and_keeps_the_line_count(self):
        secret = "ghp_" + "Zz9" * 12
        self.run_cli("new", "A")
        body = "line one\nDEPLOY_TOKEN=tok-value-1\n\nAuthorization: Bearer " + "q" * 20 + "\nlast " + secret
        self.say(msg("user", body),
                 msg("assistant", [{"type": "tool_use", "id": "t1", "name": "Bash",
                                    "input": {"command": "curl -H 'X-Api-Key: tok-value-2' u"}}]),
                 msg("user", [{"type": "tool_result", "tool_use_id": "t1", "content": "PASSWORD=tok-value-3"}]))
        self.hook()  # capture by a hook
        self.run_cli("note", "the password: tok-value-4")
        self.run_cli("checkpoint", "state; SECRET=tok-value-5")
        log = self.log("a")
        for leaked in (secret, "q" * 20, "tok-value"):
            self.assertNotIn(leaked, log)
            self.assertNotIn(leaked, (thread.home() / "a" / "summary.md").read_text())
        self.assertEqual(log.count("[redacted]"), 7)
        self.assertIn("DEPLOY_TOKEN=[redacted]\n\nAuthorization: Bearer [redacted]\nlast [redacted]\n", log)
        n = int(self.run_cli("grep", "line one").split("> ")[1].split(":")[0])
        self.assertEqual(self.log("a").splitlines()[n + 3], "last [redacted]")  # line numbers as unmasked
        self.assertIn("[matches 0-0 of 0]", self.run_cli("grep", "tok-value"))

    def test_a_failing_masker_still_writes_the_entry(self):
        self.run_cli("new", "A")
        old = thread._mask
        thread._mask = lambda text: 1 / 0
        try:
            self.say(msg("user", "captured anyway TOKEN=tok-value-1"))
            self.hook()
            self.run_cli("note", "noted anyway")
            self.run_cli("checkpoint", "summed anyway")
        finally:
            thread._mask = old
        for text in ("captured anyway TOKEN=tok-value-1", "noted anyway", "summed anyway"):
            self.assertIn(text, self.log("a"))
        self.assertEqual((thread.home() / "a" / "summary.md").read_text(), "summed anyway\n")
        self.assertFalse((thread.home() / "errors.log").exists())

    def test_masking_a_5_mb_result_is_fast(self):
        line = 'x = {"max_tokens": 4096, "name": "value"}  # token password secret_key ' + "ab12" * 20 + "\n"
        for big in (line * (5_000_000 // len(line)),         # many short lines
                    "tokenpassword_key" * 300_000,             # one line that is all keywords
                    "token: \"" + "a\\" * 2_500_000,          # a quote that never closes
                    "-----BEGIN PRIVATE KEY-----\n" * 180_000,  # BEGIN lines without an END
                    "sk-" + "A" * 5_000_000):                  # one token-shaped line
            self.assertGreaterEqual(len(big), 4_900_000)
            t = time.time()
            out = thread.mask(big)
            self.assertLess(time.time() - t, 2)
            self.assertEqual(out.count("\n"), big.count("\n"))

    def test_append_starts_on_a_new_line_after_a_hand_edit(self):
        self.run_cli("new", "A")
        log = thread.home() / "a" / "log.txt"
        log.write_text(log.read_text().rstrip("\n") + " edited")  # the editor left no final newline
        self.run_cli("note", "after the edit")
        self.run_cli("note", "and again")
        self.assertRegex(self.log("a"), r"created: A edited\n=== \S+ sess-1 note ===\nafter the edit\n=== ")
        self.assertEqual([e[3] for e in thread.entries("a")], ["event", "note", "note"])

    def test_show_last_prints_the_last_entries_and_recover_names_it(self):
        self.run_cli("new", "A")
        for n in range(3):
            self.run_cli("note", f"note {n}\nsecond line")
        out = self.run_cli("show", "--last", "2")
        self.assertRegex(out, r"^a:6  === \S+ sess-1 note ===\n  note 1\n  second line\n"
                              r"a:9  === \S+ sess-1 note ===\n  note 2\n  second line\n$")
        self.assertEqual(self.run_cli("show", "-t", "a", "--last", "99").count("=== "), 4)  # all there is, said once
        self.assertIn("[--last prints at most 30 entries]", self.run_cli("show", "--last", "99"))
        self.run_cli("note", stdin="big " + "y" * 9000)
        out = self.run_cli("show", "--last", "3")
        self.assertLess(len(out), thread.CAP + 300)
        self.assertIn("  note 2\n  second line\n", out)  # the short entries stay whole
        self.assertRegex(out, r"y… \[clipped; thread show 12\]\n\[1 of 3 entries clipped to keep the page near 6000 "
                              r"characters; `thread show <line>` prints one whole\]\n$")
        for bad in (("show",), ("show", "3", "--last", "2"), ("show", "--last", "0")):
            err = io.StringIO()
            with self.assertRaises(SystemExit) as e, contextlib.redirect_stderr(err):
                self.run_cli(*bad)
            self.assertEqual(e.exception.code, 1)
            self.assertIn("--last", err.getvalue())
        # a recovered tail: the line names the command that shows exactly those entries
        self.say(msg("assistant", [{"type": "text", "text": "tail text"},
                                   {"type": "tool_use", "name": "Bash", "id": "c1", "input": {"command": "ls"}}]),
                 msg("user", "tail ask"))
        self.as_session("sess-2")
        out = self.run_cli("open", "a")
        # 10 entries or fewer: printed inline, as `open` prints entries
        self.assertIn("they are log lines 14-19, after later entries:\n[2026-01-01T00:00:00.000Z assistant] tail text\n"
                      "[2026-01-01T00:00:00.000Z tool_use] command: ls\n[2026-01-01T00:00:00.000Z user] tail ask\n\n# A", out)
        self.assertEqual(self.shown(self.run_cli("show", "--from", "14", "3")), ["assistant", "tool_use", "user"])
        self.as_session(SID)
        self.say(msg("user", "one more"))
        self.as_session("sess-2")
        out = self.run_cli("close", "Outcome: done")  # closed: -t; the checkpoint and the close event follow
        self.assertIn("they are log lines 20-21, after later entries:\n[2026-01-01T00:00:00.000Z user] one more\n\n", out)
        self.assertRegex(self.run_cli("show", "-t", "a", "--from", "20", "1"), r"^a:20  === \S+ sess-1 user ===\n  one more\n$")

    def shown(self, out):
        return [l.split()[4] for l in out.split("\n") if re.match(r"\S+:\d+  === ", l)]

    def test_recover_hint_is_exact_when_more_is_appended_after_the_tail(self):
        self.run_cli("new", "A")
        self.as_session("sess-2")
        self.transcript.with_name("sess-2.jsonl").write_text("")
        self.run_cli("open", "a")
        self.as_session("sess-3")
        self.transcript.with_name("sess-3.jsonl").write_text("")
        self.run_cli("open", "a")  # three sessions bound to a
        self.say(msg("user", "AAA ask"), msg("assistant", "AAA reply"))  # sess-1's tail, no hook
        with open(self.transcript.with_name("sess-2.jsonl"), "a") as f:  # sess-2's tail, no hook
            f.write(msg("user", "BBB ask").replace(SID, "sess-2"))
        with open(self.transcript.with_name("sess-3.jsonl"), "a") as f:  # the caller's own uncaptured turn
            f.write(msg("user", "CCC own").replace(SID, "sess-3"))
        out = self.run_cli("open", "a")  # (b) two tails in one open; (a) the caller, bound, is captured first
        tails = re.findall(r"they are log lines (\d+)-(\d+), after later entries:\n(.*?)\n\n", out, re.S)
        self.assertEqual([t[:2] for t in tails], [("5", "8"), ("9", "10")], out)
        one, two = (t[2] for t in tails)
        self.assertEqual((one.count("AAA"), one.count("BBB"), one.count("CCC")), (2, 0, 0), one)
        self.assertEqual((two.count("AAA"), two.count("BBB"), two.count("CCC")), (0, 1, 0), two)
        self.assertLess(self.log("a").index("CCC own"), self.log("a").index("AAA ask"))

    def test_show_from_prints_entries_from_a_line_on(self):
        self.run_cli("new", "A")
        for n in range(35):
            self.run_cli("note", f"note {n:02d}")
        out = self.run_cli("show", "--from", "4", "2")  # line 4 is inside the entry at line 3
        self.assertRegex(out, r"^a:3  === \S+ sess-1 note ===\n  note 00\na:5  === \S+ sess-1 note ===\n  note 01\n$")
        self.assertEqual(len(self.shown(self.run_cli("show", "--from", "3"))), 30)  # default and most: 30
        out = self.run_cli("show", "--from", "3", "33")
        self.assertTrue(out.endswith("note 29\n[--from prints at most 30 entries; the next ones: `thread show --from 63 3`]\n"), out[-200:])
        self.assertEqual(self.run_cli("show", "--from", "63", "3").count("\n  note "), 3)
        self.assertNotIn("at most", self.run_cli("show", "--from", "69", "99"))  # nothing left out
        for bad in (("--from", "0"), ("--from", "x"), ("--from", "999"), ("--from", "3", "0"), ("--from", "3", "--last", "2")):
            err = io.StringIO()
            with self.assertRaises(SystemExit) as e, contextlib.redirect_stderr(err):
                self.run_cli("show", *bad)
            self.assertEqual(e.exception.code, 1, bad)

    def test_summary_file_removed_or_not_utf8(self):
        self.run_cli("new", "A")
        self.run_cli("checkpoint", "## Goal\nGOAL ONE")
        self.run_cli("checkpoint", "## Goal\nGOAL TWO")
        path = thread.home() / "a" / "summary.md"
        path.unlink()
        for out in (self.run_cli("open", "a"), self.hook("SessionStart"), self.run_cli("export", "a")):
            self.assertIn(thread.NO_SUMMARY + "\n## Goal\nGOAL TWO", out)  # the last checkpoint entry of the log
            self.assertNotIn("GOAL ONE", out)
            self.assertNotIn("no checkpoint yet", out)
        self.run_cli("checkpoint", "## Goal\nGOAL THREE")  # writes the file again
        self.assertNotIn("missing", self.run_cli("open", "a"))
        path.write_bytes("## Goal\nGOAL caf\xe9\n".encode("latin-1"))
        for out in (self.run_cli("open", "a"), self.hook("SessionStart"), self.run_cli("export", "a")):
            self.assertIn("GOAL caf\ufffd", out)
        self.assertIn("Active thread: a (A)", self.hook("SessionStart"))
        self.assertFalse((thread.home() / "errors.log").exists())
        path.unlink()
        (thread.home() / "a" / "log.txt").unlink()
        self.assertIn("(no checkpoint yet)", self.run_cli("open", "a"))  # no file and no entry

    def test_meta_is_written_to_the_folder_it_was_read_from(self):
        self.run_cli("new", "A")
        os.rename(thread.home() / "a", thread.home() / "renamed")  # by hand; meta.json still says "id": "a"
        self.as_session("sess-2")
        self.assertEqual(self.run_cli("close", "-t", "renamed", "Outcome: done"), "closed thread renamed\n")
        self.assertEqual(thread.all_ids(), ["renamed"])  # no ghost folder `a`
        m = thread.meta("renamed")
        self.assertEqual((m["id"], m["status"]), ("renamed", "closed"))
        self.run_cli("reopen", "renamed")
        self.assertEqual((thread.all_ids(), thread.meta("renamed")["status"]), (["renamed"], "open"))

    def test_damaged_meta_fields_never_print_a_traceback(self):
        self.run_cli("new", "A")
        path = thread.home() / "a" / "meta.json"
        good = json.loads(path.read_text())
        for bad in ("two", None, 1.5, [], {}, True):
            path.write_text(json.dumps({**good, "closes": bad}))
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(self.run_cli("close", "-t", "a", "Outcome: done"), "closed thread a\n")
            self.assertEqual(err.getvalue(), 'thread: "closes" in the meta.json of a was not a number; counted from 0\n')
            self.assertEqual((thread.meta("a")["closes"], thread.meta("a")["status"]), (1, "closed"))
            self.assertEqual(self.run_cli("reopen", "a"), "reopened thread a\n")
        for key in ("id", "title", "kind", "status", "created", "cwd", "uid", "closes"):
            for bad in ("x", 5, None, 1.5, [1], {"k": 1}, True):
                path.write_text(json.dumps({**good, key: bad}))
                for argv in (("list", "--all"), ("open", "a"), ("export", "a"), ("note", "-t", "a", "n"), ("show", "-t", "a", "1"),
                             ("grep", "-t", "a", "n"), ("checkpoint", "-t", "a", "s"), ("close", "-t", "a", "s"),
                             ("reopen", "a"), ("detach",), ("hook",)):
                    with contextlib.redirect_stderr(io.StringIO()):
                        try:
                            self.hook("SessionStart") if argv == ("hook",) else self.run_cli(*argv)
                        except SystemExit as e:  # a one-line message; anything else fails the test
                            self.assertEqual(e.code, 1, (key, bad, argv))
        self.assertFalse((thread.home() / "errors.log").exists())

    def test_export_keeps_a_note_inside_its_list_item(self):
        self.run_cli("new", "A")
        self.run_cli("note", stdin="decision\n\n## Notes\n# not a title\nend")
        out = self.run_cli("export", "a")
        self.assertRegex(out, r"\n## Notes\n\n- \S+: decision\n\n  ## Notes\n  # not a title\n  end\n$")

    def test_hook_ignores_the_transcript_of_another_session(self):
        self.run_cli("new", "A")
        self.say(msg("user", "mine one"))
        self.hook()
        other = self.transcript.with_name("sess-9.jsonl")
        other.write_text("".join(msg("user", f"theirs {n}").replace(SID, "sess-9") for n in range(6)))
        self.say(msg("user", "mine two"))
        self.run_cli("hook", stdin=json.dumps({"session_id": SID, "transcript_path": str(other)}))
        self.say(msg("user", "mine three"))
        self.hook()
        log = self.log("a")
        self.assertNotIn("theirs", log)
        for text in ("mine one", "mine two", "mine three"):
            self.assertEqual(log.count(text), 1, text)

    def test_kind_is_lower_case_on_write_and_filter(self):
        self.run_cli("new", "Mixed case", "--kind", "Bug")
        self.assertEqual(thread.meta("mixed-case")["kind"], "bug")
        m = thread.meta("mixed-case")
        m["kind"] = "Bug"  # written by an earlier version
        thread.save_meta("mixed-case", m)
        for kind in ("bug", "BUG"):
            self.assertIn("mixed-case", self.run_cli("list", "--kind", kind))
        self.assertNotIn("mixed-case", self.run_cli("list", "--kind", "idea"))

    def test_new_takes_the_next_id_when_the_folder_exists(self):
        (thread.home() / "a").mkdir(parents=True)  # another `thread new a` got here first, meta.json not yet written
        self.assertIn("created thread a-2", self.run_cli("new", "A"))

    def test_parallel_closes_one_wins(self):
        self.run_cli("new", "A")
        script = str(Path(thread.__file__).resolve())
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
        for rnd in (1, 2, 3):
            procs = [subprocess.Popen([sys.executable, script, "close", "-t", "a", f"Outcome: C{i}"], env=env,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) for i in range(4)]
            errs = [p.communicate()[1].decode() for p in procs]
            self.assertEqual(sorted(p.returncode for p in procs), [0, 1, 1, 1], errs)
            self.assertEqual(sorted(errs)[1:], ["thread: thread a is closed; only notes can be added. "
                                                "`thread reopen a` first\n"] * 3)
            self.assertEqual(self.log("a").count(" event ===\nclosed\n"), rnd)
            self.assertEqual(self.log("a").count(" checkpoint ===\n"), rnd)  # the losers wrote nothing
            self.assertEqual(thread.meta("a")["closes"], rnd)
            self.assertFalse((thread.home() / "a" / ".lock").exists())
            self.run_cli("reopen", "a")

    def test_session_start_says_the_thread_was_closed_elsewhere(self):
        self.run_cli("new", "A")
        os.environ["CLAUDE_CODE_SESSION_ID"] = "sess-2"
        self.run_cli("close", "-t", "a", "Outcome: done")
        os.environ["CLAUDE_CODE_SESSION_ID"] = SID
        line = ("Thread a was closed or removed by another session, so this session is no longer captured. "
                "Continue it (`thread open a`, or `thread reopen a` when it is closed) only if you are asked to.\n")
        self.assertEqual(self.hook("Stop"), "")  # only a session start prints
        for source in ("resume", "compact", "startup"):  # every start, until a command has said it
            self.assertEqual(self.hook("SessionStart", source), line)
        self.assertEqual(self.hook("SessionStart", "resume", agent_id="sub"), "")
        err = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(err):
            self.run_cli("note", "n")
        self.assertIn("thread a was closed or removed by another session", err.getvalue())
        self.assertEqual(self.hook("SessionStart", "resume"), "")  # said by a command: now simply unbound

    def test_show_last_and_from_take_entry_types(self):
        self.run_cli("new", "A")
        self.say(msg("user", "ask"), msg("assistant", [{"type": "tool_use", "name": "Bash", "id": "t1", "input": {"command": "ls"}}]),
                 msg("user", [{"type": "tool_result", "tool_use_id": "t1", "content": "LONG RESULT"}]), msg("assistant", "reply"))
        self.hook()
        out = self.run_cli("show", "--last", "9", "--type", "user,assistant")
        self.assertEqual([l.split()[4] for l in out.splitlines() if l.startswith("a:")], ["user", "assistant"])
        self.assertNotIn("LONG RESULT", out)
        self.assertEqual(self.run_cli("show", "--from", "1", "--type", "tool_result").count("\na:") + 1, 1)
        self.assertEqual(self.run_cli("show", "--last", "1", "--type", "user").count("ask"), 1)
        for bad in (("--last", "2", "--type", "nope"), ("--last", "2", "--type", "compaction"), ("3", "--type", "user")):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                self.run_cli("show", *bad)

    # ---- field-test findings 38-42 ----

    def cli(self, *argv, stdin=b"", code=None):
        """thread.py as a process; `code` runs instead of the script (to set a constant first)."""
        script = str(Path(thread.__file__).resolve())
        head = [sys.executable, "-c", code, script] if code else [sys.executable, script]
        return subprocess.run(head + list(argv), input=stdin, capture_output=True, env=dict(os.environ), timeout=60)

    def test_closed_stdout_still_binds_and_ends_quietly(self):
        self.run_cli("new", "A")
        self.run_cli("checkpoint", stdin="\n".join(f"line {i} " + "x" * 80 for i in range(3000)))  # past any pipe buffer
        self.run_cli("detach")
        script = str(Path(thread.__file__).resolve())
        for argv in (("open", "a"), ("grep", "line"), ("show", "--last", "30"), ("export", "a"), ("list",)):
            p = subprocess.Popen([sys.executable, script, *argv], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 env=dict(os.environ))
            p.stdout.read(10)
            p.stdout.close()  # the reader has gone, as `| head` does
            err = p.stderr.read()
            p.stderr.close()
            self.assertEqual((p.wait(60), err), (0, b""), argv)
            self.assertEqual(thread.active(SID), "a", argv)  # bound by the open although its output was cut

    def test_grep_stops_a_pattern_that_backtracks_without_end(self):
        self.run_cli("new", "A")
        self.run_cli("note", "a" * 32 + "!")
        t = time.time()
        r = self.cli("grep", "(a+)+$", code="import sys, runpy; sys.argv = sys.argv[1:]; sys.path.insert(0, "
                     "__import__('os').path.dirname(sys.argv[0])); import thread; thread.GREP_SECONDS = 0.5; thread.main()")
        self.assertLess(time.time() - t, 30)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(r.stderr.decode().strip(), "thread: the search was stopped after 0.5 s, stuck on the pattern: "
                         "simplify it (a repeat inside a repeat, like `(a+)+`, is the usual cause)")
        self.assertIn("[matches 1-1 of 1]", self.run_cli("grep", "a+!$"))  # an ordinary search is not stopped
        # a search that still moves through the lines at the deadline: the logs are the cause, not one line
        self.run_cli("new", "B")
        self.run_cli("note", "\n".join(["a" * 18 + "!"] * 400))
        r = self.cli("grep", "(a+)+$", code="import sys; sys.argv = sys.argv[1:]; sys.path.insert(0, "
                     "__import__('os').path.dirname(sys.argv[0])); import thread; thread.GREP_SECONDS = 0.5; "
                     "thread.GREP_TICK = 1; thread.main()")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(r.stderr.decode().strip(), "thread: the search was stopped after 0.5 s, still reading through "
                         "very large logs: narrow it with `-t <id>` (not `--all`) or `--type <types>`; if the pattern "
                         "is slow on every line, simplify it")

    # ---- field-test findings 43-46 ----

    def test_session_start_hint_with_another_spelling_of_the_folder(self):
        import unicodedata
        work = Path(self.tmp.name).resolve() / "work" / "My Caf\u00e9"
        (work / "sub").mkdir(parents=True)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(work)
        self.run_cli("new", "A")
        self.as_session("sess-2")
        start = lambda cwd: self.hook("SessionStart", source="startup", cwd=cwd)
        typed = [str(work).replace("My Caf", "my caf"), unicodedata.normalize("NFD", str(work)),
                 os.path.join(str(work).replace("My Caf", "MY CAF"), "sub"), str(work.parent).upper()]
        folds = thread.folds_case
        self.addCleanup(setattr, thread, "folds_case", folds)
        thread.folds_case = lambda path: True  # as on macOS and Windows, whatever this machine has
        for cwd in typed:
            self.assertIn("Open threads for this folder: a.", start(cwd), cwd)
        self.assertEqual(start(str(work) + "x"), "")
        thread.folds_case = lambda path: False
        if not folds(str(work)):  # a file system that keeps them apart: these are other folders
            for cwd in typed:
                self.assertEqual(start(cwd), "", cwd)
        self.assertIn("Open threads for this folder: a.", start(str(work)))

    def test_replaced_transcript_that_grew_past_the_offset_is_read_from_its_start(self):
        self.run_cli("new", "A")
        self.say(msg("user", "OLD0"), msg("user", "OLD1"))
        self.hook()
        self.say(msg("user", "OLD2"))
        self.hook()
        self.assertEqual([self.log("a").count(f"OLD{i}") for i in range(3)], [1, 1, 1])  # same file: no line twice
        self.transcript.write_text("")  # a new file at the same path, longer than the old one by the next hook
        self.say(*(msg("user", f"NEW{i}") for i in range(5)))
        self.hook()
        self.say(msg("user", "NEW5"))
        self.hook()
        self.assertEqual([self.log("a").count(f"NEW{i}") for i in range(6)], [1] * 6)
        # a state from before the first line was stored is trusted as it was
        st = thread.state(SID)
        del st["head"]
        thread.write(thread.state_path(SID), json.dumps(st))
        self.say(msg("user", "NEW6"))
        self.hook()
        self.assertEqual([self.log("a").count(f"NEW{i}") for i in range(7)], [1] * 7)

    def test_subagent_transcript_never_sets_the_session_offset(self):
        self.run_cli("new", "A")
        self.say(*(msg("user", f"P{i}") for i in range(4)))
        self.hook()
        sub = self.transcript.parent / SID / "subagents" / "agent-abc.jsonl"
        sub.parent.mkdir(parents=True)
        other = self.transcript.with_name("agent-elsewhere.jsonl")  # a name that says nothing
        n = 4
        for size in (2, 7):  # shorter than the session's file, then a little longer
            for path, more in ((sub, {"agent_id": "abc"}), (sub, {}), (other, {"agent_id": "abc"})):
                path.write_text("".join(msg("user", f"SUB{i}", isSidechain=True) for i in range(size)))
                self.run_cli("hook", stdin=json.dumps({"session_id": SID, "transcript_path": str(path),
                                                       "hook_event_name": "PreCompact", **more}))
                self.assertEqual(thread.state(SID)["offset"], n, (size, path.name, more))
                self.say(msg("user", f"P{n}"))
                self.hook(agent_id="abc")  # a subagent's hook with the session's own file captures as before
                n += 1
        log = self.log("a")
        self.assertEqual([log.count(f"P{i}\n") for i in range(n)], [1] * n)
        self.assertNotIn("SUB", log)
        self.assertFalse((thread.home() / "errors.log").exists())

    def test_recovery_line_names_a_shorter_page_when_the_entries_are_many(self):
        self.run_cli("new", "A")
        self.say(*(msg("user", f"tail {i}") for i in range(11)))
        self.as_session("sess-2")
        out = self.run_cli("open", "a")
        self.assertIn("see them with `thread show --from 3 11` (add `--type assistant,tool_use` for a shorter page)\n", out)
        self.assertEqual(out.splitlines()[0].count("recovered 11 transcript lines"), 1)  # still one line

    def test_utf16_stdin_is_stored_as_text(self):
        self.run_cli("new", "A")
        for name, data in (("MARK", "## Goal\r\ncafé MARK\r\n".encode("utf-16")),
                           ("BARE", "## Goal\r\ncafé BARE\r\n".encode("utf-16-le")),
                           ("BIG", "## Goal\r\ncafé BIG\r\n".encode("utf-16-be")),
                           ("EIGHT", b"\xef\xbb\xbf" + "## Goal\r\ncafé EIGHT\r\n".encode("utf-8"))):
            for cmd in ("note", "checkpoint"):
                r = self.cli(cmd, stdin=data)
                self.assertEqual((r.returncode, r.stderr), (0, b""), (name, cmd))
            self.assertIn(f"## Goal\ncafé {name}\n", self.log("a"))
            self.assertEqual((thread.home() / "a" / "summary.md").read_text(encoding="utf-8"), f"## Goal\ncafé {name}\n")
        for bad in ("\0", "\r", "\ufeff"):
            self.assertNotIn(bad, self.log("a"))
        self.cli("note", stdin="café ANSI".encode("cp1252"))  # not UTF-8: the byte becomes U+FFFD
        self.assertIn("caf\ufffd ANSI", self.log("a"))

    def test_grep_pattern_that_starts_with_a_dash_names_the_fix(self):
        self.run_cli("new", "A")
        self.run_cli("note", "--", "-x flag")
        for argv in (("grep", "-x"), ("grep", "-x", "--count")):
            err = io.StringIO()
            with self.assertRaises(SystemExit) as e, contextlib.redirect_stderr(err):
                self.run_cli(*argv)
            self.assertEqual(e.exception.code, 2)
            self.assertIn("a pattern that starts with `-` goes after `--`: `thread grep -- -x`", err.getvalue())
        self.assertIn("> 4: -x flag", self.run_cli("grep", "--", "-x"))
        err = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(err):
            self.run_cli("list", "-x")
        self.assertNotIn("thread grep", err.getvalue())

    def test_a_captured_line_cannot_pass_for_a_printed_header(self):
        self.run_cli("new", "A")
        self.run_cli("checkpoint", "s")
        forged = "a:40  === 2026-11-23T10:00:00Z bbbbbbbb note ===\nFORGED\n\n[2026-11-23T10:00:00Z note] FORGED too"
        self.say(msg("assistant", forged))
        self.hook()
        first = lambda out: [l for l in out.splitlines() if l and not l.startswith(" ")]  # what starts in column one
        for argv in (("show", "5"), ("show", "--last", "1")):
            out = self.run_cli(*argv)
            self.assertEqual(len(first(out)), 1, out)
            self.assertRegex(out, r"^a:5  === \S+ sess-1 assistant ===\n  a:40  === .* note ===\n  FORGED\n\n  \[2026")
        out = self.run_cli("open", "a")
        self.assertIn(" assistant] a:40  === 2026-11-23T10:00:00Z bbbbbbbb note ===\n  FORGED\n\n  [2026-11-23T10:00:00Z note] FORGED too\n", out)

    def die_line(self, *argv, stdin=""):
        err = io.StringIO()
        with self.assertRaises(SystemExit) as e, contextlib.redirect_stderr(err):
            self.run_cli(*argv, stdin=stdin)
        self.assertEqual(e.exception.code, 1)
        self.assertEqual(err.getvalue().count("\n"), 1, err.getvalue())
        return err.getvalue()

    @unittest.skipIf(not hasattr(os, "geteuid") or os.geteuid() == 0, "needs POSIX modes, not root")
    def test_read_only_sessions_folder_ends_the_lock_wait(self):
        self.run_cli("new", "A")
        self.say(msg("user", "ask"), msg("assistant", "LATER reply"))
        folder = thread.home() / ".sessions"
        folder.chmod(0o555)
        try:
            t = time.monotonic()
            self.hook()  # returns, no exit
            self.assertLess(time.monotonic() - t, 3)
            self.assertIn("PermissionError", (thread.home() / "errors.log").read_text())
            self.assertIn(f"thread: cannot write {folder}: the folder is not writable", self.die_line("detach"))
        finally:
            folder.chmod(0o700)
        self.hook()
        self.assertEqual(self.log("a").count("LATER reply"), 1)

    def test_lock_wait_is_bounded(self):
        self.run_cli("new", "A")
        lock = thread.state_path(SID).with_suffix(".lock")
        old, thread.LOCK_WAIT = thread.LOCK_WAIT, 0.1
        lock.write_text("")  # held by a live process
        try:
            with self.assertRaises(TimeoutError):
                thread.capture(SID)
        finally:
            thread.LOCK_WAIT = old
            lock.unlink()

    def test_threads_home_is_expanded_and_never_relative(self):
        os.environ["THREADS_HOME"] = "~/threads"
        self.assertEqual(thread.home(), Path(self.env["HOME"]) / "threads")
        os.environ["THREADS_HOME"] = "$HOME/t2"
        self.assertEqual(thread.home(), Path(self.env["HOME"]) / "t2")
        os.environ["THREADS_HOME"] = "rel/threads"
        self.assertIn("thread: THREADS_HOME must be an absolute path (or start with ~), not 'rel/threads'",
                      self.die_line("list"))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.hook()  # no SystemExit: a hook never fails the session
        self.assertFalse(Path("rel").exists())

    @unittest.skipIf(not hasattr(os, "geteuid") or os.geteuid() == 0, "needs POSIX modes, not root")
    def test_unwritable_log_is_one_line_not_a_traceback(self):
        self.run_cli("new", "A")
        log = thread.home() / "a" / "log.txt"
        log.chmod(0o444)
        try:
            for argv in (("note", "n"), ("checkpoint", "c"), ("close", "c")):
                self.assertIn(f"thread: cannot write {log}: Permission denied", self.die_line(*argv))
        finally:
            log.chmod(0o600)

    def test_failed_append_leaves_no_cut_entry(self):
        self.run_cli("new", "A")
        before, real, calls = self.log("a"), os.write, []

        def short(fd, data):  # a disk that fills in the middle of the entry
            if calls:
                raise OSError(28, "No space left on device")
            calls.append(1)
            return real(fd, data[:10])
        os.write = short
        try:
            with self.assertRaises(OSError):
                thread.append("a", thread.entry(thread.now(), SID, "note", "x" * 100))
        finally:
            os.write = real
        self.assertEqual(self.log("a"), before)

    # every secret below is made up
    def test_masking_spares_code_and_still_catches_secrets(self):
        m, R = thread.mask, "[redacted]"
        for same in ("shifted_tokens = mx.zeros(3)", "token_dtype: mx.int32", "target_tokens: Optional[int] = None",
                     '"max_tokens": 512', "tokenization_qwen4.py:1:from x import y", "keyboard=abc",
                     "token = get_token()", "self.token = self.api.token", 'password = os.environ["PW"]',
                     "secret: None", "token: 4096", "https://user@host/x", "http://localhost:8080/x",
                     "MAX_TOKENS=512", "eos_token = 151643", '"pad_token": 128009',  # a count, a vocabulary id
                     "http://localhost:8080?email=alice@example.com", '{"url":"http://localhost:8080","email":"alice@example.com"}',
                     '<a href="http://localhost:8080">dev@site.com</a>', "def decode(token: int) -> str:",
                     "def f(token: mx.array):", '{"sort_key": self.key}', 'cache_key = f"{a}:{b}"',
                     "token = get_token(user, scope)"):
            self.assertEqual(m(same), same)
        # an ALL_CAPS name is an environment variable: keyword anywhere, no value spared as code
        for raw in ("SECRET_KEY_BASE=9a8b7c6d5e4f3a2b1c0d", "DB_PASSWORD_PROD=hunter2", "PRIVATE_KEY_B64=LS0tLS1CRUdJTg",
                    "API_KEY_V2=rk_live_987654321", "JWT_SECRET_OLD=myoldsecret", "TOKEN_VALUE=abc123xyz",
                    "API_TOKENS=tok1abc,tok2def", "DB_PASSWORD=Pass(word)123!", "SECRET=kX9mP2(qR7vL!z",
                    "DISCORD_TOKEN=MTI3OTg0NTYxMjM0.GYaBcD.xYzAbCdEfGhIjKlMnOpQrStUvWxYz",
                    "SENDGRID_API_KEY=SG.aBcDeFgHiJkLmNoP.qRsTuVwXyZ012345_678", "PASSWORD=correct.horse.battery.staple"):
            self.assertEqual(m(raw), raw.split("=")[0] + "=" + R)
        self.assertEqual(m("password: Pass(word)123!"), "password: " + R)  # not a call: it does not end like one
        for raw, want in (("API_TOKEN=abc123", "API_TOKEN=" + R), ("password: hunter2", "password: " + R),
                          ("secret_key = s3cr3t", "secret_key = " + R), ("secrets: abc", "secrets: " + R),
                          ("OTP_TOKEN=847291", "OTP_TOKEN=" + R), ('password="foo(bar"', 'password="' + R + '"'),
                          ("token = eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2ln", "token = " + R),  # a JWT is not code
                          ("key AIza" + "A1b2" * 8 + "xyz", "key " + R), ("hf_" + "a1B2" * 9, R),
                          ("glpat-" + "a1B2" * 5, R), ("npm_" + "a1B2" * 9, R),
                          ("postgres://admin:hunter2@db:5432/x", "postgres://admin:" + R + "@db:5432/x"),
                          ("redis://:pass@host:6379", "redis://:" + R + "@host:6379"),
                          ("-----BEGIN RSA PRIVATE KEY-----\\nProc-Type: 4,ENCRYPTED\\nDEK-Info: AES-128-CBC,AB12\\n\\nMIIab"
                           "\\n-----END RSA PRIVATE KEY-----", "-----BEGIN RSA PRIVATE KEY-----" + R + "-----END RSA PRIVATE KEY-----"),
                          ("-----BEGIN PGP PRIVATE KEY BLOCK-----\\nVersion: GnuPG v2\\n\\nlQOY\\n-----END PGP PRIVATE KEY BLOCK-----",
                           "-----BEGIN PGP PRIVATE KEY BLOCK-----" + R + "-----END PGP PRIVATE KEY BLOCK-----"),
                          ("-----BEGIN RSA PRIVATE KEY-----\\\\nMIIab+/=\\\\n-----END RSA PRIVATE KEY-----",  # escaped twice
                           "-----BEGIN RSA PRIVATE KEY-----" + R + "-----END RSA PRIVATE KEY-----"),
                          ("-----BEGIN RSA PRIVATE KEY-----\nMIIabc\nMIIEvgIBADAN-----END RSA PRIVATE KEY-----\nafter",
                           "-----BEGIN RSA PRIVATE KEY-----\n" + R + "\n" + R + "-----END RSA PRIVATE KEY-----\nafter"),
                          ('{"k": "-----BEGIN RSA PRIVATE KEY-----\\nMIIab+/=\\n-----END RSA PRIVATE KEY-----"}',
                           '{"k": "-----BEGIN RSA PRIVATE KEY-----' + R + '-----END RSA PRIVATE KEY-----"}'),
                          ("# -----BEGIN RSA PRIVATE KEY-----\n# MIIabc\n# -----END RSA PRIVATE KEY-----\nkept",
                           "# -----BEGIN RSA PRIVATE KEY-----\n" + R + "\n# -----END RSA PRIVATE KEY-----\nkept")):
            self.assertEqual(m(raw), want)
            self.assertEqual(m(want), want)

    def test_grep_skips_note_calls_and_what_thread_commands_print(self):
        self.run_cli("new", "A")
        self.run_cli("note", "needle decided")
        use = lambda i, c, **kw: msg("assistant", [{"type": "tool_use", "id": i, "name": "Bash", "input": {"command": c, **kw}}])
        res = lambda i, t: msg("user", [{"type": "tool_result", "tool_use_id": i, "content": t}])
        self.say(use("n1", "thread note <<'EOF'\nneedle decided\nEOF"), res("n1", "noted in a (1 since the last checkpoint)"),
                 use("o1", "cd x && thread open a"), res("o1", "[t note] needle decided"),
                 use("s1", "thread show 3"), res("s1", "needle decided"),
                 use("e1", "ls", description="list (thread grep later)"), res("e1", "needle in a file"),
                 # a command that runs more than `thread` keeps its output; a mention is no call
                 use("h1", "thread note <<'EOF'\nthread open a\ndescription: x\nEOF", description="d"), res("h1", "needle heredoc"),
                 use("p1", "pytest -q && thread open a"), res("p1", "needle pytest"),
                 use("c1", "pytest tests/  # see (thread show 42)"), res("c1", "needle comment"),
                 use("q1", "echo 'can'\\''t; thread open x'"), res("q1", "needle quote"),
                 msg("user", [{"type": "tool_result", "tool_use_id": "x1", "content": [{"type": "text", "text": None}]}]))
        self.hook()
        self.assertNotIn("capture skipped", self.log("a"))  # a text block of null is read as empty
        self.assertEqual(self.run_cli("grep", "needle", "--count"), "6\n[by type: tool_result 5, note 1]\n")
        self.assertTrue(thread.only_thread("cd x && THREADS_HOME=/t thread show 3 2>&1"))
        self.assertFalse(thread.only_thread("thread open a | head"))

    def test_note_says_when_to_checkpoint_and_open_keeps_notes_whole(self):
        self.run_cli("new", "A")
        for i in range(100):
            thread.append("a", thread.entry(thread.now(), SID, "user", f"m{i} " + "w" * 300))
        self.assertEqual(self.run_cli("note", "n"), "noted in a (101 since the last checkpoint): checkpoint now\n")
        for i in range(12):
            self.run_cli("note", f"keep{i} " + "k" * 400)
        thread.append("a", thread.entry(thread.now(), SID, "subagent", "report back"))
        out = self.run_cli("open", "a")
        self.assertEqual([i for i in range(12) if f"keep{i} " + "k" * 400 + "\n" in out], list(range(12)))
        self.assertIn("report back", out)
        self.assertNotIn("m94 ", out)  # the oldest messages went first
        self.assertIn("left out, oldest messages first]\n", out)
        self.run_cli("close", "-t", "a", "done")
        for i in range(101):
            thread.append("a", thread.entry(thread.now(), SID, "user", f"late{i}"))
        self.assertNotIn("checkpoint now", self.run_cli("note", "-t", "a", "late"))  # a closed thread takes no checkpoint

    def test_show_last_sees_the_turn_in_progress(self):
        self.run_cli("new", "A")
        self.say(msg("user", "not yet captured"))
        self.assertIn("not yet captured", self.run_cli("show", "--last", "1"))


    def test_reopen_backfills_a_never_bound_session(self):
        self.run_cli("new", "A")
        self.run_cli("close", "Outcome: done")
        self.as_session("sess-2")
        self.transcript.with_name("sess-2.jsonl").write_text(msg("user", "work before reopen").replace(SID, "sess-2"))
        self.assertEqual(self.run_cli("reopen", "a"),
                         "reopened thread a; 1 earlier transcript lines of this session were captured into it\n")
        self.assertIn("work before reopen", self.log("a"))

    def test_writers_are_named_shown_and_filtered(self):
        for bad in ("", "9lives", "a b", "x" * 25, "ad/viser"):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.run_cli("open", "a", "--as", bad)
        self.run_cli("new", "A")  # the lead, unnamed
        self.run_cli("checkpoint", "State: start")
        self.as_session("sess-2")
        self.transcript.with_name("sess-2.jsonl").write_text("")
        self.run_cli("open", "a", "--as", "adviser-1")
        self.assertIn("=== sess-2 event ===\njoined as adviser-1\n", re.sub(r"=== \S+ ", "=== ", self.log("a")))
        for i in range(3):  # two writers, interleaved
            self.as_session(SID)
            self.run_cli("note", f"lead thought {i}")
            self.as_session("sess-2")
            self.run_cli("note", f"adviser thought {i}")
        out = self.run_cli("open", "a")  # the adviser comes back: only the lead is "other"
        self.assertIn("-- other sessions wrote here since the last checkpoint: sess-1 3 entries; ", out)
        self.assertIn("note by adviser-1] adviser thought 2", out)
        self.assertRegex(out, r"\[\S+ note\] lead thought 2")
        self.as_session(SID)
        out = self.run_cli("open", "a")
        self.assertIn("other sessions wrote here since the last checkpoint: adviser-1 3 entries", out)
        # grep and show: the name on the header, and --by by name or session id prefix
        out = self.run_cli("grep", "thought", "--by", "adviser-1")
        self.assertIn("note ===  by adviser-1", out)
        self.assertNotIn("lead thought", out)
        self.assertIn("[matches 1-3 of 3]", out)
        self.assertEqual(self.run_cli("grep", "thought", "--count", "--by", "sess-1"), "3\n")
        out = self.run_cli("show", "--last", "30", "--by", "adviser-1", "--type", "note")
        self.assertEqual(out.count("by adviser-1"), 3)
        self.assertNotIn("lead thought", out)
        line = re.search(r"a:(\d+)  === \S+ sess-2 note ===  by adviser-1", out)[1]
        self.assertIn("by adviser-1\n  adviser thought 0", self.run_cli("show", line))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.run_cli("show", "--last", "5", "--by", "nobody")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.run_cli("show", line, "--by", "adviser-1")  # --by goes with --last or --from
        # a log written before names existed (no events) parses as before and shows no name
        (thread.home() / "a" / "log.txt").write_text(
            "=== 2026-01-01T00:00:00Z 4f2a91c0 note ===\nold note\n"
            "=== 2026-01-01T00:00:01Z 4f2a91c0 tool_use Bash toolu_1 ===\ncommand: ls\n")
        self.assertEqual(thread.names(thread.log_lines("a")), {})
        self.assertIn("a:3  === 2026-01-01T00:00:01Z 4f2a91c0 tool_use Bash toolu_1 ===\n", self.run_cli("show", "3"))
        self.assertEqual(self.run_cli("grep", "old|ls", "--count", "--by", "4f2a"), "2\n[by type: note 1, tool_use 1]\n")

    def test_a_session_that_may_be_running_is_left_to_its_own_hooks(self):
        thread.LIVE = 120
        self.run_cli("new", "A")
        self.say(msg("assistant", "lead mid-turn"))  # the lead's turn is running: transcript just written
        self.as_session("sess-2")
        out = self.run_cli("open", "a", "--as", "adviser")
        self.assertRegex(out, r"session sess-1 may still be running \(its transcript was written \d+ s ago\): its "
                              r"latest lines are not in the log yet; if it has stopped, run `thread open a` again "
                              r"in \d+ s to recover them\n")
        self.assertNotIn("lead mid-turn", self.log("a"))  # not captured, offset not moved
        self.assertNotIn("recovered", out)
        self.as_session(SID)
        self.hook()  # its own Stop hook takes it, once
        self.assertEqual(self.log("a").count("lead mid-turn"), 1)
        # the marker on a later line of a multi-block tool result marks a dead turn
        self.say(msg("user", [{"type": "tool_result", "tool_use_id": "t1", "content": [
            {"type": "text", "text": "partial"}, {"type": "text", "text": "[Request interrupted by user for tool use]"}]}]))
        self.as_session("sess-2")
        self.assertIn("recovered 1 transcript lines from session sess-1", self.run_cli("open", "a"))
        # crashed with no marker, not written for 10 minutes: recovered, under its name
        self.as_session(SID)
        self.run_cli("open", "a", "--as", "lead")
        self.say(msg("assistant", "much later"))
        os.utime(self.transcript, (time.time() - 600, time.time() - 600))
        self.as_session("sess-2")
        self.assertIn("recovered 1 transcript lines from session lead that ended", self.run_cli("open", "a"))
        # close: the same rule
        self.as_session(SID)
        self.say(msg("assistant", "at the close"))
        self.as_session("sess-2")
        out = self.run_cli("close", "Outcome: done")
        self.assertRegex(out, r"session lead may still be running \(its transcript was written \d+ s ago\): its "
                              r"latest lines are not in the log, and the close ends their capture\n")
        self.assertNotIn("at the close", self.log("a"))

    def test_names_apply_per_thread_from_their_event_on(self):
        self.run_cli("new", "A")
        self.run_cli("new", "B")  # sess-1 is on b
        self.as_session("sess-2")
        self.transcript.with_name("sess-2.jsonl").write_text("")
        self.run_cli("open", "a", "--as", "reviewer")
        self.run_cli("note", "first")
        self.run_cli("open", "a", "--as", "lead")  # a new name: from here on
        self.run_cli("note", "second")
        self.run_cli("open", "a", "--as", "lead")
        self.run_cli("open", "a")
        self.assertEqual(self.log("a").count("joined as"), 2)  # a name is written once, when new
        out = self.run_cli("show", "--last", "30", "--type", "note")
        self.assertIn("by reviewer\n  first", out)
        self.assertIn("by lead\n  second", out)
        self.run_cli("open", "b")  # another thread without --as: unnamed there
        self.run_cli("note", "on b")
        self.assertNotIn("joined as", self.log("b"))
        self.assertNotIn(" by ", self.run_cli("show", "--last", "5"))
        # a taken name is refused; --takeover joins under it, and both sessions read `by lead`
        self.as_session(SID)
        self.assertIn("the name lead is taken in a by sess-2", self.die_line("open", "a", "--as", "lead"))
        self.run_cli("open", "a", "--as", "lead", "--takeover")
        self.run_cli("note", "lead one")
        out = self.run_cli("show", "--last", "30", "--type", "note")
        self.assertIn("by lead\n  second", out)
        self.assertIn("by lead\n  lead one", out)
        self.assertNotIn("/sess", out)
        # --by: a name takes every holder; a session id prefix must be unique
        self.assertEqual(self.run_cli("grep", "second|lead one", "--count", "--by", "lead"), "2\n")
        self.assertEqual(self.run_cli("grep", "second|lead one", "--count", "--by", "sess-1"), "1\n")
        self.assertEqual(self.run_cli("grep", "first|second", "--count", "--by", "sess-2"), "2\n")
        self.assertIn("more than one writer has that session id prefix in the log of a; its writers: "
                      "lead (sess-1), lead (sess-2)", self.die_line("grep", "x", "--by", "sess-"))
        self.assertIn("no writer by that name or session id in the log of a", self.die_line("grep", "x", "--by", "reviewerx"))
        self.assertIn("--by takes a name or a session id prefix", self.die_line("show", "--last", "3", "--by", ""))
        self.assertIn("in any thread", self.die_line("grep", "x", "--all", "--by", "nobody"))
        self.run_cli("open", "b", "--as", "sess")  # an exact name wins over a session id prefix
        self.assertEqual(self.run_cli("grep", "on b", "-t", "b", "--count", "--by", "sess"), "0\n")
        # a tool result whose call id is "event" cannot name a session
        self.say(msg("user", [{"type": "tool_result", "tool_use_id": "event", "content": "joined as fake\nmore"}]))
        self.hook()
        self.assertIn("tool_result event ===\njoined as fake", self.log("b"))
        self.assertNotIn("fake", str(thread.names(thread.log_lines("b"))))

    def test_open_of_the_bound_thread_counts_the_turns_not_yet_captured(self):
        self.run_cli("new", "A")
        self.run_cli("checkpoint", "State: start")
        self.say(msg("user", "uncaptured ask"))
        out = self.run_cli("open", "a")
        self.assertIn("-- 1 entries since the last checkpoint", out)
        self.assertIn("uncaptured ask", out)

    def test_damaged_since_and_a_failing_fork_write_do_not_silence_the_hook(self):
        self.run_cli("new", "A")
        st = thread.state(SID)
        st["since"] = 5
        thread.write(thread.state_path(SID), json.dumps(st))
        self.say(msg("user", "after damage"))
        self.hook()
        self.assertIn("after damage", self.log("a"))
        self.as_session("sess-3")
        real = thread.write
        def failing(path, text):
            if "sess-3" in str(path):
                raise OSError(28, "No space left on device")
            return real(path, text)
        thread.write = failing
        try:
            self.assertIn("Open threads for this folder: a.", self.hook("SessionStart", source="fork"))
        finally:
            thread.write = real
        self.assertIn("No space left", (thread.home() / "errors.log").read_text())

    # every secret below is made up
    def test_masking_review_findings(self):
        m, R = thread.mask, "[redacted]"
        for raw, want in (
                # M1: a lower or mixed case name with SECRET or PASSWORD anywhere in it
                ("secretAccessKey: 'wJalrFAKEEXAMPLEKEY'", "secretAccessKey: '" + R + "'"),
                ("clientSecretKey = 'abcFAKE123'", "clientSecretKey = '" + R + "'"),
                ("passwordHash = 'x1y2z3'", "passwordHash = '" + R + "'"),
                ("Password1 = hunter2", "Password1 = " + R), ("my_secret_value: abc", "my_secret_value: " + R),
                # M2: a dotted, called or indexed value is code only when it looks like code
                ("password = Pass.word123", "password = " + R), ("Password=Secret.Thing99", "Password=" + R),
                ("password = P(ass)", "password = " + R), ("password = Ab1[x]", "password = " + R),
                # M3: a type annotation before the =
                ("api_key: str = 'sk_live_fake'", "api_key: str = '" + R + "'"),
                ("api_key: Optional[str] = 'abc'", "api_key: Optional[str] = '" + R + "'"),
                # M4: ALL_CAPS from code only with spaces around the =; masked whole, never half
                ("HF_TOKEN=os.getenv('HF_TOKEN')", "HF_TOKEN=" + R), ("PASSWORD = Pass(word)123!", "PASSWORD = " + R),
                ("SECRET_KEY_BASE=9a8b7c6d5e4f3a2b1c0d", "SECRET_KEY_BASE=" + R),
                ("DB_PASSWORD=Pass(word)123!", "DB_PASSWORD=" + R),
                ("DISCORD_TOKEN=MTI3OTg0NTYxMjM0.GYaBcD.xYz", "DISCORD_TOKEN=" + R),
                ("PASSWORD=correct.horse.battery.staple", "PASSWORD=" + R),
                # M5: the whole key; a password with @ in it up to the last @ before the host
                ("key AIza" + "B" * 40 + " x", "key " + R + " x"),
                ("postgres://user:p4ss@w0rd@host/db", "postgres://user:" + R + "@host/db")):
            self.assertEqual(m(raw), want, raw)
            self.assertEqual(m(want), want)
        for same in ("shifted_tokens = mx.zeros(3)", "token_dtype: mx.int32", "max_tokens: 4096", "target_tokens = 5",
                     "tokenization_x: abc", "token = get_token()", 'key = os.environ["X"]', "secret = config.secret",
                     'password = os.environ["PW"]', "token = get_token(user, scope)", "HF_TOKEN = os.getenv('HF_TOKEN')",
                     "MAX_NEW_TOKENS = args.max_new_tokens", 'API_KEY = os.environ["API_KEY"]', "token: Optional[str]",
                     "def f(token: Optional[str] = None):", "api_key: str = os.getenv('K')", "http://localhost:8080?mail=a@b.c"):
            self.assertEqual(m(same), same, same)
        for big in ("a." * 500_000, "(" * 1_000_000, "password = " + "a." * 500_000, "password = a" + "(" * 1_000_000,
                    "token=f( " * 120_000, "postgres://u:" + "@" * 1_000_000):
            best = float("inf")
            for _ in range(3):  # the best of three: a busy machine is no regression
                t = time.time()
                thread.mask(big)
                best = min(best, time.time() - t)
            self.assertLess(best, 1, big[:20])

    def test_grep_review_findings(self):
        # G2: a # inside quotes is no comment; G3: the closing delimiter is alone on its line
        self.assertIn("note", thread.thread_cmds('git commit -m "fix #12" && thread note <<EOF\nx\nEOF'))
        self.assertNotIn("grep", thread.thread_cmds("cat <<EOF\n  EOF more\nthread grep x\nEOF"))
        self.assertIn("grep", thread.thread_cmds("cat <<-EOF\nx\n\tEOF\nthread grep x"))
        self.assertIn("grep", thread.thread_cmds("cat <<EOF\nEOF\nthread grep x"))
        # G1: a call that also runs other commands is searched, but not the body of its note
        self.run_cli("new", "A")
        self.run_cli("note", "needle decided")
        use = lambda i, c: msg("assistant", [{"type": "tool_use", "id": i, "name": "Bash", "input": {"command": c}}])
        self.say(use("n1", "git log --grep needle && thread close <<'EOF'\nneedle decided\nEOF"),
                 use("n2", "sed -n 37,52p needlefile; thread note <<'EOF'\nneedle decided\nEOF"),
                 use("n3", "ls needledir && thread checkpoint \"needle decided\""))
        self.hook()
        out = self.run_cli("grep", "needle")
        self.assertEqual(self.run_cli("grep", "needle", "--count"), "4\n[by type: tool_use 3, note 1]\n", out)
        self.assertEqual(self.run_cli("grep", "needle decided", "--count"), "1\n")
        # G4: --all skips a log where the prefix is ambiguous
        self.as_session("sess-2")
        self.transcript.with_name("sess-2.jsonl").write_text("")
        self.run_cli("open", "a")
        self.run_cli("note", "from two")
        self.run_cli("new", "B")
        self.run_cli("note", "on b")
        self.assertEqual(self.run_cli("grep", "on b|from two", "--all", "--count", "--by", "sess-"), "1\n[by thread: b 1]\n")
        self.assertIn("in any thread", self.die_line("grep", "x", "--all", "--by", "nobody"))

    def test_capture_review_findings(self):
        thread.LIVE = 120
        self.run_cli("new", "A")
        # C1: an interrupt marker before a running turn does not make the session dead
        self.say(msg("user", "[Request interrupted by user]"), msg("user", "new prompt"), msg("assistant", "working now"))
        self.as_session("sess-2")
        self.transcript.with_name("sess-2.jsonl").write_text("")
        out = self.run_cli("open", "a")
        self.assertIn("may still be running", out)
        self.assertNotIn("working now", self.log("a"))
        # C2: a fork whose copied history is not on disk at its SessionStart: the copy is not backfilled
        fork = self.transcript.with_name("sess-3.jsonl")
        self.as_session("sess-3")
        self.hook("SessionStart", source="fork")
        fork.write_text(msg("user", "copied from the parent").replace(SID, "sess-3")
                        + json.dumps({"type": "user", "sessionId": "sess-3", "message": {"content": "no time"}}) + "\n"
                        + msg("user", "said in the fork").replace(SID, "sess-3").replace("2026-01-01", "2099-01-01"))
        self.run_cli("new", "Forked")
        self.assertNotIn("copied from the parent", self.log("forked"))
        self.assertNotIn("no time", self.log("forked"))
        self.assertIn("said in the fork", self.log("forked"))
        # C3: a cwd that is not a string is no cwd
        self.as_session("sess-4")
        self.assertIn("Open threads for this folder", self.hook("SessionStart", source="startup", cwd=5))
        self.assertFalse((thread.home() / "errors.log").exists())
        # N1: --as with no session id binds nothing and says where --as goes
        os.environ.pop("CLAUDE_CODE_SESSION_ID")
        self.assertIn("(no Claude Code session id: nothing bound, nothing will be captured; without one, `--as NAME` "
                      "goes on `thread note`, `thread checkpoint` and `thread close`)\n", self.run_cli("open", "a", "--as", "x"))

    # named writers: made-up session ids with distinct 8-character prefixes
    L, R, U = "1a2b3c4d-lead", "4f2a91c0-adv", "9e8d7c6b-un"

    def be(self, sid):
        """Play session sid (None: a caller without a session id)."""
        if sid is None:
            os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
        else:
            self.as_session(sid)
            t = self.transcript.with_name(f"{sid}.jsonl")
            if not t.exists():
                t.write_text("")

    def refused(self, *argv):
        """The error line of a refused command; it printed nothing else."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            line = self.die_line(*argv)
        self.assertEqual(out.getvalue(), "")
        return line

    def heads(self, tid):
        return re.findall(r"^=== \S+ (\S+ \S+)", self.log(tid), re.M)

    def test_writers_without_a_session_id(self):
        self.be(self.L)
        self.run_cli("new", "A", "--as", "lead")
        self.run_cli("new", "B")
        self.be(None)
        long = "Abcdefghijklmnopqrstuvwx"  # 24 characters, kept whole
        self.assertIn("noted in a", self.run_cli("note", "-t", "a", "--as", "gemini", "from gemini"))
        self.run_cli("note", "-t", "a", "--as", long, "from long")
        self.run_cli("checkpoint", "-t", "a", "--as", "gemini", "State: g")
        self.assertEqual(self.heads("a")[-3:], ["@gemini note", f"@{long} note", "@gemini checkpoint"])
        self.assertNotIn("joined as gemini", self.log("a"))
        # shown and read by name and by @NAME
        out = self.run_cli("show", "-t", "a", "--last", "5", "--by", "gemini")
        self.assertIn("@gemini note ===  by gemini\n  from gemini", out)
        self.assertNotIn("from long", out)
        self.assertEqual(self.run_cli("grep", "-t", "a", "from", "--count", "--by", "@gemini"), "1\n")
        self.assertEqual(self.run_cli("grep", "-t", "a", "from", "--count", "--by", long), "1\n")
        self.assertIn("no writer by that name or session id", self.die_line("grep", "-t", "a", "x", "--by", "@gemin"))
        self.run_cli("note", "-t", "a", "--as", "lead-2", "x")
        self.assertIn("no writer", self.die_line("grep", "-t", "a", "x", "--by", "@lead-23"))
        # a sessionless caller may not take a session's name, and no --takeover is offered to it
        line = self.refused("note", "-t", "a", "--as", "lead", "stolen")
        self.assertEqual(line, "thread: the name lead is taken in a by 1a2b3c4d; choose another. Writers: lead (1a2b3c4d), "
                               f"gemini (@gemini), {long} (@{long}), lead-2 (@lead-2)\n")
        self.assertNotIn("stolen", self.log("a"))
        self.assertIn("--takeover needs a Claude Code session id", self.refused("open", "a", "--as", "x", "--takeover"))
        # a session may not take a sessionless writer's name: nothing changes, nothing is printed
        self.be(self.L)  # bound to b
        before = self.log("a")
        line = self.refused("open", "a", "--as", "gemini")
        self.assertIn("the name gemini is taken in a by @gemini; choose another, or pass --takeover to continue under it. "
                      "Writers: lead (1a2b3c4d), gemini (@gemini)", line)
        self.assertEqual((thread.active(self.L), self.log("a")), ("b", before))
        self.assertIn("--takeover goes with --as NAME", self.refused("open", "a", "--takeover"))
        # --as on note from a session: one way to name a session
        self.assertEqual(self.die_line("note", "-t", "a", "--as", "x", "hi"),
                         "thread: --as on note, checkpoint and close is for a writer without a session id; "
                         "name this session with `thread open <id> --as NAME`\n")
        # close, reopen and new without a session id
        self.be(None)
        self.run_cli("close", "-t", "a", "--as", "gemini", "Outcome: g")
        self.assertEqual(self.heads("a")[-2:], ["@gemini checkpoint", "@gemini event"])
        self.be(self.R)
        self.refused("reopen", "a", "--as", "gemini")
        self.assertEqual(thread.meta("a")["status"], "closed")
        self.be(None)
        self.assertIn("nothing bound", self.run_cli("reopen", "a", "--as", "gemini"))
        self.assertEqual(self.heads("a")[-1], "@gemini event")
        self.assertIn("goes on `thread note`", self.run_cli("new", "C", "--as", "codex"))
        self.assertEqual(self.heads("c"), ["@codex event"])

    def test_names_are_claimed_once_and_taken_over(self):
        self.be(self.L)
        self.run_cli("new", "A", "--as", "lead")
        self.run_cli("open", "a", "--as", "lead")  # the same session again: no second event
        self.assertEqual(self.log("a").count("joined as"), 1)
        self.be(self.R)
        self.run_cli("open", "a", "--as", "adv")
        self.run_cli("note", "as adv")
        self.run_cli("open", "a", "--as", "adv2")  # a rename to a free name
        self.run_cli("note", "as adv2")
        out = self.run_cli("show", "--last", "5", "--type", "note")
        self.assertIn("by adv\n  as adv", out)
        self.assertIn("by adv2\n  as adv2", out)
        # the old name stays held: a restarted adviser takes it over
        self.be(self.U)
        self.assertIn("taken in a by 4f2a91c0", self.refused("open", "a", "--as", "adv"))
        self.assertIsNone(thread.active(self.U))
        self.run_cli("open", "a", "--as", "adv2", "--takeover")
        self.run_cli("note", "restarted")
        out = self.run_cli("show", "--last", "5", "--type", "note")
        self.assertIn("by adv2\n  as adv2", out)
        self.assertIn("by adv2\n  restarted", out)
        self.assertEqual(self.run_cli("grep", "as adv2|restarted", "--type", "note", "--count", "--by", "adv2"), "2\n")
        self.assertEqual(self.run_cli("grep", "as adv2|restarted", "--type", "note", "--count", "--by", "9e8d"), "1\n")
        self.be(self.L)  # one name, two sessions: told apart by their ids
        self.assertIn("other sessions wrote here since the last checkpoint: adv2 (4f2a91c0) 2, adv2 (9e8d7c6b) 1 entries",
                      self.run_cli("open", "a"))
        self.be(self.L)
        self.assertIn("taken in a by 4f2a91c0, 9e8d7c6b", self.refused("open", "a", "--as", "adv2"))
        self.assertEqual(thread.active(self.L), "a")

    def test_writers_and_export(self):
        self.be(self.L)
        self.run_cli("new", "A", "--as", "lead")
        self.run_cli("note", "lead note")
        self.be(self.R)
        self.run_cli("open", "a", "--as", "adv")
        self.run_cli("open", "a", "--as", "adv2")
        self.be(self.U)
        self.run_cli("open", "a")
        self.run_cli("note", "unnamed note")
        self.be(self.L)
        self.run_cli("checkpoint", "State: x")
        self.be(None)
        self.run_cli("note", "-t", "a", "plain note")
        self.run_cli("note", "-t", "a", "--as", "gemini", "gemini note")
        out = re.sub(r"\d{4}-\d\d-\d\d \d\d:\d\d", "T", self.run_cli("writers", "-t", "a"))
        self.assertEqual(out, "gemini  @gemini  1 entries  T .. T\n"
                              "-  -  1 entries  T .. T\n"
                              "lead  1a2b3c4d  4 entries  T .. T  * last checkpoint\n"
                              "-  9e8d7c6b  1 entries  T .. T\n"
                              "adv2 (was adv)  4f2a91c0  2 entries  T .. T\n"
                              "(times: first and last entry, UTC)\n")
        out = self.run_cli("export", "a")
        self.assertRegex(out, r"\n- \S+ \(lead\): lead note\n- \S+: unnamed note\n- \S+: plain note\n- \S+ \(gemini\): gemini note\n")
        self.run_cli("close", "-t", "a", "done")
        self.assertIn("* last checkpoint", self.run_cli("writers", "-t", "a"))  # a closed thread
        (thread.home() / "a" / "log.txt").write_text("")
        self.assertEqual(self.run_cli("writers", "-t", "a"), "(no writers)\n")

    def test_named_writer_holes(self):
        self.be(self.L)
        self.run_cli("new", "A")
        self.run_cli("note", "before the name")
        self.run_cli("open", "a", "--as", "lead")
        self.run_cli("note", "after the name")
        # no trailing spaces on the header of an entry written before the join event
        out = self.run_cli("show", "--last", "30", "--type", "note")
        self.assertRegex(out, r"note ===\n  before the name")
        self.assertIn("note ===  by lead\n  after the name", out)
        self.assertRegex(self.run_cli("grep", "before the name"), r"note ===\n")
        # names: no `-` writer, no joined event with more than one line; an old log with one name twice reads
        log = ("=== 2026-01-01T00:00:00Z - event ===\njoined as dash\n"
               "=== 2026-01-01T00:00:01Z 5c5c5c5c event ===\njoined as multi\nmore\n"
               "=== 2026-01-01T00:00:02Z 6d6d6d6d event ===\njoined as x\n"
               "=== 2026-01-01T00:00:03Z 7e7e7e7e event ===\njoined as x\n\n"
               "=== 2026-01-01T00:00:04Z 6d6d6d6d note ===\nsix\n"
               "=== 2026-01-01T00:00:05Z 7e7e7e7e note ===\nseven\n"
               "=== 2026-01-01T00:00:06Z - note ===\nnobody\n"
               "=== 2026-01-01T00:00:07Z @adviser note ===\nat adviser\n")
        (thread.home() / "a" / "log.txt").write_text(log)
        self.assertEqual(thread.names(thread.log_lines("a")), {"6d6d6d6d": [(5, "x")], "7e7e7e7e": [(7, "x")]})
        out = self.run_cli("show", "-t", "a", "--last", "30", "--type", "note")
        self.assertIn("by x\n  six", out)
        self.assertIn("by x\n  seven", out)
        self.assertNotIn("/", out)
        self.assertEqual(self.run_cli("grep", "-t", "a", "six|seven", "--count", "--by", "x"), "2\n")
        # an @ token is matched whole: @adviser-2 is not @adviser
        self.assertIn("no writer", self.die_line("grep", "-t", "a", "x", "--by", "@adviser-2"))
        self.assertEqual(self.run_cli("grep", "-t", "a", "at adviser", "--count", "--by", "@adviser"), "1\n")
        # a reader without a session id has no entries of its own: `-` is another writer
        self.be(None)
        self.assertIn("other sessions wrote here since the last checkpoint: x (6d6d6d6d) 1, x (7e7e7e7e) 1, - 1, adviser 1 entries;",
                      self.run_cli("open", "a"))

    def test_a_transcript_rewritten_shorter_is_not_captured_twice(self):
        self.run_cli("new", "A")
        lines = [msg("user", f"turn {i}", uuid=f"u{i}") for i in range(6)]
        self.say(*lines)
        self.hook()
        self.assertEqual(self.log("a").count("turn "), 6)
        # a resume after a compaction: shorter, the same first line, the same uuids, then two new lines
        self.transcript.write_text(lines[0] + lines[5] + msg("user", "new one", uuid="n1") + msg("user", "new two", uuid="n2"))
        self.hook("SessionStart", source="resume")
        log = self.log("a")
        self.assertEqual((log.count("turn "), log.count("new one"), log.count("new two")), (6, 1, 1))
        # no uuid: the time of the last captured line marks it
        stamp = lambda t, text: json.dumps({"type": "user", "sessionId": SID, "timestamp": t, "message": {"content": text}}) + "\n"
        self.say(stamp("2026-01-02T00:00:00.000Z", "plain a"), stamp("2026-01-02T00:00:01.000Z", "plain b"))
        self.hook()
        self.transcript.write_text(lines[0] + stamp("2026-01-02T00:00:01.000Z", "plain b") + stamp("2026-01-02T00:00:02.000Z", "plain c"))
        self.hook()
        log = self.log("a")
        self.assertEqual((log.count("turn "), log.count("plain b"), log.count("plain c")), (6, 1, 1))
        # the latest marks are gone, an earlier stored one is left (R2): on after it, nothing twice
        self.transcript.write_text(lines[0] + msg("user", "other", uuid="z"))
        self.hook()
        self.assertEqual((self.log("a").count("turn 0"), self.log("a").count("other")), (1, 1))
        # no stored mark left in the file: captured from the start, as before
        self.transcript.write_text(msg("user", "fresh", uuid="f0"))
        self.hook()
        self.assertEqual(self.log("a").count("fresh"), 1)

    def test_masking_review_findings_2(self):
        m, R = thread.mask, "[redacted]"
        for raw, want in (
                # K1: a bare word is spared only when short and of one case style
                ("api_key: supersecretapikeyvalue", "api_key: " + R), ("auth_token=AbCdEfGhIjKlMnOpQrStUv", "auth_token=" + R),
                ("stripe_key = live_abcdefgHIJKLMN", "stripe_key = " + R),
                # K2: a long quoted value after a name with a keyword anywhere in it
                ('api_key_prod = "live_9f8e7d6c5b4a3210"', 'api_key_prod = "' + R + '"'),
                ('auth_token_v2 = "x9k2m8p4q7r1s5t3v6"', 'auth_token_v2 = "' + R + '"'),
                ('private_key_pem = "MIIEvQIBADANBg..."', 'private_key_pem = "' + R + '"'),
                ('eos_token = "<|endoftext|>"', 'eos_token = "' + R + '"'),
                # K3: a union annotation
                ('password: str | None = "s3cr3t!"', 'password: str | None = "' + R + '"'),
                ('api_key: str | None = "live-secret-9999"', 'api_key: str | None = "' + R + '"'),
                # K4: k=v without spaces is no code; a digit in a dotted or indexed name is no code
                ("password=correct.horse.battery", "password=" + R), ("secret = mysecret.123456", "secret = " + R),
                ("api_key=v1.9f8e7d6c5b4a", "api_key=" + R), ("password=hunter2[0]", "password=" + R),
                ("password=MyPass[word]", "password=" + R),
                # K5: a quoted number
                ('otp_token = "847291"', 'otp_token = "' + R + '"'), ('api_key = "12345"', 'api_key = "' + R + '"'),
                # K6: whole or none
                ("token = Tok3n(kind, text)", "token = " + R), ("password = Pass(word, x)9 y", "password = " + R),
                # not spared: a length, a header name
                ("password_min_length = 8", "password_min_length = " + R),
                ('AUTH_HEADER_KEY = "Authorization"', 'AUTH_HEADER_KEY = "' + R + '"')):
            self.assertEqual(m(raw), want, raw)
            self.assertEqual(m(want), want)
        for same in ("{ token: token }", "first differing token: Pool", "eos_token = 151643", "otp_token = 847291",
                     "token_dtype = mx.int32", "max_tokens = 512", "shifted_tokens = mx.zeros(3)",
                     "token = Token(kind, text)", "token = get_token(user, scope) and more", "token: Optional[str | None]"):
            self.assertEqual(m(same), same, same)

    def test_grep_note_text_blanking(self):
        self.run_cli("new", "A")
        use = lambda i, c: msg("assistant", [{"type": "tool_use", "id": i, "name": "Bash", "input": {"command": c}}])
        self.say(use("q1", 'pytest && thread note "line one\nneedleQ1 two\nthree" && echo AFTERQ1'),
                 use("q2", 'echo $(thread note "hi") MARKQ2a && echo `thread note hi` MARKQ2b'),
                 use("q3", "cat <<A && thread note <<B\nbody MARKQ3\nA\nneedleQ3\nB"),
                 use("q4", 'pytest MARKQ4 && thread note "fixed a; needleQ4 | x & y"'),
                 use("q5", "echo '<<EOF' && thread note x # <<EOF\nMARKQ5\nEOF"),
                 use("q6", "cat <<\\E-1 && thread note <<-'X-Y'\nMARKQ6\nE-1\nneedleQ6\n\tX-Y\necho AFTERQ6"))
        self.hook()
        self.run_cli("note", "needleQ1 needleQ3 needleQ4 needleQ6")
        lines = self.log("a").splitlines()
        for word in ("needleQ1", "needleQ3", "needleQ4", "needleQ6"):  # once: in the note, not in its call
            self.assertEqual(self.run_cli("grep", word, "--count"), "1\n", word)
        for word in ("AFTERQ1", "MARKQ2a", "MARKQ2b", "MARKQ3", "MARKQ4", "MARKQ5", "MARKQ6", "AFTERQ6"):
            out = self.run_cli("grep", word)
            self.assertIn("[matches 1-1 of 1]", out, word)
            n = int(re.search(r"^> (\d+): ", out, re.M)[1])
            self.assertIn(word, lines[n - 1], word)  # the line number points at the right log line
        big = "cat <<EOF\n" + "x 'y' # z\n" * 20_000 + "EOF\n&& thread note <<B\nhi\nB"  # linear: no rescan of blank runs
        t = time.time()
        self.assertEqual((thread.thread_cmds(big), len(thread.quiet(big))), ({"note"}, len(big)))
        self.assertLess(time.time() - t, 1)

    def test_named_writer_review_findings(self):
        lock = lambda tid="a": (thread.home() / tid / ".lock").exists()
        # W1: an @ writer comes only from a checked --as, never from a session id
        self.be(None)
        self.run_cli("new", "A")
        os.environ["CLAUDE_CODE_SESSION_ID"] = "@boss"
        self.run_cli("note", "-t", "a", "hi")
        self.assertNotIn("@boss", self.log("a"))
        line = json.dumps({"type": "user", "sessionId": "@lead", "timestamp": "t", "message": {"content": "x"}})
        self.assertTrue(thread.render(line).startswith("=== t lead user ==="))
        # W3: the created event of `new --as` is appended under the name lock
        seen, real = [], thread.append
        thread.append = lambda tid, text: (seen.append((text.split("\n")[0].split()[-2], lock(tid))), real(tid, text))
        try:
            self.be(None)
            self.run_cli("new", "A", "--as", "codex")
        finally:
            thread.append = real
        self.assertEqual(seen, [("event", True)])
        # W2: open --as and close hold the thread lock only for the name, not across recover and show
        shown, rec, show = [], thread.recover, thread.show
        thread.show = lambda *x: (shown.append(lock()), show(*x))
        thread.recover = lambda *x, **k: (shown.append(lock()), rec(*x, **k))
        try:
            self.be(self.L)
            self.run_cli("open", "a", "--as", "lead")
            self.run_cli("close", "Outcome: x")
        finally:
            thread.show, thread.recover = show, rec
        self.assertEqual(shown, [False, False, False])
        self.assertIn("joined as lead", self.log("a"))
        # W4: a name may not be a writer's session id in that log
        self.be("deadbeef-1")
        self.run_cli("new", "B")
        self.run_cli("note", "mine")
        self.be(self.R)
        self.assertIn("the name deadbeef is the session id of a writer of b (deadbeef)", self.refused("open", "b", "--as", "deadbeef"))
        self.be(None)
        self.refused("note", "-t", "b", "--as", "deadbeef", "x")

    def rewrite_logged(self, before, after):
        """Capture `before`, rewrite the transcript to `after`, capture again: every text logged, in order."""
        self.run_cli("new", "A")
        self.transcript.write_text("".join(before))
        self.hook()
        self.transcript.write_text("".join(after))
        self.hook()
        return re.findall(r"^(?:L|N)\d+$", self.log("a"), re.M)

    def test_capture_after_a_transcript_rewrite(self):
        line = lambda text, u=None, t="2026-01-01T00:00:00.000Z": json.dumps(
            {"type": "user", "sessionId": SID, **({"uuid": u} if u else {}), **({"timestamp": t} if t else {}),
             "message": {"content": text}}) + "\n"
        old = [line(f"L{i}", f"u{i}", f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}.000Z") for i in range(100)]
        new = [line(f"N{i}", f"n{i}", "2026-01-02T00:00:00.000Z") for i in range(45)]
        want = [f"L{i}" for i in range(100)] + [f"N{i}" for i in range(45)]
        # R1: rewritten to 60 lines (the last captured one at 59), then 45 new: 105 lines, past the offset
        self.assertEqual(self.rewrite_logged(old, old[:41] + old[81:] + new), want)
        # R2: the last captured line had no mark, and the rewrite dropped the last marked ones too
        self.tearDown(), self.setUp()
        bare = line("L10", None, None)
        self.assertEqual(self.rewrite_logged(old[:10] + [bare], old[:8] + new[:2]), [f"L{i}" for i in range(11)] + ["N0", "N1"])
        # R3: a changed first line does not undo a found mark
        self.tearDown(), self.setUp()
        self.assertEqual(self.rewrite_logged(old[:6], [line("summary", "s0")] + old[1:6] + new[:1]),
                         [f"L{i}" for i in range(6)] + ["N0"])
        # R4: a uuid written twice, and a time shared by many lines: placed by the run of stored marks
        self.tearDown(), self.setUp()
        self.assertEqual(self.rewrite_logged(old[:3], old[:3] + new[:2] + [old[2]]), ["L0", "L1", "L2", "N0", "N1"])
        self.tearDown(), self.setUp()
        same = [line(f"L{i}", None, "2026-01-03T00:00:00.000Z") for i in range(2, 5)]
        first = [line("L0", None, "2026-01-01T00:00:00.000Z"), line("L1", None, "2026-01-02T00:00:00.000Z")]
        tail = [line(f"N{i}", None, "2026-01-03T00:00:00.000Z") for i in range(3)]
        self.assertEqual(self.rewrite_logged(first + same, first[:1] + same + tail), [f"L{i}" for i in range(5)] + ["N0", "N1", "N2"])

    def test_masking_real_false_positives(self):
        for same in ("`MAX_TOKENS=512`", '"MAX_TOKENS=512"', "(MAX_TOKENS=512)", "[MAX_TOKENS=512]", "VITE_E2E_AUTH=1",
                     "`VITE_E2E_AUTH=1`", "first differing token: Pool", "{ token: token }", '{"sort_key": 3}',
                     "{ sort_key: 3 }", "set `api_key: none`"):
            self.assertEqual(thread.mask(same), same, same)
        R = "[redacted]"
        for raw, want in (("VITE_E2E_AUTH=123456", "VITE_E2E_AUTH=" + R), ("`DB_PASSWORD=hunter2`", "`DB_PASSWORD=" + R + "`"),
                          ("password: hunter", "password: " + R), ("secret: word", "secret: " + R),
                          ('token: "Pool"', 'token: "' + R + '"'), ("api_key: abc123x}", "api_key: " + R + "}"),
                          ('{"api_key": "x"}', '{"api_key": "' + R + '"}')):
            self.assertEqual(thread.mask(raw), want, raw)


if __name__ == "__main__":
    unittest.main()
