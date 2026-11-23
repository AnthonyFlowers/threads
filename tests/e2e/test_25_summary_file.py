"""Scenario 25 (own): summary.md hand-edited, saved with Windows line endings or in Latin-1, or
removed, after a checkpoint. `thread open`, the compaction hook, `thread export` and the review
digest still show the thread; the next checkpoint writes the file again."""
import unittest

from .harness import World

ACTIVE = "Active thread: sum ("


class SummaryFile(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.a = self.w.session("aaaaaaaa-e2e")
        self.a.start()
        self.a.thread("new", "sum")
        self.a.turn("ask", "reply", ("ls", "out"))
        self.a.stop()
        self.a.thread("checkpoint", stdin="## Goal\nGOAL ONE\n")
        self.path = self.w.home / "sum" / "summary.md"

    def compact(self):
        self.a.compaction("Claude Code's summary")
        return self.a.start("compact").out

    def assert_shown(self, text):
        self.assertIn(text, self.w.thread("open", "sum").out)
        self.assertIn(text, self.compact())
        self.assertIn(text, self.w.thread("export", "sum").out)
        self.assertEqual(self.w.errors(), "")

    def test_hand_edited_text_is_what_every_reader_shows(self):
        self.path.write_text("## Goal\nGOAL EDITED by hand\n", encoding="utf-8")
        self.assert_shown("GOAL EDITED by hand")
        self.assertNotIn("GOAL ONE", self.w.thread("open", "sum").out)
        self.assertEqual(self.w.log("sum").count("GOAL ONE"), 1)  # the log keeps the checkpoint as written

    def test_windows_line_endings(self):
        self.path.write_bytes(b"## Goal\r\nGOAL CRLF\r\n")
        self.assert_shown("## Goal\nGOAL CRLF")
        self.assertNotIn("\r", self.w.thread("open", "sum").out)

    def test_empty_file_reads_as_no_summary(self):
        self.path.write_text("\n \n", encoding="utf-8")
        self.assertIn("(no checkpoint yet)", self.w.thread("open", "sum").out)
        self.assertIn("write a fresh `thread checkpoint` now", self.compact())

    def test_next_checkpoint_writes_the_file_again(self):
        self.path.unlink()
        self.a.thread("checkpoint", stdin="## Goal\nGOAL TWO\n")
        self.assertEqual(self.path.read_text(encoding="utf-8"), "## Goal\nGOAL TWO\n")
        self.assert_shown("GOAL TWO")

    def test_removed_file_keeps_the_thread_usable(self):
        self.path.unlink()
        self.assertIn("# sum  [sum]", self.w.thread("open", "sum").out)
        self.assertIn(ACTIVE, self.compact())
        self.assertIn("GOAL ONE", self.w.thread("grep", "-t", "sum", "GOAL ONE").out)  # still in the log
        self.assertIn("== sum", self.w.script("digest").out)
        self.assertEqual(self.w.errors(), "")

    @unittest.expectedFailure  # defect: with summary.md removed, open, the compaction hook and export say "no checkpoint yet" / "(none)" although the log has one
    def test_removed_file_falls_back_to_the_last_checkpoint_in_the_log(self):
        self.path.unlink()
        self.assert_shown("GOAL ONE")

    def test_latin1_file_open_and_export_stop_with_a_message(self):
        self.path.write_bytes("## Goal\nGOAL caf\xe9\n".encode("latin-1"))
        for args in (("open", "sum"), ("export", "sum")):
            r = self.w.thread(*args, check=False)
            self.assertEqual(r.code, 1, args)
            self.assertIn("can't decode", r.err)
            self.assertIn("repair or remove the file", r.err)
            self.assertNotIn("Traceback", r.err)
        self.assertIn("== sum", self.w.script("digest").out)  # digest.py reads with errors="replace"

    @unittest.expectedFailure  # defect: summary() reads summary.md strictly, so one non-UTF-8 byte makes the compaction hook print nothing (traceback in errors.log)
    def test_latin1_file_compaction_still_names_the_active_thread(self):
        self.path.write_bytes("## Goal\nGOAL caf\xe9\n".encode("latin-1"))
        out = self.compact()
        self.assertIn(ACTIVE, out)
        self.assertIn("GOAL caf", out)


if __name__ == "__main__":
    unittest.main()
