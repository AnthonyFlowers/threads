"""Scenario 24 (own): the `see them with thread show --last N` hint that `thread open` and
`thread close` print after recovering a session's tail, run as printed by the same caller, shows
the recovered entries; `--last` itself caps, clips and rejects bad numbers as documented."""
import re
import unittest

from .harness import World

HINT = re.compile(r"see them with `(thread show (?:-t \S+ )?--last \d+)`")
HEAD = re.compile(r"^\S+:\d+  === \S+ (\S+) (\S+)", re.M)  # tid:line  === time session type


class ShowLast(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.a = self.w.session("aaaaaaaa-e2e")
        self.a.start()
        self.a.thread("new", "tail")
        self.a.turn("first ask", "first reply", ("make", "built"))
        self.a.stop()

    def leave_tail(self, s, mark):
        """A last turn with no hook: user, tool_use, tool_result, assistant."""
        s.turn(f"{mark} ask", f"{mark} reply", (f"echo {mark}", f"{mark} out"))

    def hints(self, out, n=1):
        h = HINT.findall(out)
        self.assertEqual(len(h), n, out)
        return h

    def heads(self, out):
        return [(m[1], m[2]) for m in HEAD.finditer(out)]

    def assert_tail(self, out, sid, mark):
        self.assertEqual(self.heads(out)[:4], [(sid[:8], t) for t in ("user", "tool_use", "tool_result", "assistant")], out)
        for x in (f"{mark} ask", f"echo {mark}", f"{mark} out", f"{mark} reply"):
            self.assertIn(x, out)

    def test_open_hint_shows_the_recovered_entries(self):
        self.leave_tail(self.a, "LAST")
        b = self.w.session("bbbbbbbb-e2e")
        b.start()
        (h,) = self.hints(b.thread("open", "tail").out)
        self.assertEqual(h, "thread show --last 4")  # b's active thread now: no -t
        out = b.printed(h).out
        self.assertEqual(len(self.heads(out)), 4, out)
        self.assert_tail(out, self.a.sid, "LAST")

    def test_open_hint_with_no_session_id_names_the_thread(self):
        self.leave_tail(self.a, "LAST")
        (h,) = self.hints(self.w.thread("open", "tail").out)
        self.assertEqual(h, "thread show -t tail --last 4")
        self.assert_tail(self.w.printed(h).out, self.a.sid, "LAST")

    @unittest.expectedFailure  # defect: open binds after the hint, and that capture appends the caller's own lines after the recovered ones
    def test_open_hint_when_the_caller_is_already_bound(self):
        b = self.w.session("bbbbbbbb-e2e")
        b.start()
        b.thread("open", "tail")
        b.stop()
        self.leave_tail(self.a, "LAST")
        b.user("pick the tail work back up")  # b's own turn, not yet captured
        b.assistant({"type": "tool_use", "id": "toolu_open", "name": "Bash",
                     "input": {"command": "thread open tail"}})  # written before the command runs
        (h,) = self.hints(b.thread("open", "tail").out)
        self.assert_tail(b.printed(h).out, self.a.sid, "LAST")

    @unittest.expectedFailure  # defect: the first session's hint is printed before the second tail is appended, so its --last N then shows the second tail
    def test_open_two_tails_each_hint_shows_its_own(self):
        self.leave_tail(self.a, "AAA")
        c = self.w.session("cccccccc-e2e")
        c.start()
        c.thread("open", "tail")
        c.stop()
        self.leave_tail(c, "CCC")
        out = self.w.thread("open", "tail").out
        h1, h2 = self.hints(out, 2)
        self.assertEqual(h2, "thread show -t tail --last 8")  # the second covers both
        both = self.w.printed(h2).out
        self.assertIn("AAA reply", both)
        self.assertIn("CCC reply", both)
        self.assert_tail(self.w.printed(h1).out, self.a.sid, "AAA")

    def test_close_hint_covers_tail_checkpoint_and_close(self):
        self.leave_tail(self.a, "LAST")
        b = self.w.session("bbbbbbbb-e2e")
        b.start()
        b.thread("open", "tail")  # recovers here already; a second tail for the close
        b.stop()
        self.a.stop()  # a was resumed; a later tail again gets no hook
        self.leave_tail(self.a, "AGAIN")
        (h,) = self.hints(b.thread("close", stdin="Outcome: done\n").out)
        self.assertEqual(h, "thread show -t tail --last 6")  # closed: never b's active thread
        out = b.printed(h).out
        self.assert_tail(out, self.a.sid, "AGAIN")
        self.assertEqual([t for _, t in self.heads(out)[4:]], ["checkpoint", "event"], out)
        self.assertIn("closed", out.splitlines()[-1])

    def test_more_than_thirty_recovered_entries(self):
        for i in range(10):  # 10 x (user, tool_use, tool_result, assistant) = 40
            self.leave_tail(self.a, f"T{i:02d}")
        (h,) = self.hints(self.w.thread("open", "tail").out)
        self.assertEqual(h, "thread show -t tail --last 30")
        out = self.w.printed(h).out
        self.assertEqual(len(self.heads(out)), 30)
        self.assertNotIn("echo T02", out)
        self.assertTrue(out.splitlines()[1] == "T02 out", out[:200])  # the last 30 begin at T02's tool_result
        self.assertTrue(out.rstrip().endswith("T09 reply"), out[-200:])
        self.assertNotIn("at most", out)
        more = self.w.thread("show", "-t", "tail", "--last", "31").out
        self.assertEqual(len(self.heads(more)), 30)
        self.assertIn("[--last prints at most 30 entries]", more)

    def test_long_entries_are_clipped_and_each_clip_hint_prints_one_whole(self):
        big = " ".join(f"w{i}" for i in range(1500))  # about 9000 characters
        self.a.turn("BIG ask " + big, "BIG reply " + big, ("cat big", "BIG out " + big))
        (h,) = self.hints(self.w.thread("open", "tail").out)
        out = self.w.printed(h).out
        self.assertLess(len(out), 6000 + 1000)  # the page stays near CAP
        self.assertIn("command: cat big", out)  # the short tool_use entry stays whole
        self.assertIn("[3 of 4 entries clipped", out)
        clips = re.findall(r"\[clipped; (thread show -t tail \d+)\]", out)
        self.assertEqual(len(clips), 3, out)
        for c in clips:
            self.assertTrue(self.w.printed(c).out.rstrip().endswith("w1499"), c)

    def test_short_entries_are_whole_when_one_is_long(self):
        big = " ".join(f"w{i}" for i in range(3000))
        self.a.turn("short ask", "short reply", ("cat big", "BIG out " + big))
        self.a.stop()
        out = self.w.thread("show", "-t", "tail", "--last", "4").out
        self.assertIn("short ask", out)
        self.assertIn("short reply", out)
        self.assertIn("[1 of 4 entries clipped", out)

    def test_bad_numbers(self):
        for bad in ("0", "-1", "x", "2.5", ""):
            r = self.w.thread("show", "-t", "tail", "--last", bad, check=False)
            self.assertNotEqual(r.code, 0, bad)
            self.assertIn("--last takes a number of entries, 1 or more", r.err + r.out, bad)
        r = self.w.thread("show", "-t", "tail", "--last", "2", "5", check=False)
        self.assertNotEqual(r.code, 0)
        self.assertIn("one of the two", r.err + r.out)
        r = self.a.thread("show", "--last", "2")  # the active thread, no -t
        self.assertEqual(len(self.heads(r.out)), 2, r.out)
        self.assertIn("first reply", r.out)


if __name__ == "__main__":
    unittest.main()
