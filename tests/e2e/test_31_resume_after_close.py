"""Scenario 31 (own): a session ends, another session closes (and maybe reopens) its thread, then
the first session is resumed (`claude --resume`, SessionStart source "resume"). Still bound: the
hint says so and nothing is captured twice. Closed elsewhere: nothing more is captured, the next
`thread` command says why once (LIMITS.md), and `thread open` binds again from that point."""
import unittest

from .harness import World


class ResumeAfterClose(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.a = self.w.session("aaaaaaaa-e2e")
        self.a.start()
        self.a.thread("new", "work")
        self.a.turn("first ask", "first reply", ("make", "built"))
        self.a.stop()
        self.a.hook("SessionEnd")
        self.b = self.w.session("bbbbbbbb-e2e")
        self.b.start()

    def close_elsewhere(self, reopen=False):
        self.b.thread("close", "-t", "work", stdin="Outcome: done\n")
        if reopen:
            self.b.thread("reopen", "work")
            self.b.thread("detach")

    def resumed_turn(self):
        self.a.turn("RESUMED ask", "RESUMED reply")
        self.a.stop()

    def test_still_bound_resume_captures_once(self):
        self.assertIn("This session is captured", self.a.start("resume").out)
        self.resumed_turn()
        log = self.w.log("work")
        self.assertEqual(log.count("first reply"), 1)
        self.assertEqual(log.count("RESUMED reply"), 1)

    def test_closed_elsewhere_the_resume_hint_says_so(self):
        self.close_elsewhere()
        out = self.a.start("resume").out
        self.assertIn("Thread work was closed or removed by another session", out)  # LIMITS.md
        self.assertNotIn("This session is captured", out)

    def test_closed_elsewhere_while_running_the_compaction_says_so(self):
        self.a.start("resume")
        self.close_elsewhere()
        self.a.turn("more ask", "more reply")
        self.a.hook("PreCompact")
        self.a.compaction("summary of the conversation: thread work is active")
        out = self.a.start("compact").out
        self.assertIn("Thread work was closed or removed by another session", out)
        self.assertNotIn("Active thread: work (", out)

    def test_closed_elsewhere_nothing_more_is_captured(self):
        self.close_elsewhere()
        self.a.start("resume")
        self.resumed_turn()
        self.assertNotIn("RESUMED", self.w.log("work"))
        r = self.a.thread("note", stdin="n\n", check=False)
        self.assertEqual(r.code, 1)
        self.assertIn("thread work was closed or removed by another session", r.err)
        self.assertIn("`thread reopen work`", r.err)
        r = self.a.thread("note", stdin="n\n", check=False)  # said once; then plain
        self.assertIn("no active thread", r.err)
        self.assertNotIn("closed or removed", r.err)
        self.assertEqual(self.w.errors(), "")

    def test_closed_and_reopened_elsewhere_open_binds_again(self):
        self.close_elsewhere(reopen=True)
        out = self.a.start("resume").out
        self.assertIn("Open threads for this folder: work. None is active", out)
        self.assertNotIn("This session is captured", out)
        self.resumed_turn()
        self.assertNotIn("RESUMED", self.w.log("work"))  # LIMITS: after the close, not stored
        self.assertIn("closed or removed", self.a.thread("note", stdin="n\n", check=False).err)
        self.a.thread("open", "work")
        self.a.turn("BOUND AGAIN ask", "BOUND AGAIN reply")
        self.a.stop()
        log = self.w.log("work")
        self.assertEqual(log.count("BOUND AGAIN reply"), 1)
        self.assertNotIn("RESUMED", log)
        self.assertEqual(log.count("first reply"), 1)


if __name__ == "__main__":
    unittest.main()
