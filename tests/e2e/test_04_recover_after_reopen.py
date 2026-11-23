"""Scenario 4: as scenario 3, but the thread is closed and reopened before the tail is recovered."""
import unittest

from . import test_03_recover_tail as s3  # a module import, so unittest does not run its class twice


class RecoverAfterReopen(s3.RecoverTail):
    # the setUp and assert_once of scenario 3; its own tests are not run again here
    test_open_recovers_the_tail_once = test_open_with_no_session_id_recovers_too = None
    test_a_later_hook_of_the_first_session_adds_nothing = None

    def test_close_and_reopen_in_between(self):
        # scenario 4: LIMITS.md says nothing is recovered once the thread was closed in between
        b = self.w.session("bbbbbbbb-e2e")
        b.thread("close", "-t", "tail", stdin="Outcome: done\n")
        out = b.thread("reopen", "tail").out
        self.assertNotIn("recovered", out)
        out = b.thread("open", "tail").out
        self.assertIsNone(s3.RECOVERED.search(out), out)
        self.assertNotIn("last ask", self.w.log("tail-work"))  # lost, as documented
        self.assertIn("first ask", self.w.log("tail-work"))
        # the first session is detached, so its own later hook does not bring the turn back either
        self.a.stop()
        self.assertNotIn("last ask", self.w.log("tail-work"))
        self.assertIsNone(self.a.state()["thread"])
        self.assertEqual(self.w.log("tail-work").count("first ask"), 1)

    def test_close_and_reopen_by_the_same_session_is_not_a_loss(self):
        # scenario 4, other side: the session that closes is the one that did the work
        self.a.thread("close", stdin="Outcome: done\n")  # captures the tail before it closes
        self.a.thread("reopen", "tail")
        self.assertNotIn("recovered", self.w.session().thread("open", "tail").out)
        self.assert_once("tail-work")


if __name__ == "__main__":
    unittest.main()
