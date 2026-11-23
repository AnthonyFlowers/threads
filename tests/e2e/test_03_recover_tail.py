"""Scenario 3: a session's last turn gets no hook; a later `thread open` recovers it once."""
import re
import unittest

from .harness import World

RECOVERED = re.compile(r"recovered (\d+) transcript lines from session (\S+) that ended without a capture")


class RecoverTail(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.a = self.w.session("aaaaaaaa-e2e")
        self.a.start()
        self.a.thread("new", "tail", "work")
        self.a.turn("first ask", "first reply", ("make", "built"))
        self.a.stop()
        # the last turn: interrupted, then the session is archived; no Stop, no SessionEnd
        self.a.turn("last ask", "last reply", ("git commit -m 'last'", "[main abc123] last"))

    def assert_once(self, tid):
        log = self.w.log(tid)
        for x in ("first ask", "last ask", "last reply", "git commit -m 'last'", "[main abc123] last"):
            self.assertEqual(log.count(x), 1, x)

    def test_open_recovers_the_tail_once(self):
        b = self.w.session("bbbbbbbb-e2e")
        b.start()
        out = b.thread("open", "tail").out
        m = RECOVERED.search(out)
        self.assertTrue(m, out)
        self.assertEqual((m[1], m[2]), ("4", "aaaaaaaa"))  # user, tool_use, tool_result, reply
        self.assertIn("last reply", out)  # shown among the latest messages
        self.assert_once("tail-work")
        tail = [e for e in self.w.entries("tail-work") if e[2] == "aaaaaaaa"][-4:]
        self.assertEqual([e[3] for e in tail], ["user", "tool_use", "tool_result", "assistant"])
        self.assertNotIn("recovered", b.thread("open", "tail").out)  # the same session again
        c = self.w.session("cccccccc-e2e")
        self.assertNotIn("recovered", c.thread("open", "tail").out)  # and a third one
        self.assertNotIn("recovered", self.w.thread("open", "tail").out)  # and one with no session id
        self.assert_once("tail-work")

    def test_open_with_no_session_id_recovers_too(self):
        self.assertTrue(RECOVERED.search(self.w.thread("open", "tail").out))
        self.assertNotIn("recovered", self.w.session().thread("open", "tail").out)
        self.assert_once("tail-work")

    def test_a_later_hook_of_the_first_session_adds_nothing(self):
        self.w.session().thread("open", "tail")
        self.a.stop()  # the session was resumed after all
        self.a.hook("SessionEnd")
        self.assert_once("tail-work")


if __name__ == "__main__":
    unittest.main()
