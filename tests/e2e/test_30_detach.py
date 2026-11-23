"""Scenario 30 (own): `thread detach`, the skill's answer to sensitive work in a bound session.
What came before the detach is kept (also a turn no hook captured); nothing after it reaches any log:
not through later hooks, not through another session's recovery at open or close, not through a
re-open of the same thread or a `thread new` in the same session."""
import unittest

from .harness import World

SECRET = "SENSITIVE-WORK"


class Detach(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.a = self.w.session("aaaaaaaa-e2e")
        self.a.start()
        self.a.thread("new", "work")
        self.a.turn("first ask", "first reply", ("make", "built"))
        self.a.stop()
        self.a.turn("BEFORE ask", "BEFORE reply", ("echo before", "BEFORE out"))  # no hook ran
        self.a.bash("thread detach", "")  # the call is written before the command runs
        self.assertIn("detached", self.a.thread("detach").out)
        self.a.turn(f"{SECRET} ask", f"{SECRET} reply", ("cat private.txt", f"{SECRET} out"))

    def assert_no_secret(self):
        for tid in [p.name for p in self.w.home.iterdir() if (p / "log.txt").exists()]:
            self.assertNotIn(SECRET, self.w.log(tid), tid)

    def test_before_is_kept_after_is_not(self):
        log = self.w.log("work")
        for x in ("BEFORE ask", "BEFORE out", "BEFORE reply", "command: thread detach"):
            self.assertIn(x, log)
        self.assertIsNone(self.a.state()["thread"])
        self.assertIn("\n  work ", "\n" + self.a.thread("list").out)  # listed without the `*` mark
        self.a.stop()
        self.a.hook("PreCompact")
        self.a.hook("SessionEnd")
        self.assert_no_secret()
        self.assertEqual(self.w.errors(), "")

    def test_other_sessions_open_and_close_recover_nothing(self):
        b = self.w.session("bbbbbbbb-e2e")
        b.start()
        self.assertNotIn("recovered", b.thread("open", "work").out)
        self.assertNotIn("recovered", b.thread("close", stdin="Outcome: done\n").out)
        self.assert_no_secret()

    def test_reopen_in_the_same_session_starts_capture_there(self):
        self.a.bash("thread open work", "")
        self.a.thread("open", "work")
        self.a.turn("AFTER ask", "AFTER reply")
        self.a.stop()
        log = self.w.log("work")
        self.assertIn("AFTER reply", log)
        self.assert_no_secret()

    def test_new_thread_in_the_same_session_is_not_backfilled(self):
        out = self.a.thread("new", "other").out
        self.assertNotIn("captured", out.lower().replace("not captured", ""))
        self.a.turn("OTHER ask", "OTHER reply")
        self.a.stop()
        self.assertIn("OTHER reply", self.w.log("other"))
        self.assertNotIn("BEFORE", self.w.log("other"))
        self.assert_no_secret()

    def test_second_detach_and_commands_without_a_thread(self):
        for args, stdin in ((("detach",), ""), (("note",), "x\n"), (("checkpoint",), "x\n")):
            r = self.a.thread(*args, stdin=stdin, check=False)
            self.assertNotEqual(r.code, 0, args)
            self.assertIn("no active thread", r.err + r.out, args)
            self.assertNotIn("Traceback", r.err, args)
        self.a.thread("note", "-t", "work", stdin="kept note\n")  # -t still works while detached
        self.assertIn("kept note", self.w.log("work"))
        self.assert_no_secret()


if __name__ == "__main__":
    unittest.main()
