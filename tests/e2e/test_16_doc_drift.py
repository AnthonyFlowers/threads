"""Scenario 16: documentation drift. Every `thread ...` command and flag quoted in skill/thread/SKILL.md,
README.md and docs/LIMITS.md parses with the real thread.py, and each quoted output message is
printed in the situation the docs give for it.

Found 2026-11-23 (no command, flag or quoted message is wrong; one gap):
- SKILL.md Rules says text-less note/checkpoint/close fail with `empty text` "or after a 5-second
  wait"; with a terminal as stdin they fail at once with `no text: pass it as arguments or on stdin`
  (test_text_from_a_terminal records it)."""
import os
import re
import shlex
import subprocess
import sys
import time
import unittest
from unittest import mock

from .harness import REPO, THREAD, World

sys.path.insert(0, str(REPO))
import thread  # noqa: E402

DOCS = {name: (REPO / name).read_text(encoding="utf-8")
        for name in ("skill/thread/SKILL.md", "README.md", "docs/LIMITS.md")}
NOT_IN_V1 = {"delete", "rename"}  # named in the "Not in v1" table of docs/LIMITS.md
# flags in the docs that are not thread.py's: companion scripts, Claude Code, examples of secrets
OTHER_FLAGS = {"--back", "--project", "--repo", "--fork-session", "--password", "-p", "--help"}


def documented_commands():
    """(doc, command) for every `thread ...` code span and code-block line."""
    found = []
    for name, text in DOCS.items():
        spans = re.findall(r"`([^`\n]+)`", text)
        blocks = [l.strip() for b in re.findall(r"```[a-z]*\n(.*?)```", text, re.S) for l in b.splitlines()]
        found += [(name, c) for c in spans + blocks if re.match(r"thread\s", c)]
    return sorted(set(found))


def argv_of(cmd):
    """A documented command made runnable: placeholders filled, [--opt X] taken, heredoc dropped."""
    x = cmd.replace("\\|", "|").replace("<<'EOF'", "").split(" | ")[0]  # `thread open x | head`: the pipe is the shell's
    x = re.sub(r"<([^>]*)>", lambda m: m[1].split("|")[0].replace(" ", "-") or "x", x)
    x = re.sub(r"\[(--\w+)(?: (\w+))?\]", lambda m: m[1] + (" " + m[2] if m[2] else ""), x)
    argv = shlex.split(x)[1:]
    need = {"note": "x", "checkpoint": "x", "close": "x", "grep": "x", "new": "x",
            "open": "x", "reopen": "x", "export": "x", "show": "1"}
    positional = [a for a in argv[1:] if not a.startswith("-")] + (argv[argv.index("--") + 1:] if "--" in argv else [])
    if argv[0] in need and not positional and argv[-1:] != ["--help"] and "-t" not in argv:
        argv.append(need[argv[0]])
    return argv


def parse(argv):
    """The command function thread.main would call for argv, and its arguments; nothing runs."""
    calls = []
    fake = {n: (lambda n: lambda a: calls.append((n, vars(a))))(n) for n in dir(thread) if n.startswith("cmd_")}
    with mock.patch.multiple(thread, **fake), mock.patch("sys.stdout"), mock.patch("sys.stderr"):
        try:
            thread.main(argv)
        except SystemExit as e:
            return ("exit", e.code)
    return calls[0]


class Commands(unittest.TestCase):
    def test_every_documented_command_parses(self):
        cmds = documented_commands()
        self.assertGreater(len(cmds), 50)
        for doc, cmd in cmds:
            argv = argv_of(cmd)
            with self.subTest(doc=doc, cmd=cmd):
                if argv[0] in NOT_IN_V1:
                    self.assertEqual(parse(argv), ("exit", 2))
                    continue
                r = parse(argv)
                self.assertEqual(r, ("exit", 0)) if "--help" in argv else self.assertEqual(r[0], "cmd_" + argv[0])

    def test_documented_details_of_parsing(self):
        self.assertEqual(parse(["note", "--", "--max", "was", "wrong"])[1]["text"], ["--", "--max", "was", "wrong"])
        self.assertEqual(parse(["grep", "--count", "--", "--max"])[1]["pattern"], "--max")
        self.assertEqual(parse(["close", "-t", "x"])[1]["thread"], "x")  # -t directly after the name

    def test_every_documented_flag_exists(self):
        src = THREAD.read_text(encoding="utf-8")
        flags = {f for text in DOCS.values() for f in re.findall(r"`(-{1,2}[a-z][\w-]*)(?:[ =][^`]*)?`", text)}
        flags |= {f for _, c in documented_commands() for f in re.findall(r"(?<!\S)(-{1,2}[a-z][\w-]*)", c.split(" -- ")[0])}  # after `--` it is a pattern
        unknown = {f for f in flags - OTHER_FLAGS if f'"{f}"' not in src}
        self.assertEqual(unknown, set())


