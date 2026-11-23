"""Scenario 2: two sessions on one thread with interleaved turns."""
import unittest

from .harness import World


def said(w, tid, sid):
    return [e[4] for e in w.entries(tid) if e[2] == sid[:8] and e[3] in ("user", "assistant")]


class TwoSessions(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.a, self.b = self.w.session("e2e-aaaaaaaa-1"), self.w.session("e2e-bbbbbbbb-2")
        self.a.start()
        self.a.thread("new", "shared", "work")
        self.b.start()
        self.assertIn("Open threads for this folder: shared-work", self.b.start("resume").out)
        self.b.thread("open", "shared")

    def expected(self, s, n):
        return [x for i in range(1, n + 1) for x in (f"{s} ask {i}", f"{s} reply {i}")]

    def test_turns_alternate_with_a_stop_each(self):
        for i in range(1, 4):
            for name, s in (("A", self.a), ("B", self.b)):
                s.turn(f"{name} ask {i}", f"{name} reply {i}", (f"echo {name}{i}", f"{name}{i}"))
                s.stop()
        self.assertEqual(said(self.w, "shared-work", self.a.sid), self.expected("A", 3))
        self.assertEqual(said(self.w, "shared-work", self.b.sid), self.expected("B", 3))
        # with a Stop after every turn, the log is in time order across sessions too
        times = [e[1] for e in self.w.entries("shared-work") if e[3] != "event"]
        self.assertEqual(times, sorted(times))

    def test_stops_out_of_order(self):
        # both sessions write turns before either hook runs; B's hook runs first
        for i in range(1, 3):
            self.a.turn(f"A ask {i}", f"A reply {i}")
            self.b.turn(f"B ask {i}", f"B reply {i}")
        self.b.stop()
        self.a.stop()
        self.a.turn("A ask 3", "A reply 3")
        self.a.stop()
        self.assertEqual(said(self.w, "shared-work", self.a.sid), self.expected("A", 3))
        self.assertEqual(said(self.w, "shared-work", self.b.sid), self.expected("B", 2))
        log = self.w.log("shared-work")
        for x in self.expected("A", 3) + self.expected("B", 2):
            self.assertEqual(log.count(x), 1, x)

    def test_notes_of_both_sessions_and_open_counts(self):
        self.a.turn("A ask 1", "A reply 1")
        self.a.thread("note", stdin="A decided X\n")  # captures A's turn first
        self.b.turn("B ask 1", "B reply 1")
        self.b.thread("note", stdin="B found Y\n")
        out = self.w.thread("open", "shared").out  # no session id: shows, binds nothing
        self.assertIn("6 entries since the last checkpoint (2 user, 2 assistant, 2 note)", out)
        self.assertLess(out.index("A decided X"), out.index("B found Y"))


if __name__ == "__main__":
    unittest.main()
