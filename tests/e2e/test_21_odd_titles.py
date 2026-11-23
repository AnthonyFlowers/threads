"""Scenario 21 (own): titles that make odd ids (punctuation, a repeat, no ASCII letters, terminal
escapes, digits only, names of files thread.py keeps in THREADS_HOME, a leading dash). Every id is
plain and unique, and works with every command that takes one."""
import re
import unittest

from .harness import World

TITLES = (
    ("Billing: NULL currency!", "billing-null-currency"),
    ("Billing: NULL currency!", "billing-null-currency-2"),
    ("日本語のメモ", "thread"),
    ("🚀", "thread-2"),
    ("x\n\x1b[31mred\x1b[0m\ttitle", "x-31mred-0m-title"),
    ("2024", "2024"),
    ("2024 plan", "2024-plan"),
    (" .sessions ", "sessions"),
    ("errors.log", "errors-log"),
    ("-dash first", "dash-first"),
    ("a" * 80, "a" * 50),
)


class OddTitles(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        for title, _ in TITLES:
            self.w.thread("new", "--", title)

    def test_ids_are_plain_unique_and_round_trip(self):
        ids = sorted(p.parent.name for p in self.w.home.glob("*/meta.json"))
        self.assertEqual(ids, sorted(i for _, i in TITLES))
        listing = self.w.thread("list").out
        self.assertNotIn("\x1b", listing)  # a title cannot drive the terminal
        for _, tid in TITLES:
            self.assertRegex(tid, r"^[a-z0-9][a-z0-9-]*$")
            s = self.w.session()
            out = s.thread("open", tid).out
            self.assertIn(f"[{tid}]", out.split("\n")[0])
            self.assertEqual(s.state()["thread"], tid)
            s.thread("note", stdin=f"note for {tid}")
            self.assertIn(f"note for {tid}", s.thread("grep", "-t", tid, "note for").out)
            self.assertIn(f"note for {tid}", self.w.thread("export", tid).out)
            s.thread("close", stdin="Outcome: done")
            s.thread("reopen", tid)
        self.assertTrue((self.w.home / ".sessions").is_dir())  # the `sessions` thread did not take its place

    def test_an_exact_digit_id_wins_over_a_longer_one(self):
        r = self.w.thread("open", "2024")
        self.assertTrue(r.out.startswith("# 2024  [2024]"), r.out)
        self.assertEqual(r.err.strip(), "")  # an exact id is not "taken as a prefix"
        self.assertIn("2024-plan", self.w.thread("open", "2024-").out.split("\n")[0])

    def test_parallel_new_with_one_title_gets_distinct_ids(self):  # since ac08db6 (exclusive mkdir)
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(8) as pool:
            outs = list(pool.map(lambda _: self.w.thread("new", "race").out, range(8)))
        ids = [re.search(r"created thread (\S+)", o)[1] for o in outs]
        self.assertEqual(sorted(ids), sorted(["race"] + [f"race-{n}" for n in range(2, 9)]))
        for tid in ids:
            self.assertIn(f"[{tid}]", self.w.thread("open", tid).out.split("\n")[0])

    def test_kind_filter_ignores_case(self):  # since ac08db6
        self.w.thread("new", "mixed", "case", "--kind", "Bug")
        self.assertIn("mixed-case", self.w.thread("list", "--kind", "bug").out)


if __name__ == "__main__":
    unittest.main()
