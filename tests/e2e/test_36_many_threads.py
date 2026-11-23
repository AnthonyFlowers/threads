"""Scenario 36 (own): 300 open threads in one folder. The SessionStart hint stays one line with 8
names, newest activity first, and counts the rest; the hook, `list` and `grep --all` stay quick
and `grep --all --count` adds up every thread. The threads are copies of one real seed thread."""
import json
import os
import shutil
import time
import unittest

from .harness import World

N = 300
QUICK = 10  # seconds; measured 0.05 s (hook), 0.04 s (list), 0.14 s (grep --all) on an M-series Mac


class ManyThreads(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.w = w = World()
        a = w.session("aaaaaaaa-e2e")
        a.start()
        a.thread("new", "seed")
        for i in range(10):
            a.turn(f"ask {i} needle", f"reply {i}", (f"echo {i}", f"out {i}"))
        a.stop()
        src, m = w.home / "seed", json.loads((w.home / "seed" / "meta.json").read_text(encoding="utf-8"))
        base = time.time() - 10 * N
        for k in range(N):
            d = w.home / f"t{k:03d}"
            shutil.copytree(src, d)
            (d / "meta.json").write_text(json.dumps(dict(m, id=d.name, title=f"title {k:03d}")), encoding="utf-8")
            os.utime(d / "log.txt", (base + k, base + k))  # t299 is the most recent
        os.utime(src / "log.txt", (base - 1, base - 1))

    @classmethod
    def tearDownClass(cls):
        cls.w.close()

    def timed(self, f):
        t = time.time()
        r = f()
        self.assertLess(time.time() - t, QUICK)
        return r

    def test_session_start_hint_is_bounded(self):
        b = self.w.session("bbbbbbbb-e2e")
        out = self.timed(lambda: b.start()).out
        self.assertEqual(len(out.strip().splitlines()), 1, out)
        names = ", ".join(f"t{k:03d}" for k in range(N - 1, N - 9, -1))
        self.assertIn(f"Open threads for this folder: {names} (and {N + 1 - 8} more: `thread list`).", out)
        self.assertIsNone((b.state() or {}).get("thread"))  # the hint informs, never binds

    def test_list_has_every_thread(self):
        out = self.timed(lambda: self.w.thread("list")).out
        rows = out.splitlines()[:-1]
        self.assertEqual(len(rows), N + 1)
        self.assertTrue(rows[0].startswith("  t299  "), rows[0])
        self.assertTrue(rows[-1].startswith("  seed  "), rows[-1])

    def test_grep_all_counts_every_thread(self):
        out = self.timed(lambda: self.w.thread("grep", "--all", "--count", "needle")).out
        total, by = out.splitlines()[0], out.splitlines()[-1]
        per = sum("needle" in l for l in self.w.log("seed").splitlines())  # grep counts matching lines
        self.assertGreaterEqual(per, 10)
        self.assertEqual(int(total), (N + 1) * per)
        self.assertIn("t000 ", by)
        self.assertIn("seed ", by)

    def test_grep_all_page_is_bounded(self):
        out = self.timed(lambda: self.w.thread("grep", "--all", "needle")).out
        self.assertLess(len(out), 8000)
        self.assertRegex(out, r"next page: --offset \d+")


if __name__ == "__main__":
    unittest.main()
