"""Scenario 7: large inputs. The log stores them uncut; what grep and open print and the time they
take stay bounded. `thread show` prints a whole entry by design, so only its time is bounded."""
import time
import unittest

from .harness import World

SECONDS = 20     # generous for a slow CI machine; the measured times are a small part of this
PRINTED = 9000   # CAP (6000) of matches or messages per page, plus headers, summary and footer


class Large(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.s = self.w.session("bbbbbbbb-e2e")
        self.s.thread("new", "big")
        self.s.thread("checkpoint", stdin="## Goal\nbig inputs\n")

    def timed(self, fn):
        t = time.time()
        r = fn()
        self.assertLess(time.time() - t, SECONDS)
        return r

    def bounded(self, r):
        self.assertLess(len(r.out), PRINTED, r.out[:300])
        return r

    def test_five_mb_tool_result(self):
        one_line = "MARK-ONE " + "y" * 5_000_000 + " END-ONE"
        many = "\n".join(f"row {i} MARK-MANY " + "z" * 90 for i in range(50_000))  # ~5 MB, 50,000 lines
        self.s.bash("cat huge.bin", one_line)
        self.s.bash("cat rows.txt", many)
        self.s.assistant("read both")
        self.timed(self.s.stop)
        log = self.w.log("big")
        self.assertIn(one_line, log)  # stored uncut
        self.assertIn(many, log)
        for pattern in ("END-ONE", "MARK-MANY", "y{100}", "row 49999"):
            r = self.bounded(self.timed(lambda: self.s.thread("grep", "--max", "30", pattern)))
            self.assertIn("[matches 1-", r.out)
        self.assertIn("50000", self.timed(lambda: self.s.thread("grep", "--count", "MARK-MANY")).out)
        r = self.bounded(self.timed(lambda: self.s.thread("open", "big")))
        self.assertIn("2 tool_result", r.out)
        line = next(e[0] for e in self.w.entries("big") if "MARK-ONE" in e[4])
        r = self.timed(lambda: self.s.thread("show", str(line + 1)))
        self.assertIn(one_line, r.out)
        r = self.bounded(self.timed(lambda: self.w.script("digest")))
        r = self.bounded(self.timed(lambda: self.w.script("catchup", "big")))

    def test_twenty_thousand_line_log(self):
        for i in range(5000):  # each call is 4 log lines: two headers, the command, the output
            self.s.bash(f"echo step {i}", f"step {i} done")
            if i % 500 == 0:
                self.s.user(f"ask {i}")
                self.s.assistant(f"reply {i}")
        self.timed(self.s.stop)
        self.s.thread("note", stdin="last note\n")
        n = self.w.log("big").count("\n")
        self.assertGreater(n, 20_000)
        for args in (("grep", "--max", "30", "step"), ("grep", "--oldest", "step 1"),
                     ("grep", "--offset", "9000", "step"), ("grep", "--type", "user,note", "ask|note"),
                     ("grep", "-t", "big", "--context", "3", "done")):
            r = self.bounded(self.timed(lambda: self.s.thread(*args)))
            self.assertRegex(r.out, r"\[matches \d+-\d+ of \d+")
        self.assertEqual(self.s.thread("grep", "--count", "^step \\d+ done$").out.split()[0], "5000")
        r = self.bounded(self.timed(lambda: self.s.thread("open", "big")))
        self.assertIn("10021 entries since the last checkpoint (5000 tool_use, 5000 tool_result, "
                      "10 user, 10 assistant, 1 note)", r.out)
        self.assertIn("last note", r.out)
        self.bounded(self.timed(lambda: self.w.script("digest")))
        r = self.timed(lambda: self.w.script("catchup", "big"))
        self.assertLess(len(r.out), 20_000)  # catchup lists 12 items per kind; the rest are counted
        self.assertIn("earlier not shown", r.out)


if __name__ == "__main__":
    unittest.main()
