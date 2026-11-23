"""Scenario 8: odd input. Hooks stay quiet and exit 0, and nothing that was readable is lost."""
import json
import unittest

from .harness import World, hook_argv

EVENTS = ("SessionStart", "Stop", "PreCompact", "StopFailure", "SessionEnd")


class OddInput(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.s = self.w.session("dddddddd-e2e")
        self.s.thread("new", "odd")

    def kinds(self):
        return [e[3] for e in self.w.entries("odd") if e[3] != "event"]

    def test_empty_transcript(self):
        for ev in EVENTS:
            self.s.hook(ev)
        self.assertEqual(self.kinds(), [])
        self.assertEqual(self.s.state()["offset"], 0)
        self.assertIn("(no checkpoint yet)", self.s.thread("open", "odd").out)
        self.assertEqual(self.w.errors(), "")

    def test_truncated_last_line_is_taken_once_complete(self):
        self.s.user("whole line")
        line = json.dumps(self.s._line("assistant", {"role": "assistant", "content": [
            {"type": "text", "text": "the cut reply"}]}))
        self.s.write(raw=line[:30].encode())
        self.s.hook("Stop")  # the hook alone: Claude Code is still writing the line
        self.assertEqual(self.kinds(), ["user"])
        self.s.write(raw=(line[30:] + "\n").encode())
        self.s.stop()
        self.assertEqual(self.kinds(), ["user", "assistant"])
        self.assertEqual(self.w.log("odd").count("the cut reply"), 1)

    def test_a_broken_line_inside_the_file_is_skipped_with_an_event(self):
        self.s.user("before")
        self.s.write(raw=b'{"type": "user", "message": {"content": "half\n')  # a crash cut it
        self.s.user("after")
        self.s.stop()
        self.assertEqual(self.kinds(), ["user", "user"])
        self.assertRegex(self.w.log("odd"), r"capture skipped transcript line 3: JSONDecodeError")
        self.assertEqual(self.w.errors(), "")

    def test_non_utf8_bytes(self):
        good = json.dumps(self.s._line("user", {"role": "user", "content": "café ok"}))
        bad = good.replace("café ok", "caf\\u00e9 ok").encode().replace(b"ok", b"\xff\xfe ok")
        self.s.write(raw=bad + b"\n")
        self.s.write(raw=b"\xc3\x28 not json at all\n")
        lone = json.dumps(self.s._line("user", {"role": "user", "content": "lone \ud800 surrogate"}))
        self.s.write(raw=lone.encode() + b"\n")  # ensure_ascii: the file holds the escape `\\ud800`
        self.s.user("still fine")
        self.s.stop()
        log = self.w.log("odd")
        self.assertIn("café �� ok", log)  # the bad bytes are replaced, the line is kept
        self.assertIn("lone ? surrogate", log)
        self.assertIn("still fine", log)
        self.assertIn("capture skipped transcript line 2", log)
        out = self.s.thread("grep", "caf").out
        self.assertIn("café", out)
        self.assertIn("still fine", self.s.thread("open", "odd").out)
        self.assertEqual(self.w.errors(), "")

    def test_transcript_deleted_between_two_captures(self):
        self.s.turn("first", "one")
        self.s.stop()
        self.s.transcript.unlink()
        self.s.stop()  # no file: nothing to read, no error
        self.s.hook("SessionEnd")
        self.assertEqual(self.w.errors(), "")
        other = self.w.session()
        self.assertNotIn("recovered", other.thread("open", "odd").out)
        # Claude Code writes a new, shorter file under the same name: it is read from its start
        self.s.transcript.touch()
        self.s.turn("second", "two")
        self.s.stop()
        self.assertEqual([e[4] for e in self.w.entries("odd") if e[3] in ("user", "assistant")],
                         ["first", "one", "second", "two"])

    def test_meta_json_missing(self):
        self.s.turn("before", "one")
        self.s.stop()
        (self.w.home / "odd" / "meta.json").unlink()
        self.s.turn("after removal", "two")
        for ev in EVENTS:
            r = self.s.hook(ev)
            self.assertEqual(r.err, "")
        self.assertNotIn("after removal", self.w.log("odd"))  # the thread is gone: not captured
        self.assertIsNone(self.s.state()["thread"])
        r = self.s.thread("note", stdin="x\n", check=False)
        self.assertEqual(r.code, 1)
        self.assertEqual(self.s.thread("list").out.strip(), "(no threads)")
        r = self.w.thread("open", "odd", check=False)
        self.assertEqual((r.code, r.err.strip()), (1, "thread: no thread 'odd'"))
        self.assertIn("0 open, 0 closed", self.w.script("digest").out)
        self.assertEqual(self.w.errors(), "")

    def test_told_of_the_removal_without_a_hook_in_between(self):
        (self.w.home / "odd" / "meta.json").unlink()
        r = self.s.thread("note", stdin="x\n", check=False)
        self.assertIn("was closed or removed by another session", r.err)

    @unittest.expectedFailure  # defect: a hook's capture clears the binding, so the next command only says "no active thread"
    def test_told_of_the_removal_after_a_hook(self):
        # LIMITS.md: "detached at its next capture (its next `thread` command says so)"; in a real
        # session a Stop hook nearly always runs first
        for cause in ("removed", "closed"):
            s = self.w.session()
            s.thread("new", cause)
            if cause == "removed":
                (self.w.home / cause / "meta.json").unlink()
            else:
                self.w.session().thread("close", "-t", cause, stdin="Outcome: done\n")
            s.stop()
            r = s.thread("note", stdin="x\n", check=False)
            self.assertIn("was closed or removed by another session", r.err, cause)

    def test_meta_json_damaged(self):
        self.s.turn("before", "one")
        self.s.stop()
        (self.w.home / "odd" / "meta.json").write_text("{not json")
        self.s.turn("after damage", "two")
        for ev in EVENTS:
            self.s.hook(ev)
        self.assertNotIn("after damage", self.w.log("odd"))
        r = self.w.thread("open", "odd", check=False)
        self.assertEqual(r.code, 1)
        self.assertIn("repair or remove the file under", r.err)
        self.assertNotIn("Traceback", r.err)
        self.assertIn("UNREADABLE", self.w.script("digest").out)
        self.assertIn("asked:\n     - before", self.w.script("catchup", "odd").out)  # reads the log only
        self.assertEqual(self.w.errors(), "")

    def test_hook_with_odd_stdin(self):
        for raw in ("", "not json", "[]", '{"session_id": "../../etc"}', '{"session_id": 5}', "﻿{}"):
            r = self.w.run(self.s_hook_argv(), self.s.sid, raw)
            self.assertEqual(r.code, 0, raw)
            self.assertEqual(r.out, "", raw)
        self.assertFalse((self.w.home / ".." / "etc.json").exists())

    def s_hook_argv(self):
        from .harness import hook_argv
        return hook_argv("Stop")


if __name__ == "__main__":
    unittest.main()
