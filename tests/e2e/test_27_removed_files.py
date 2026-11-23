"""Scenario 27 (own): files under THREADS_HOME removed or damaged while a session is bound: a
thread's log.txt, the `.sessions` folder (the README's clean-up, done right and done while a session
runs) and one session's state file. Hooks never fail and nothing already logged is lost."""
import shutil
import unittest

from .harness import World


class RemovedFiles(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.a = self.w.session("aaaaaaaa-e2e")
        self.a.start()
        self.a.thread("new", "st")
        self.a.turn("ask one", "reply one", ("ls", "out one"))
        self.a.stop()
        self.sessions = self.w.home / ".sessions"

    def test_log_removed_is_written_again_from_the_next_capture(self):
        (self.w.home / "st" / "log.txt").unlink()
        self.a.turn("ask two", "reply two")
        self.a.stop()
        log = self.w.log("st")
        self.assertTrue(log.startswith("=== "), log[:80])
        self.assertNotIn("ask one", log)
        self.assertIn("st:1  ", self.w.thread("grep", "-t", "st", "ask two").out)
        self.assertIn("reply two", self.w.thread("show", "-t", "st", "--last", "1").out)
        self.assertIn("reply two", self.w.thread("open", "st").out)
        self.a.thread("checkpoint", stdin="## Goal\nG\n")
        self.a.thread("close", stdin="Outcome: done\n")
        self.assertIn("st  -  closed", self.w.thread("list", "--all").out)
        self.assertIn("== st", self.w.script("digest").out)
        self.assertEqual(self.w.errors(), "")

    def test_sessions_cleaned_up_as_the_readme_says(self):
        self.a.hook("SessionEnd")  # no session running
        shutil.rmtree(self.sessions)
        self.a.start("resume")  # the same session resumed later: no longer bound
        self.a.turn("ask resumed", "reply resumed")
        self.a.stop()
        self.assertNotIn("ask resumed", self.w.log("st"))
        r = self.a.thread("note", "x", check=False)
        self.assertEqual(r.code, 1)
        self.assertIn("no active thread", r.err)
        self.a.thread("open", "st")
        self.a.turn("ask bound again", "reply bound again")
        self.a.stop()
        log = self.w.log("st")
        for x in ("ask one", "out one", "ask bound again", "reply bound again"):
            self.assertEqual(log.count(x), 1, x)
        b = self.w.session()
        b.start()
        b.thread("new", "after", "cleanup")
        self.assertIn("after-cleanup", self.w.thread("list").out)
        self.assertEqual(self.w.errors(), "")

    def test_sessions_removed_while_a_session_runs(self):
        # the README says to do it only with no session running; this is what happens if not
        shutil.rmtree(self.sessions)
        self.a.turn("ask lost", "reply lost")
        self.assertEqual(self.a.stop().code, 0)
        self.assertNotIn("ask lost", self.w.log("st"))  # not captured, and nothing in errors.log
        self.assertEqual(self.w.errors(), "")
        self.assertIn("no active thread", self.a.thread("note", "x", check=False).err)
        self.a.thread("open", "st")  # capture starts again from here
        self.a.turn("ask after", "reply after")
        self.a.stop()
        self.assertIn("ask after", self.w.log("st"))
        self.assertEqual(self.w.log("st").count("ask one"), 1)

    def test_damaged_state_file_unbinds_without_a_failure(self):
        p = self.sessions / f"{self.a.sid}.json"
        for content in ("", "{bad", "[]", "null", '{"thread": 5}', '{"offset": "x", "thread": "st"}',
                        '{"offset": -5, "thread": "st", "gen": "x"}'):
            with self.subTest(content=content):
                p.write_text(content, encoding="utf-8")
                self.a.turn("ask damaged", "reply damaged")
                for ev in ("Stop", "PreCompact", "SessionEnd"):
                    self.assertEqual(self.a.hook(ev).code, 0)
                r = self.a.thread("note", "x", check=False)
                self.assertEqual(r.code, 1, content)
                self.assertNotIn("Traceback", r.err)
                self.assertEqual(self.w.errors(), "", content)
                self.a.thread("open", "st")
        self.assertEqual(self.w.log("st").count("ask one"), 1)
        self.assertEqual(self.w.log("st").count("ask damaged"), 0)


if __name__ == "__main__":
    unittest.main()
