"""Scenario 37 (own): six sessions run `thread new` with one title at the same moment. Each gets its
own id and is bound to the id it was told, never to another's. A half-made thread (its folder made,
meta.json not yet written, as a crash between the two leaves it) is skipped by the hint, `list` and
`grep --all`; commands that name it say there is no such thread, and a new thread of that title takes
the next id."""
import re
import subprocess
import sys
import unittest

from .harness import THREAD, TIMEOUT, World

K = 6


class ParallelNew(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)

    def test_same_title_at_once(self):
        sessions = [self.w.session(f"{i}{i}{i}{i}aaaa-e2e") for i in range(K)]
        ps = [subprocess.Popen([sys.executable, str(THREAD), "new", "Same title"], env=self.w.env(s.sid),
                               cwd=str(self.w.cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE) for s in sessions]
        told = []
        for s, p in zip(sessions, ps):
            out, err = p.communicate(timeout=TIMEOUT)
            self.assertEqual((p.returncode, err), (0, b""))
            tid = re.match(r"created thread (\S+)", out.decode("utf-8"))[1]
            told.append(tid)
            self.assertEqual(s.state()["thread"], tid)
        self.assertEqual(sorted(told), ["same-title"] + [f"same-title-{n}" for n in range(2, K + 1)])
        for tid in told:
            self.assertEqual(self.w.entries(tid)[0][3:], ("event", "created: Same title"))
        self.assertEqual(self.w.errors(), "")

    def test_half_made_thread_is_skipped(self):
        self.w.thread("new", "kept")
        (self.w.home / "half").mkdir(mode=0o700)
        b = self.w.session("bbbbbbbb-e2e")
        hint = b.start().out
        self.assertIn("Open threads for this folder: kept.", hint)
        self.assertNotIn("half", hint)
        self.assertNotIn("half", self.w.thread("list", "--all").out)
        self.assertIn("matches 0-0 of 0", self.w.thread("grep", "--all", "zzz").out)
        for args in (("open", "half"), ("grep", "-t", "half", "x"), ("note", "-t", "half"), ("export", "half")):
            r = self.w.thread(*args, sid="cccccccc-e2e", stdin="text\n", check=False)
            self.assertEqual(r.code, 1, args)
            self.assertIn("no thread 'half'", r.err, args)
            self.assertNotIn("Traceback", r.err, args)
        self.assertIn("created thread half-2", self.w.thread("new", "half").out)
        self.assertEqual(list((self.w.home / "half").iterdir()), [])  # nothing written into it
        self.assertEqual(self.w.errors(), "")


if __name__ == "__main__":
    unittest.main()
