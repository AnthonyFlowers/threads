"""Scenario 11 (own): a forked session starts with a copy of its parent's lines; none of them is logged twice."""
import unittest
from datetime import datetime, timedelta, timezone

from .harness import World


class Fork(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.p = self.w.session("aaaaaaaa-e2e")
        self.p.start()
        self.p.thread("new", "fork", "work")
        self.p.turn("parent ask", "parent reply", ("make", "parent built"))
        self.p.stop()
        # the fork's file: the parent's lines under the fork's id, with their old timestamps
        self.f = self.w.session("ffffffff-e2e")
        self.f.write(raw=self.p.transcript.read_bytes().replace(self.p.sid.encode(), self.f.sid.encode()))
        self.f.parent = self.p.parent
        self.assertIn("None is active", self.f.start("fork").out)
        self.assertIsNone(self.f.state()["thread"])
        # lines written after the fork carry the real time, later than the hook's mark
        self.w._clock = datetime.now(timezone.utc) + timedelta(seconds=5)

    def count(self, tid, text):
        return self.w.log(tid).count(text)

    def test_fork_opens_the_parents_thread(self):
        self.f.thread("open", "fork-work")
        self.f.turn("fork ask", "fork reply", ("make test", "fork tested"))
        self.f.stop()
        self.p.turn("parent again", "parent again reply")
        self.p.stop()
        self.f.hook("SessionEnd")
        for x in ("parent ask", "parent built", "fork ask", "fork tested", "fork reply", "parent again reply"):
            self.assertEqual(self.count("fork-work", x), 1, x)
        sessions = {e[2] for e in self.w.entries("fork-work") if e[3] in ("user", "assistant")}
        self.assertEqual(sessions, {"aaaaaaaa", "ffffffff"})

    def test_thread_new_in_a_fork_backfills_only_the_forks_own_lines(self):
        self.f.turn("fork before new", "answered pre-new")
        self.f.thread("new", "branch", "idea")
        self.f.stop()
        for x in ("fork before new", "answered pre-new"):
            self.assertEqual(self.count("branch-idea", x), 1, x)
        for x in ("parent ask", "parent built", "parent reply"):
            self.assertEqual(self.count("branch-idea", x), 0, x)
            self.assertEqual(self.count("fork-work", x), 1, x)  # the parent's thread is untouched
        self.assertNotIn("ffffffff", {e[2] for e in self.w.entries("fork-work")})

    def test_unbound_fork_adds_nothing_anywhere(self):
        self.f.turn("fork alone", "fork alone reply")
        self.f.stop()
        self.f.hook("SessionEnd")
        self.assertEqual(self.count("fork-work", "fork alone"), 0)
        self.assertEqual(self.count("fork-work", "parent ask"), 1)


if __name__ == "__main__":
    unittest.main()
