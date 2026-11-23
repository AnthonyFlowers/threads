"""Scenario 23 (own): THREADS_HOME, CLAUDE_CONFIG_DIR, the project folder and the transcript folder
all under a path with spaces, non-ASCII letters and glob characters (`[x] * ?`). The hooks of
hooks.json capture, also when the hook gives no transcript_path and thread.py has to find the file."""
import json
import unittest

from .harness import World, hook_argv

PREFIX = "thread e2e [ü*?] 日本 "


class OddPaths(unittest.TestCase):
    def setUp(self):
        self.w = World(prefix=PREFIX)
        self.addCleanup(self.w.close)
        self.assertIn("[ü*?]", str(self.w.home))
        self.a = self.w.session("aaaaaaaa-e2e", project="-thread-e2e-[ü*?]-proj")
        self.assertIn("[ü*?]", str(self.a.transcript))
        self.a.start()

    def check(self, marker):
        log = self.w.log("odd-paths")
        for x in (f"{marker} ask", f"{marker} reply", f"{marker} out"):
            self.assertEqual(log.count(x), 1, x)
        self.assertIn(f"{marker} out", self.a.thread("grep", f"{marker} out").out)
        self.assertEqual(self.w.errors(), "")

    def test_capture_with_the_hook_path(self):
        self.a.thread("new", "odd", "paths")
        self.a.turn("one ask", "one reply", ("ls", "one out"))
        self.a.stop()
        self.check("one")

    def test_capture_when_thread_py_finds_the_transcript(self):
        self.a.thread("new", "odd", "paths")  # backfill: find_transcript (glob) under the odd folder
        self.a.turn("two ask", "two reply", ("ls", "two out"))
        self.a.end_turn()
        d = {"session_id": self.a.sid, "cwd": str(self.w.cwd), "hook_event_name": "Stop",
             "stop_hook_active": False}  # no transcript_path
        self.assertEqual(self.w.run(hook_argv("Stop"), self.a.sid, json.dumps(d)).code, 0)
        self.check("two")

    def test_session_start_hint_under_the_odd_folder(self):
        self.a.thread("new", "odd", "paths")
        out = self.w.session(project="-thread-e2e-[ü*?]-proj").start().out
        self.assertIn("Open threads for this folder: odd-paths", out)


if __name__ == "__main__":
    unittest.main()
