"""Scenario 4: as scenario 3, but the thread is closed and reopened before the tail is recovered."""
import unittest

from . import test_03_recover_tail as s3  # a module import, so unittest does not run its class twice


class RecoverAfterReopen(s3.RecoverTail):
    # the setUp and assert_once of scenario 3; its own tests are not run again here
    test_open_recovers_the_tail_once = test_open_with_no_session_id_recovers_too = None
    test_a_later_hook_of_the_first_session_adds_nothing = None

    def test_close_and_reopen_in_between(self):
        # scenario 4: LIMITS.md (since 05e66ef): `thread close` from another session recovers the tail
        b = self.w.session("bbbbbbbb-e2e")
        out = b.thread("close", "-t", "tail", stdin="Outcome: done\n").out
        m = s3.RECOVERED.search(out)
        self.assertTrue(m, out)
        self.assertEqual((m[1], m[2]), ("4", "aaaaaaaa"))
        self.assert_once("tail-work")
        self.assertNotIn("recovered", b.thread("reopen", "tail").out)
        self.assertIsNone(s3.RECOVERED.search(b.thread("open", "tail").out))
        # the first session's own later hook detaches it and adds nothing
        self.a.stop()
        self.assert_once("tail-work")
        r = self.a.thread("note", stdin="x\n", check=False)
        self.assertIn("was closed or removed by another session", r.err)
        self.assertIsNone(self.a.state()["thread"])

    def test_close_and_reopen_by_the_same_session_is_not_a_loss(self):
        # scenario 4, other side: the session that closes is the one that did the work
        self.a.thread("close", stdin="Outcome: done\n")  # captures the tail before it closes
        self.a.thread("reopen", "tail")
        self.assertNotIn("recovered", self.w.session().thread("open", "tail").out)
        self.assert_once("tail-work")


if __name__ == "__main__":
    unittest.main()
