"""Scenario 38 (own): a bound session's transcript file is deleted and Claude Code starts a new one
under the same name. When the next capture finds the new file shorter than the saved offset, it is
read from its start (s8 covers that). When the new file has grown to the old length or past it first
(a long turn after the deletion), it is still read from its start: since 622980d the swap is
detected, so its first lines are not skipped."""
import unittest

from .harness import World


class TranscriptReplaced(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.s = self.w.session("aaaaaaaa-e2e")
        self.s.start()
        self.s.thread("new", "repl")
        for i in range(3):
            self.s.turn(f"OLD{i} ask", f"OLD{i} reply")
        self.s.stop()
        self.old_lines = len(self.s.transcript.read_text(encoding="utf-8").splitlines())
        self.s.transcript.unlink()
        self.s.transcript.touch()

    def said(self):
        return [e[4] for e in self.w.entries("repl") if e[3] in ("user", "assistant")]

    def test_new_file_still_shorter(self):
        self.s.turn("NEW0 ask", "NEW0 reply")
        self.s.stop()
        self.assertEqual(self.said()[-2:], ["NEW0 ask", "NEW0 reply"])
        self.assertEqual(self.w.errors(), "")

    def test_new_file_grew_past_the_old_offset(self):
        i = 0
        while len(self.s.transcript.read_text(encoding="utf-8").splitlines()) <= self.old_lines:
            self.s.turn(f"NEW{i} ask", f"NEW{i} reply")
            i += 1
        self.s.stop()
        said = self.said()
        self.assertEqual(self.w.errors(), "")
        self.assertIn("NEW0 ask", said)


if __name__ == "__main__":
    unittest.main()
