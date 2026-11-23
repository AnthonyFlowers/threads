"""Scenario 42 (own): one transcript line of 2 MB (a huge tool result; Claude Code usually stores only a
preview, LIMITS.md). It is captured quickly and stored uncut; grep, open and `show --from` print it
clipped near their page size, and `thread show <line>`, as its hint says, prints it whole."""
import re
import time
import unittest

from .harness import World

BIG = "HEAD-" + "x" * 2_000_000 + "-TAIL"


class HugeLine(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.s = self.w.session("aaaaaaaa-e2e")
        self.s.start()
        self.s.thread("new", "big")
        self.s.turn("ask", "reply", ("cat huge.log", BIG))
        t = time.time()
        self.s.stop()
        self.assertLess(time.time() - t, 10)

    def test_stored_uncut_and_printed_clipped(self):
        self.assertIn(BIG, self.w.log("big"))
        grep = self.s.thread("grep", "TAIL").out
        self.assertLess(len(grep), 2000)
        hint = re.search(r"\[clipped; (thread show \d+)\]", grep)[1]
        self.assertLess(len(self.s.thread("open", "big").out), 12000)
        n = int(hint.split()[-1])
        page = self.s.printed(f"thread show --from {n - 1} 1").out
        self.assertLess(len(page), 8000)
        whole = self.s.printed(hint).out
        self.assertIn(BIG, whole)
        self.assertEqual(self.w.errors(), "")


if __name__ == "__main__":
    unittest.main()
