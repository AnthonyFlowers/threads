"""Scenario 17: `thread show` and `thread open` with wrong arguments. Each message should name the
command that does what was meant. Where it does not, the test is an expected failure with the reason."""
import unittest

from .harness import World

SHOW_HINT = "show takes a log line number (see `thread grep`); to read a thread use `thread open <id>` or `thread export <id>`"


class WrongArguments(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        w = cls.w = World()
        for title in ("billing null", "billing tax", "2024 plan"):
            w.thread("new", title)

    @classmethod
    def tearDownClass(cls):
        cls.w.close()

    def err(self, *args, s=None):
        r = (s or self.w.session()).thread(*args, check=False)
        self.assertNotEqual(r.code, 0, r)
        self.assertEqual(r.out, "", r)
        return r.err.strip()

    def ids(self):
        return sorted(p.name for p in self.w.home.iterdir() if (p / "meta.json").exists())

    def test_show_with_a_thread_id_names_open_and_export(self):
        for args in (("show", "billing-null"), ("show", "-t", "billing-null", "billing-null"),
                     ("show", "-t", "billing-null", "3.5"), ("show", "-t", "billing-null", "1e3")):
            self.assertEqual(self.err(*args), "thread: " + SHOW_HINT, args)

    def test_show_out_of_range_or_with_no_thread(self):
        self.assertEqual(self.err("show", "-t", "billing-null", "999"),
                         "thread: no line 999 in the log of billing-null: it has 2 lines")
        self.assertIn("no line 0 ", self.err("show", "-t", "billing-null", "0"))
        self.assertIn("no line -1 ", self.err("show", "-t", "billing-null", "-1"))
        self.assertEqual(self.err("show", "3"), "thread: no active thread: run `thread open <id>` or pass -t <id>")

    def test_ambiguous_prefix_lists_the_threads(self):
        for args in (("open", "billing"), ("reopen", "billing"), ("export", "billing"),
                     ("show", "-t", "billing", "3"), ("grep", "-t", "billing", "x")):
            self.assertEqual(self.err(*args), "thread: 'billing' is ambiguous: billing-null, billing-tax", args)

    @unittest.expectedFailure  # defect: the ambiguity message names no command (`thread open <full id>`)
    def test_ambiguous_prefix_names_a_command(self):
        self.assertIn("thread open billing-null", self.err("open", "billing"))

    def test_odd_ids_find_nothing_and_create_nothing(self):
        before = self.ids()
        for ref in ("../billing-null", "billing-null/", ".", "..", "BILLING-NULL", "billing null", "é",
                    "*", "billing-null\n", "-x-"):
            args = ("open", "--", ref) if ref.startswith("-") else ("open", ref)
            self.assertEqual(self.err(*args), f"thread: no thread '{ref}'", ref)
        self.assertEqual(self.ids(), before)

    @unittest.expectedFailure  # defect: "no thread 'x'" names no command (`thread list --all`)
    def test_unknown_id_names_a_command(self):
        self.assertIn("thread list", self.err("open", "nosuch"))

    @unittest.expectedFailure  # defect: `thread open 12` (a line number) says only "no thread '12'"
    def test_open_with_a_line_number_names_show(self):
        self.assertIn("thread show", self.err("open", "12"))

    def test_open_with_a_line_number_that_is_an_id_prefix_opens_that_thread(self):
        # present behaviour, recorded for the owner: digits that start an id are taken as its prefix
        s = self.w.session()
        out = s.thread("open", "20").out
        self.assertTrue(out.startswith("# 2024 plan  [2024-plan]"), out)
        self.assertEqual(s.state()["thread"], "2024-plan")

    @unittest.expectedFailure  # defect: an empty id is a prefix of every id ('' is ambiguous, or opens the only thread)
    def test_empty_id_is_refused_as_empty(self):
        self.assertNotIn("ambiguous", self.err("open", ""))

    def test_empty_id_today(self):
        self.assertEqual(self.err("open", ""), "thread: '' is ambiguous: 2024-plan, billing-null, billing-tax")
        w = World()
        self.addCleanup(w.close)
        w.thread("new", "only one")
        s = w.session()
        self.assertTrue(s.thread("open", "").out.startswith("# only one  [only-one]"))
        self.assertEqual(s.state()["thread"], "only-one")


if __name__ == "__main__":
    unittest.main()
