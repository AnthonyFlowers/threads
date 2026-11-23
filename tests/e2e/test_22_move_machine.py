"""Scenario 22 (own): the README's "Move to another machine": copy ~/.threads without its `.sessions`
folder to a machine with other paths. The threads open, capture, grep and export there, and the
sessions of the old machine (their transcripts are not there) cause no error."""
import shutil
import unittest

from .harness import World


class MoveMachine(unittest.TestCase):
    def setUp(self):
        old = World()
        self.addCleanup(old.close)
        a = old.session("aaaaaaaa-old")
        a.start()
        a.thread("new", "billing", "null")
        a.turn("old machine ask", "old machine reply", ("pytest", "old FAILED test_null"))
        a.thread("checkpoint", stdin="## Next steps\n1. fix test_null on the new machine")
        a.turn("after the checkpoint", "tail of the old session")  # never captured: no Stop hook ran
        a.thread("note", stdin="old note")
        self.old = old
        self.new = World()  # another temp root: every path differs, the project folder name is the same
        self.addCleanup(self.new.close)

    def move(self, keep_sessions=False):
        ignore = None if keep_sessions else shutil.ignore_patterns(".sessions")
        shutil.copytree(self.old.home, self.new.home, ignore=ignore)

    def check_works(self):
        w = self.new
        b = w.session("bbbbbbbb-new")
        b.start()
        out = b.thread("open", "billing").out
        self.assertNotIn("recovered", out)  # the old session's transcript is not on this machine
        self.assertIn("fix test_null on the new machine", out)
        self.assertIn("old note", out)
        b.turn("new machine ask", "new machine reply", ("pytest", "new passed test_null"))
        b.stop()
        self.assertIn("old FAILED", b.thread("grep", "test_null").out)
        self.assertIn("new passed", b.thread("grep", "test_null").out)
        self.assertEqual(w.log("billing-null").count("new machine ask"), 1)
        self.assertIn("old note", w.thread("export", "billing-null").out)
        self.assertTrue(w.thread("list").out.startswith("  billing-null  -  open"))
        self.assertEqual(w.errors(), "")

    def test_copy_without_sessions(self):
        self.move()
        self.assertFalse((self.new.home / ".sessions").exists())
        self.check_works()

    def test_copy_with_sessions_by_mistake(self):
        self.move(keep_sessions=True)
        self.check_works()

    def test_the_hint_works_on_the_old_machine(self):
        self.assertIn("Open threads for this folder: billing-null", self.old.session().start().out)

    @unittest.expectedFailure  # defect: meta.json keeps the old machine's cwd, so the session-start hint matches no folder
    def test_session_start_lists_the_thread_for_the_same_project(self):
        self.move()
        out = self.new.session().start().out
        self.assertIn("Open threads for this folder: billing-null", out)


if __name__ == "__main__":
    unittest.main()
