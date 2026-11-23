"""Scenario 46 (own): the `.sessions` folder cannot be written for a while (a backup or sync tool, a
chmod by hand, THREADS_HOME restored read-only). Each hook returns 0 quickly instead of waiting for a
lock it can never make, errors.log says why, and once the folder is writable again the turn is
captured, once."""
import json
import os
import subprocess
import unittest

from .harness import World, hook_argv

WAIT = 10  # seconds; a hook that waits longer is killed by Claude Code and holds up every turn


class SessionsReadOnly(unittest.TestCase):
    def setUp(self):
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root writes read-only folders")
        self.w = World()
        self.addCleanup(self.w.close)
        self.s = self.w.session("aaaaaaaa-e2e")
        self.s.start()
        self.s.thread("new", "ro")
        self.s.turn("first ask", "first reply")
        self.s.stop()
        self.s.turn("second ask", "SECOND reply")
        self.s.end_turn()
        self.folder = self.w.home / ".sessions"

    @unittest.expectedFailure  # defect: locked() treats the PermissionError of O_CREAT|O_EXCL as a lock being deleted (Windows) and retries; stat() of the missing lock fails and it retries again, forever
    def test_hook_returns_and_capture_resumes(self):
        self.folder.chmod(0o555)
        try:
            d = json.dumps({"session_id": self.s.sid, "transcript_path": str(self.s.transcript),
                            "cwd": str(self.w.cwd), "hook_event_name": "Stop", "stop_hook_active": False})
            try:
                r = self.w.run(hook_argv("Stop"), self.s.sid, d, check=False, timeout=WAIT)
            except subprocess.TimeoutExpired:
                self.fail(f"the Stop hook is still waiting after {WAIT} s")
            self.assertEqual(r.code, 0, r)
            self.assertIn("PermissionError", self.w.errors())
        finally:
            self.folder.chmod(0o700)
        self.s.stop()
        log = self.w.log("ro")
        self.assertEqual(log.count("second ask"), 1)
        self.assertEqual(log.count("SECOND reply"), 1)


if __name__ == "__main__":
    unittest.main()
