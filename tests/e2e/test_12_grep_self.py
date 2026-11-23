"""Scenario 12 (own): `thread grep` run as a tool call, its output captured back into the log, is never
searched again, so repeated searches find the same matches (LIMITS.md)."""
import unittest

from .harness import World


class GrepSelf(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.s = self.w.session()
        self.s.start()
        self.s.thread("new", "self", "grep")
        self.s.turn("find the zebra bug", "fixed", ("pytest", "FAILED test_zebra"), ("make", "zebra ok"))
        self.s.stop()
        self.base = self.count()

    def count(self):
        return int(self.s.thread("grep", "zebra", "--count").out.split()[0])

    def run_as_tool(self, command, extra=""):
        """The agent runs `command`; its result is what thread grep really printed (plus `extra`)."""
        out = self.s.thread("grep", "zebra").out
        self.assertIn("zebra", out)
        self.s.bash(command, out + extra)
        self.s.stop()
        return self.count()

    def test_own_calls_are_skipped_however_they_are_run(self):
        self.assertEqual(self.base, 3)  # the ask and two results
        for cmd in ("thread grep zebra", "thread grep zebra --offset 0", "cd /tmp && thread grep zebra",
                    "rtk thread grep zebra", "python3 thread.py grep zebra | head -40",
                    "env -u X thread grep -C 1 zebra"):
            self.assertEqual(self.run_as_tool(cmd, "\nzebra in the same call"), self.base, cmd)

    def test_a_mention_in_quotes_is_searched(self):
        self.s.bash("git commit -m 'thread grep zebra fix'", "[main 1a2b3c] thread grep zebra fix")
        self.s.stop()
        self.assertEqual(self.count(), self.base + 2)  # the command line and its result

    def test_an_unusual_wrapper_is_searched(self):
        # documented limit: `sh -c '...'` is not recognised, so the copy of the log is found again
        self.assertGreater(self.run_as_tool("sh -c 'thread grep zebra'"), self.base)


if __name__ == "__main__":
    unittest.main()
