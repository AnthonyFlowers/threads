"""Scenario 39 (own): folder names with spaces and non-ASCII letters. With THREADS_HOME and the project
folder both named that way, a whole life (new, hooks, hint, grep, close) works and `list` prints the
errors.log path as it is. On a case-insensitive file system (macOS, Windows) one folder has more than
one spelling: getcwd() gives the stored one (case, NFC) while the hook's `cwd` may carry the one that
was typed. The SessionStart hint should still find the thread, since it is the same folder."""
import os
import unicodedata
import unittest

from .harness import World

NAME = "My Caf\u00e9 \u65e5\u672c"


class FolderSpelling(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.w.home = self.w.root / f"threads {NAME}"
        self.w.cwd = self.w.root / "work" / NAME
        self.w.cwd.mkdir(parents=True)
        self.s = self.w.session("aaaaaaaa-e2e")
        self.s.start()
        self.s.thread("new", "spelled")
        self.s.turn("ask caf\u00e9", "reply \u65e5\u672c", ("ls", "out"))
        self.s.stop()

    def test_whole_life_with_spaces_and_non_ascii(self):
        self.assertIn("reply \u65e5\u672c", self.w.log("spelled"))
        b = self.w.session("bbbbbbbb-e2e")
        self.assertIn("Open threads for this folder: spelled.", b.start().out)
        self.assertIn("ask caf\u00e9", self.s.thread("grep", "caf\u00e9").out)
        (self.w.home / "errors.log").write_text("x\n", encoding="utf-8")
        self.assertIn(f"(hook errors are recorded in {self.w.home / 'errors.log'})", self.w.thread("list").out)
        (self.w.home / "errors.log").unlink()
        self.s.thread("close", stdin="Outcome: done\n")
        self.assertEqual(self.w.errors(), "")

    def other_spellings(self):
        typed = {"lower case": str(self.w.cwd).replace(NAME, NAME.lower()),
                 "NFD": unicodedata.normalize("NFD", str(self.w.cwd))}
        same = {k: v for k, v in typed.items() if os.path.exists(v) and os.path.samefile(v, self.w.cwd)}
        if not same:
            self.skipTest("case- and normalization-sensitive file system: these are other folders")
        return same

    @unittest.expectedFailure  # defect: the hint compares normcase(realpath()) strings, which on macOS keep the typed case and NFD form, so the same folder spelled otherwise is not matched
    def test_hint_with_another_spelling_of_the_folder(self):
        for how, cwd in self.other_spellings().items():
            with self.subTest(how):
                out = self.w.session().hook("SessionStart", "startup", cwd=cwd).out
                self.assertIn("Open threads for this folder: spelled.", out)


if __name__ == "__main__":
    unittest.main()
