"""Scenario 48 (own): a hook is killed after it appended the new entries but before it saved the
session's offset: Claude Code's hook timeout, the user quitting during the SessionEnd hook, a laptop
lid closed. The process is the real `thread hook`; a wrapper ends it with os._exit at that one point.
The next hook waits out the dead process's lock and must not log the turn a second time."""
import json
import subprocess
import sys
import unittest

from .harness import REPO, World

KILL = f"""
import os, sys
sys.path.insert(0, {str(REPO)!r})
import thread
done = []
real_append, real_write = thread.append, thread.write
def append(tid, text):
    real_append(tid, text)
    done.append(tid)
def write(path, text):
    if done and path.parent.name == ".sessions":
        os._exit(137)  # killed: the entries are in the log, the new offset is not saved
    real_write(path, text)
thread.append, thread.write = append, write
thread.main(["hook"])
"""


class KilledHook(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.s = self.w.session("aaaaaaaa-e2e")
        self.s.start()
        self.s.thread("new", "killed")
        self.s.turn("first ask", "first reply")
        self.s.stop()
        self.s.turn("second ask", "SECOND reply")
        self.s.end_turn()

    @unittest.expectedFailure  # defect: the offset is saved after the append, so a hook killed between the two leaves entries that the next capture appends again
    def test_turn_logged_once(self):
        d = json.dumps({"session_id": self.s.sid, "transcript_path": str(self.s.transcript),
                        "cwd": str(self.w.cwd), "hook_event_name": "SessionEnd", "reason": "other"})
        r = self.w.run([sys.executable, "-c", KILL], self.s.sid, d, check=False)
        self.assertEqual(r.code, 137, r)
        self.assertEqual(self.w.log("killed").count("SECOND reply"), 1)  # the kill came after the append
        self.s.start("resume")  # the session is resumed later; its hooks go on
        self.s.turn("third ask", "third reply")
        self.s.stop()
        log = self.w.log("killed")
        self.assertEqual(log.count("third reply"), 1)
        self.assertEqual(log.count("second ask"), 1)
        self.assertEqual(log.count("SECOND reply"), 1)


if __name__ == "__main__":
    unittest.main()
