"""Scenario 45 (own): two Claude Code sessions in one project folder, A bound to a thread, B not. B's
start hint names the thread but binds nothing; B's turns, its compaction and its read commands write
nothing into A's thread, and the commands that need an active thread fail in B instead of falling back
to the folder's open thread. A goes on being captured, once."""
import unittest

from .harness import World


class TwoSessionsOneFolder(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.a = self.w.session("aaaaaaaa-e2e")
        self.b = self.w.session("bbbbbbbb-e2e")
        self.a.start()
        self.a.thread("new", "shared")
        self.a.turn("A first ask", "A first reply")
        self.a.stop()

    def sessions_in_log(self):
        return {e[2] for e in self.w.entries("shared")}

    def test_unbound_session_writes_nothing(self):
        hint = self.b.start().out
        self.assertIn("Open threads for this folder: shared", hint)
        self.assertIn("None is active", hint)
        before = self.w.log("shared")

        self.b.turn("B private ask", "B private reply", ("ls", "B tool output"))
        self.b.stop()
        self.b.compaction("B compaction summary")
        self.assertNotIn("Active thread", self.b.start("compact").out)
        self.b.turn("B after compaction", "B second reply")
        self.b.stop()
        self.b.thread("list")
        self.assertIn("A first reply", self.b.thread("grep", "-t", "shared", "first reply").out)
        self.b.thread("show", "-t", "shared", "--from", "1", "3")
        self.b.thread("export", "shared")
        for args in (("note",), ("checkpoint",)):
            r = self.b.thread(*args, stdin="B wrote this\n", check=False)
            self.assertNotEqual(r.code, 0, (args, r))
            self.assertIn("no active thread", r.err)
        self.b.end_turn()
        self.b.hook("SessionEnd")

        self.assertEqual(self.w.log("shared"), before)  # not one byte from B
        st = self.b.state()
        self.assertTrue(st is None or st.get("thread") is None, st)

        self.a.turn("A second ask", "A second reply")
        self.a.stop()
        log = self.w.log("shared")
        self.assertEqual(log.count("A second reply"), 1)
        for b_text in ("B private", "B tool output", "B compaction", "B after", "B second", "B wrote"):
            self.assertNotIn(b_text, log)
        self.assertEqual(self.sessions_in_log(), {"aaaaaaaa"})
        self.assertEqual(self.w.errors(), "")


if __name__ == "__main__":
    unittest.main()
