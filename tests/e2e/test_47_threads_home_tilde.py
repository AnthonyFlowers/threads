"""Scenario 47 (own): THREADS_HOME set as `~/threads` where no shell expands it: the `env` block of
Claude Code's settings.json, a Windows user variable, a launchd plist. The threads must live under the
home folder, not in a folder literally named `~` inside the project (its repository, ADR 0001), and a
command run from a subfolder (the agent's shell moved) must see the same threads as the hook."""
import json
import subprocess
import sys
import unittest

from .harness import THREAD, World, hook_argv


class ThreadsHomeTilde(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.sid = "aaaaaaaa-e2e"
        self.s = self.w.session(self.sid)
        self.sub = self.w.cwd / "src"
        self.sub.mkdir()

    def run_in(self, cwd, argv, stdin=""):
        e = self.w.env(self.sid)
        e["THREADS_HOME"] = "~/threads"
        r = subprocess.run(argv, input=stdin.encode(), capture_output=True, env=e, cwd=str(cwd), timeout=60)
        return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")

    @unittest.expectedFailure  # defect: home() takes THREADS_HOME as given; `~` is not expanded, so the data goes to ./~/threads under each working folder
    def test_tilde_is_the_home_folder(self):
        code, out, err = self.run_in(self.w.cwd, [sys.executable, str(THREAD), "new", "tilde"])
        self.assertEqual(code, 0, err)
        self.s.turn("ask", "TILDE reply")
        self.s.end_turn()
        hook = json.dumps({"session_id": self.sid, "transcript_path": str(self.s.transcript),
                           "cwd": str(self.w.cwd), "hook_event_name": "Stop", "stop_hook_active": False})
        self.assertEqual(self.run_in(self.w.cwd, hook_argv("Stop"), hook)[0], 0)
        self.assertFalse((self.w.cwd / "~").exists(), "thread data inside the project folder")
        log = self.w.root / "home" / "threads" / "tilde" / "log.txt"
        self.assertIn("TILDE reply", log.read_text(encoding="utf-8") if log.exists() else "")
        code, out, err = self.run_in(self.sub, [sys.executable, str(THREAD), "list"])
        self.assertIn("tilde", out)


if __name__ == "__main__":
    unittest.main()
