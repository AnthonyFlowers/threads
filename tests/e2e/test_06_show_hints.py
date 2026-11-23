"""Scenario 6: every `thread show` hint that grep, open and the companion scripts print, run as
printed by the same caller, shows the entry it points to."""
import re
import unittest

from .harness import World

HINT = re.compile(r"thread show(?: -t \S+)? \d+")
MARK = re.compile(r"MK[A-Z]\d+")


def long_text(mark, words=150):
    return f"{mark} " + " ".join(f"w{i}" for i in range(words))  # one line of about 900 characters


class ShowHints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        w = cls.w = World()
        # alpha: the active thread of session s; beta: open, bound to t; gamma: closed
        for letter, tid in (("A", "alpha"), ("B", "beta"), ("C", "gamma")):
            s = w.session(f"{tid}000-e2e")
            s.start()
            s.thread("new", tid)
            s.user(long_text(f"MK{letter}1"))
            s.bash(f"echo MK{letter}2 " + "x" * 300, long_text(f"MK{letter}3"), description="long echo")
            s.assistant(f"MK{letter}4 short first line\n" + long_text(f"MK{letter}5"))
            s.stop()
            s.thread("note", stdin=long_text(f"MK{letter}6") + "\n")
            setattr(cls, letter.lower(), s)
        cls.c.thread("close", stdin="Outcome: done " + long_text("MKC7") + "\n")
        cls.a.thread("note", "-t", "gamma", stdin=long_text("MKC10") + "\n")  # a closed thread takes notes
        cls.a.thread("checkpoint", stdin="## Next steps\n" + long_text("MKA8") + "\n")
        cls.a.user(long_text("MKA9"))  # after the checkpoint, so `open` lists it
        cls.a.stop()

    @classmethod
    def tearDownClass(cls):
        cls.w.close()

    def check(self, out, caller, least=1):
        """Run every hint in `out` as `caller` (a Session, or None for no session id)."""
        n = 0
        for line in out.splitlines():
            for h in HINT.findall(line):
                r = caller.printed(h) if caller else self.w.printed(h)
                head = r.out.splitlines()[0]
                self.assertRegex(head, r"^[a-z]+:\d+  === ", h)
                before = line.split(h)[0]
                for m in MARK.findall(before):
                    self.assertIn(m, r.out, f"{h} printed after {m}")
                frag = re.search(r"(.{1,30})… \[clipped; $", before)
                if frag:
                    self.assertIn(frag[1].lstrip("…"), r.out, h)
                elif not MARK.search(before):  # the digest's pointer to the last checkpoint
                    self.assertIn(" checkpoint ===", head, h)
                n += 1
        self.assertGreaterEqual(n, least, out)
        return n

    def test_grep_active_thread(self):
        out = self.a.thread("grep", "MKA|w149").out
        self.assertIn("[clipped; thread show ", out)
        self.assertNotIn("-t alpha", out)
        self.check(out, self.a, 4)

    def test_grep_other_thread(self):
        out = self.a.thread("grep", "-t", "beta", "MKB|w149").out
        self.assertIn("[clipped; thread show -t beta ", out)
        self.check(out, self.a, 4)

    def test_grep_closed_thread(self):
        out = self.a.thread("grep", "-t", "gamma", "--max", "30", "MKC").out
        self.assertIn("thread show -t gamma ", out)
        self.check(out, self.a, 5)

    def test_grep_all(self):
        out = self.a.thread("grep", "--all", "--max", "30", "MK[ABC][1-6]").out
        for tid in ("beta", "gamma"):
            self.assertIn(f"thread show -t {tid} ", out)
        self.assertRegex(out, r"\[clipped; thread show \d+\]")  # alpha, the active one
        self.check(out, self.a, 9)

    def test_no_session_id(self):
        for args in (("grep", "-t", "alpha", "MKA"), ("grep", "--all", "--max", "30", "MK")):
            out = self.w.thread(*args).out
            self.assertNotRegex(out, r"thread show \d+")  # nothing is active: every hint names its thread
            self.check(out, None, 3)

    def test_open(self):
        out = self.a.thread("open", "alpha").out  # stays the active thread: hints without -t
        self.assertRegex(out, r"MKA9 .*… \[clipped; thread show \d+\]")
        self.check(out, self.a)
        out = self.w.session().thread("open", "gamma").out  # closed: not bound, so hints name it
        self.assertIn("[clipped; thread show -t gamma ", out)
        self.check(out, self.a)
        out = self.w.thread("open", "beta").out
        self.assertIn("[clipped; thread show -t beta ", out)
        self.check(out, None)

    def test_open_by_another_session_switches_and_its_hints_follow(self):
        v = self.w.session()
        out = v.thread("open", "beta").out  # v is bound to beta after this: hints without -t
        self.assertRegex(out, r"\[clipped; thread show \d+\]")
        self.check(out, v)

    def test_digest(self):
        out = self.w.script("digest").out
        self.assertIn("thread show -t alpha ", out)
        self.assertIn("thread show -t gamma ", out)
        for caller in (self.a, None):
            self.check(out, caller, 4)

    def test_catchup(self):
        for tid, back in (("alpha", "1"), ("beta", "0"), ("gamma", "0"), ("gamma", "1")):
            out = self.w.script("catchup", tid, "--back", back).out
            for caller in (self.a, None):
                self.check(out, caller, 1 if (tid, back) != ("gamma", "1") else 0)

    def test_doctor_prints_no_hint(self):
        out = self.w.script("doctor", "--project", str(self.w.cwd), check=False).out
        self.assertEqual(HINT.findall(out), [])


if __name__ == "__main__":
    unittest.main()
