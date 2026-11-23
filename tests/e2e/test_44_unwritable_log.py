"""Scenario 44 (own): the bound thread's log cannot be written for a while: made read-only (a backup
tool, a sync client, a chmod by hand), or the disk fills in the middle of an entry. Every hook still
returns 0 and errors.log says why; once the log is writable again the turn is captured, once."""
import json
import os
import subprocess
import unittest

from .harness import World, hook_argv

try:
    import resource
except ImportError:  # Windows
    resource = None

REPLY = "REPLY-" + "r" * 20000 + "-END"


class UnwritableLog(unittest.TestCase):
    def setUp(self):
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root writes read-only files")
        self.w = World()
        self.addCleanup(self.w.close)
        self.s = self.w.session("aaaaaaaa-e2e")
        self.s.start()
        self.s.thread("new", "disk")
        self.s.turn("first ask", "first reply")
        self.s.stop()
        self.log = self.w.home / "disk" / "log.txt"
        self.s.turn("second ask", REPLY)
        self.s.end_turn()

    def stop_data(self):
        return json.dumps({"session_id": self.s.sid, "transcript_path": str(self.s.transcript),
                           "cwd": str(self.w.cwd), "hook_event_name": "Stop", "stop_hook_active": False})

    def assert_once(self):
        self.s.stop()  # writable again: the next Stop hook takes what the failed one could not
        log = self.w.log("disk")
        self.assertEqual(log.count("second ask"), 1, log[-3000:])
        self.assertEqual(log.count("REPLY-"), 1)
        self.assertIn(REPLY, log)
        bodies = [e[4] for e in self.w.entries("disk")]
        self.assertEqual(sum(REPLY in b for b in bodies), 1)
        self.assertEqual(sum("REPLY-" in b for b in bodies), 1, "a cut copy of the entry is in the log")

    def test_read_only_log(self):
        self.log.chmod(0o444)
        try:
            r = self.w.run(hook_argv("Stop"), self.s.sid, self.stop_data(), check=False)
            self.assertEqual(r.code, 0, r)
            self.assertIn("PermissionError", self.w.errors())
            self.assertNotIn("second ask", self.log.read_text(encoding="utf-8"))
        finally:
            self.log.chmod(0o600)
        self.assert_once()

    @unittest.skipIf(resource is None, "no RLIMIT_FSIZE")
    @unittest.expectedFailure  # defect: append writes part of the entry before the disk is full, the offset stays, and the next capture appends the whole entry again after the cut copy
    def test_disk_full_in_the_middle_of_an_entry(self):
        limit = self.log.stat().st_size + 5000  # the second turn's entries are > 20 kB: cut inside REPLY

        def full():  # a file size limit fails a write past it as a full disk does (EFBIG; Python ignores SIGXFSZ)
            resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))

        r = subprocess.run(hook_argv("Stop"), input=self.stop_data().encode(), capture_output=True,
                           env=self.w.env(self.s.sid), cwd=str(self.w.cwd), preexec_fn=full, timeout=60)
        self.assertEqual(r.returncode, 0, r)
        self.assertIn("File too large", self.w.errors())
        cut = self.w.log("disk")  # the cut is real: part of the reply was written (macOS may pass the limit)
        self.assertIn("REPLY-", cut)
        self.assertNotIn("-END", cut)
        self.assert_once()


if __name__ == "__main__":
    unittest.main()
