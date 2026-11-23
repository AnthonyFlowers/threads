"""Scenario 43 (own): a lock file dated in the future: the clock stepped back (an NTP correction after
sleep, a VM resumed) while a process that held it was killed, or THREADS_HOME was copied from a machine
whose clock is ahead. A lock older than 5 s counts as left by a dead process; one from the future
never gets old, so the next hook or command must not wait for it until the clock catches up."""
import json
import os
import subprocess
import sys
import time
import unittest

from .harness import THREAD, World, hook_argv

WAIT = 9  # seconds: the 5 s stale age and a margin
AHEAD = 3600


class FutureLock(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.s = self.w.session("aaaaaaaa-e2e")
        self.s.start()
        self.s.thread("new", "clock")
        self.s.turn("ask", "AFTER reply")

    def future(self, lock):
        lock.touch()
        t = time.time() + AHEAD
        os.utime(lock, (t, t))

    def returns(self, argv, stdin):
        try:
            return self.w.run(argv, self.s.sid, stdin, check=False, timeout=WAIT)
        except subprocess.TimeoutExpired:
            self.fail(f"{argv[1:]} still waiting on the lock after {WAIT} s")

    @unittest.expectedFailure  # defect: locked() removes a lock only when time.time() - mtime > 5, so a lock dated in the future makes every hook and command of the session wait until the clock reaches it
    def test_session_lock_from_the_future(self):
        self.future(self.w.home / ".sessions" / f"{self.s.sid}.lock")
        self.s.end_turn()
        d = json.dumps({"session_id": self.s.sid, "transcript_path": str(self.s.transcript),
                        "cwd": str(self.w.cwd), "hook_event_name": "Stop"})
        self.assertEqual(self.returns(hook_argv("Stop"), d).code, 0)
        self.assertIn("AFTER reply", self.w.log("clock"))

    @unittest.expectedFailure  # defect: the same test on the thread's own lock: checkpoint and close wait for it
    def test_thread_lock_from_the_future(self):
        self.future(self.w.home / "clock" / ".lock")
        r = self.returns([sys.executable, str(THREAD), "checkpoint"], "## Next steps\n1. go on\n")
        self.assertEqual(r.code, 0, r)


if __name__ == "__main__":
    unittest.main()
