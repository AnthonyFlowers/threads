"""Scenario 32 (own): the regexes an agent writes for `thread grep`: invalid ones, ones that match
everything, multi-line ones, non-ASCII case folding, lookbehind and backreferences, a pattern that
starts with `-`, and one with catastrophic backtracking, which must not hang the agent's turn."""
import subprocess
import sys
import time
import unittest

from .harness import THREAD, World

BOUND = 5  # seconds; the Bash tool gives a command 2 minutes by default


class GrepPatterns(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.a = self.w.session("aaaaaaaa-e2e")
        self.a.start()
        self.a.thread("new", "rx")
        self.a.bash("cat x.txt", "line one ÉCOLE\nline two straße 42\n-x flag")
        self.a.bash("cat a.txt", "a" * 32 + "!")
        self.a.stop()

    def grep(self, *args, check=True):
        return self.a.thread("grep", *args, check=check)

    def test_invalid_regex_is_a_message(self):
        for pat in ("[", "(unclosed", "a{2,1}"):
            r = self.grep(pat, check=False)
            self.assertEqual(r.code, 1, pat)
            self.assertIn("thread: bad regex:", r.err, pat)
            self.assertNotIn("Traceback", r.err, pat)

    def test_match_everything_stays_paged(self):
        for pat in ("", "^", "."):
            out = self.grep(pat).out
            self.assertRegex(out, r"\[matches 1-\d+ of \d+", pat)
        self.assertIn("by type:", self.grep("--count", "^").out)

    def test_patterns_match_one_line_at_a_time(self):
        self.assertIn("[matches 0-0 of 0]", self.grep(r"ONE\ntwo").out)  # README: over the log lines

    def test_unicode_case_and_regex_features(self):
        self.assertIn("> 6: line one ÉCOLE", self.grep("école").out)  # re.I folds non-ASCII letters
        self.assertIn("> 7: line two straße 42", self.grep(r"(?<=two )\w+").out)
        self.assertIn("> 6: line one", self.grep(r"(o)ne.*\1").out)

    def test_dash_pattern_needs_double_dash(self):
        r = self.grep("-x", check=False)
        self.assertNotEqual(r.code, 0)
        self.assertNotIn("Traceback", r.err)
        self.assertIn("> 8: -x flag", self.grep("--", "-x").out)
        self.assertEqual(self.grep("--count", "--", "-x").out.splitlines()[0], "1")

    @unittest.expectedFailure  # defect: grep runs the pattern with no time bound, so `(a+)+$` on a line of 32 `a`s never returns
    def test_catastrophic_pattern_is_bounded(self):
        t = time.time()
        try:
            r = self.w.run([sys.executable, str(THREAD), "grep", "(a+)+$"], self.a.sid, "", False, BOUND)
        except subprocess.TimeoutExpired:
            self.fail(f"no answer within {BOUND} s")
        self.assertLess(time.time() - t, BOUND)
        self.assertNotIn("Traceback", r.err)


if __name__ == "__main__":
    unittest.main()
