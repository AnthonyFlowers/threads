"""Scenario 35 (own): an agent pipes a `thread` command into `head` (`thread open x | head -50`).
Once the output passes the pipe buffer, `head` has gone and the next write fails. `thread open`
prints before it binds, so the session must still be bound; and no command may end in a traceback."""
import subprocess
import sys
import unittest

from .harness import THREAD, World

LONG = "## Goal\n" + "\n".join(f"line {i} " + "x" * 80 for i in range(3000)) + "\n"  # ~260 KB, past any pipe buffer


class ClosedPipe(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.a = self.w.session("aaaaaaaa-e2e")
        self.a.start()
        self.a.thread("new", "pipe")

    def piped(self, *args):
        """`thread <args> | head -c 100` in bash; returns thread's exit code and its stderr."""
        cmd = f'"{sys.executable}" "{THREAD}" {" ".join(args)} 2>err.txt | head -c 100 >/dev/null; echo ${{PIPESTATUS[0]}}'
        r = subprocess.run(cmd, shell=True, executable="/bin/bash", capture_output=True, text=True,
                           env=self.w.env(self.a.sid), cwd=str(self.w.cwd), timeout=60)
        return int(r.stdout.split()[-1]), (self.w.cwd / "err.txt").read_text(encoding="utf-8")

    def test_short_output_piped_open_binds(self):
        self.a.thread("checkpoint", stdin="## Goal\nshort\n")
        self.a.thread("detach")
        code, err = self.piped("open", "pipe")
        self.assertEqual(self.a.state()["thread"], "pipe")
        self.assertNotIn("Traceback", err)

    @unittest.expectedFailure  # defect: open prints the summary before bind(); a closed pipe raises BrokenPipeError there, so the session stays unbound (and a traceback is printed)
    def test_long_output_piped_open_still_binds(self):
        self.a.thread("checkpoint", stdin=LONG)
        self.a.thread("detach")
        code, err = self.piped("open", "pipe")
        self.assertEqual(self.a.state()["thread"], "pipe", err[-300:])

    @unittest.expectedFailure  # defect: a closed pipe ends open, grep, show and export in a BrokenPipeError traceback
    def test_long_output_piped_no_traceback(self):
        self.a.thread("checkpoint", stdin=LONG)
        for args in (("open", "pipe"), ("grep", "line"), ("show", "--last", "30"), ("export", "pipe")):
            code, err = self.piped(*args)
            self.assertNotIn("Traceback", err, args)


if __name__ == "__main__":
    unittest.main()