class Messages(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.a = self.w.session("aaaaaaaa-e2e")
        self.a.start()

    def fails(self, r, text):
        self.assertNotEqual(r.code, 0, r)
        self.assertIn(text, r.err)

    def test_new_open_list_note_checkpoint(self):
        w, a = self.w, self.a
        a.turn("before any thread", "reply")
        # SKILL "Starting": `thread new` says how many lines of the session it captured
        self.assertRegex(a.thread("new", "doc", "drift", "--kind", "feature").out, r"\b\d+ earlier transcript lines of this session were captured")
        # SKILL Rules: outside a session id
        self.assertIn("no Claude Code session id: nothing bound", w.thread("new", "other").out)
        # SKILL: `*` marks the active thread; README: a last line says the dates are UTC
        out = a.thread("list").out
        self.assertRegex(out, r"(?m)^\* +doc-drift +feature +open +\d{4}-\d\d-\d\d \d\d:\d\d +doc drift$", out)
        self.assertNotIn("*", w.thread("list").out.replace("(dates", ""))
        self.assertIn("(dates: last log activity, UTC)", out)
        # SKILL Resuming: the count of entries after the last checkpoint, by entry type
        a.thread("checkpoint", stdin="## Goal\nx\n")
        self.assertIn("0 entries since the last checkpoint: the summary is current.", a.thread("open", "doc").out)
        a.thread("note", stdin="n1\n")
        out = a.thread("note", stdin="n2\n").out
        self.assertIn("(2 entries since the last checkpoint: 2 note)", out)  # README: note prints the count
        a.bash("ls", "x" * 700)
        a.stop()
        out = a.thread("open", "doc").out
        self.assertRegex(out, r"-- \d+ entries since the last checkpoint \((\d+ \w+, )*\d+ \w+\); notes and latest messages: --")
        # README checkpoint: warns above 6000 characters
        self.assertIn("only the first 6000 are re-injected", a.thread("checkpoint", stdin="S" * 6001).out
                      + a.thread("checkpoint", stdin="S" * 6001).err)
        # README troubleshooting: errors.log is named by `thread list`
        (w.home / "errors.log").write_text("boom\n", encoding="utf-8")
        self.assertIn("hook errors are recorded in", a.thread("list").out)

    def test_text_input(self):
        a = self.a
        a.thread("new", "t")
        self.fails(a.thread("note", stdin="  \n", check=False), "empty text")  # SKILL Rules
        # SKILL Rules: "or after a 5-second wait" when no text arrives on an open stdin
        t = time.time()
        p = subprocess.Popen([sys.executable, str(THREAD), "note"], stdin=subprocess.PIPE, stderr=subprocess.PIPE,
                             stdout=subprocess.PIPE, env=self.w.env(a.sid), cwd=str(self.w.cwd))
        err = p.stderr.read()  # stdin stays open: thread.py must give up on its own
        p.stdin.close()
        p.wait(timeout=30)
        p.stdout.close()
        p.stderr.close()
        self.assertNotEqual(p.returncode, 0)
        self.assertGreaterEqual(time.time() - t, 4.5)
        self.assertIn(b"within 5 s", err)

    @unittest.skipIf(sys.platform == "win32", "needs a pty")
    def test_text_from_a_terminal(self):
        # not in SKILL.md, which names only `empty text` and the 5-second wait: a terminal fails at once
        import pty
        self.a.thread("new", "t")
        master, slave = pty.openpty()
        self.addCleanup(lambda: [os.close(fd) for fd in (master, slave)])
        r = subprocess.run([sys.executable, str(THREAD), "note"], stdin=slave, capture_output=True,
                           env=self.w.env(self.a.sid), cwd=str(self.w.cwd), timeout=30)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(b"no text: pass it as arguments or on stdin", r.stderr)

    def test_ids_and_kinds(self):
        w = self.w
        # README `thread new`: the id is the title in lower case, at most 50 characters
        out = w.thread("new", "Aaaa Bbbb Cccc Dddd Eeee Ffff Gggg Hhhh Iiii Jjjj Kkkk", "--kind", "Bug").out
        tid = re.search(r"created thread (\S+)", out)[1]
        self.assertEqual(tid, tid.lower())
        self.assertLessEqual(len(tid), 50)
        w.thread("new", "x y", "--kind", "bug")
        # README: the kind is stored in lower case (`--kind Bug` is `bug`); `list --kind` ignores case
        for k in ("bug", "Bug", "BUG"):
            self.assertIn(f"  {tid}  bug  open", w.thread("list", "--kind", k).out, k)

    def test_closed_elsewhere_then_no_active_thread(self):
        a = self.a
        a.thread("new", "gone")
        self.w.session().thread("close", "-t", "gone", stdin="Outcome: done\n")
        self.fails(a.thread("note", stdin="x\n", check=False), "was closed or removed by another session")
        self.fails(a.thread("note", stdin="x\n", check=False), "no active thread")  # SKILL: once, then this

    def test_closed_thread_rules(self):
        a = self.a
        a.thread("new", "shut")
        a.thread("close", stdin="Outcome: done\n")
        # README: checkpoint and close refuse a closed thread; note -t still adds; reopen fails on open
        for cmd in ("checkpoint", "close"):
            self.assertNotEqual(a.thread(cmd, "-t", "shut", stdin="x\n", check=False).code, 0, cmd)
        a.thread("note", "-t", "shut", stdin="late\n")
        self.assertIn("late", self.w.log("shut"))
        # SKILL: a closed thread is shown read-only and is not bound
        a.thread("open", "shut")
        self.assertIsNone(a.state()["thread"])
        a.thread("reopen", "shut")
        self.assertNotEqual(a.thread("reopen", "shut", check=False).code, 0)

    def test_recovered_line_as_quoted(self):
        a = self.a
        a.thread("new", "tail")
        a.turn("uncaptured ask", "uncaptured reply")  # no Stop: the session ends without a capture
        quoted = ("recovered N transcript lines from session <id> that ended without a capture (or is still "
                  "running); they are log lines A-B, after later entries: see them with "
                  "`thread show --from A K`")  # README `thread open`
        out = self.w.session().thread("open", "tail").out
        m = re.search(r"log lines (\d+)-(\d+)", out)
        self.assertTrue(m, out)
        self.assertIn(quoted.replace("N", "2").replace("<id>", "aaaaaaaa").replace("A-B", f"{m[1]}-{m[2]}")
                      .replace("A K", f"{m[1]} 2"), out)

    def test_grep_output(self):
        a = self.a
        a.thread("new", "g")
        for i in range(20):
            a.bash(f"echo hit{i}", f"hit{i} out")
        a.thread("note", stdin="hit note\n")
        a.stop()
        out = a.thread("grep", "hit").out
        self.assertRegex(out, r"next page: --offset 10\]")  # SKILL: the `--offset N` hint in the footer
        self.assertRegex(out, r"^g:\d+  === ", out)  # header thread:line
        self.assertRegex(out, r"tool_result .*<- ")  # a tool result's header ends with <- and the call
        self.assertIn("\n--\n", out)  # entries are separated by --
        self.assertIn("[matches 1-30 of 41; next page: --offset 30]", a.thread("grep", "hit", "--max", "99").out)
        count = a.thread("grep", "--count", "hit").out  # SKILL: `--max` up to 30
        self.assertRegex(count, r"^41\b")
        self.assertRegex(count, r"tool_use|tool_result")  # by entry type when there is more than one
        self.w.session().thread("new", "h")
        self.assertRegex(a.thread("grep", "--all", "--count", "hit").out, r"\bg\b")  # per thread with --all

    def test_show_and_hook(self):
        a = self.a
        a.thread("new", "s")
        n = len(self.w.log("s").splitlines())
        self.fails(a.thread("show", str(n + 5), check=False), f"no line {n + 5} in the log of s")
        r = a.thread("show", "s", check=False)  # README: on a thread id, names open and export
        self.fails(r, "`thread open <id>`")
        self.assertIn("`thread export <id>`", r.err)
        # README install check step 6: `echo '{}' | thread hook` exits 0
        self.assertEqual(self.w.run([sys.executable, str(THREAD), "hook"], stdin="{}").code, 0)


if __name__ == "__main__":
    unittest.main()
