"""Scenario 1: the harness drives thread.py as Claude Code does, inside its own temp folder."""
import unittest

from .harness import HOOKS, World, hook_argv


class Harness(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)

    def test_every_hook_event_runs_thread_hook(self):
        self.assertEqual(set(HOOKS), {"Stop", "StopFailure", "PreCompact", "SessionEnd", "SessionStart"})
        for ev in HOOKS:
            self.assertEqual(hook_argv(ev)[-1], "hook")

    def test_environment_stays_in_the_temp_folder(self):
        e = self.w.env("e2e-x")
        for k in ("THREADS_HOME", "CLAUDE_CONFIG_DIR", "HOME"):
            self.assertTrue(e[k].startswith(str(self.w.root)), k)
        self.assertNotIn("CLAUDE_CODE_SESSION_ID", self.w.env())

    def test_a_session_turn_is_captured_through_the_hooks(self):
        s = self.w.session()
        self.assertEqual(s.start().out, "")  # no thread yet: the start hook says nothing
        s.turn("please start", "on it", ("ls", "a.txt"))
        out = s.thread("new", "Harness", "check", "--kind", "feature").out
        self.assertIn("created thread harness-check", out)
        self.assertIn("4 earlier transcript lines", out)  # user, tool_use, tool_result, reply
        self.assertIn("This session is captured", s.start("resume").out)
        s.turn("next", "done", ("git status", "clean"))
        s.stop()
        s.hook("SessionEnd")
        kinds = [e[3] for e in self.w.entries("harness-check")]
        self.assertEqual(kinds, ["user", "tool_use", "tool_result", "assistant", "event",
                                 "user", "tool_use", "tool_result", "assistant"])
        self.assertTrue(all(e[2] == s.sid[:8] for e in self.w.entries("harness-check") if e[3] != "event"))
        self.assertIn("command: git status", self.w.log("harness-check"))
        self.assertEqual(self.w.errors(), "")
        self.assertEqual(s.state()["thread"], "harness-check")

    def test_no_session_id_binds_nothing(self):
        out = self.w.thread("new", "loose").out
        self.assertIn("no Claude Code session id", out)
        self.assertFalse((self.w.home / ".sessions").exists())


if __name__ == "__main__":
    unittest.main()
