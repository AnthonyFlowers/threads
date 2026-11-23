"""Scenario 5: a compaction in the middle of a turn loses nothing and doubles nothing."""
import json
import unittest

from .harness import World

ITEMS = ("ask before", "cmd one", "out one", "cmd two", "out two", "cmd three", "out three", "reply after")


class Compaction(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.s = self.w.session("cccccccc-e2e")
        self.s.start()
        self.s.thread("new", "compact", "work")
        self.s.thread("checkpoint", stdin="## Goal\nsurvive compaction\n")

    def finish(self):
        s = self.s
        out = s.start("compact").out  # the session-start hook Claude Code runs after compacting
        self.assertIn("Active thread: compact-work", out)
        self.assertIn("survive compaction", out)
        s.bash("cmd three", "out three")
        s.assistant("reply after")
        s.stop()
        log = self.w.log("compact-work")
        for x in ITEMS:
            self.assertEqual(log.count(x), 1, x)
        self.assertEqual(log.count("THE COMPACT SUMMARY"), 1)
        kinds = [e[3] for e in self.w.entries("compact-work") if e[3] not in ("event", "checkpoint")]
        self.assertEqual(kinds, ["user"] + ["tool_use", "tool_result"] * 2 + ["compaction"]
                         + ["tool_use", "tool_result", "assistant"])
        self.assertEqual(self.w.errors(), "")
        return out

    def test_precompact_hook_mid_turn(self):
        s = self.s
        s.user("ask before")
        s.bash("cmd one", "out one")
        s.bash("cmd two", "out two")
        s.hook("PreCompact")
        s.compaction("THE COMPACT SUMMARY of the conversation")
        out = self.finish()
        self.assertIn("6 entries (2 tool_use, 2 tool_result, 1 user, 1 compaction) were logged after this summary", out)

    def test_half_written_line_at_precompact(self):
        s = self.s
        s.user("ask before")
        s.bash("cmd one", "out one")
        # the second call's result is still being written when the hook reads the file
        s.assistant({"type": "tool_use", "id": "toolu_two", "name": "Bash", "input": {"command": "cmd two"}})
        line = json.dumps(s._line("user", {"role": "user", "content": [
            {"tool_use_id": "toolu_two", "type": "tool_result", "content": "out two"}]}))
        s.write(raw=line[:40].encode())
        s.hook("PreCompact")
        self.assertNotIn("out two", self.w.log("compact-work"))
        s.write(raw=(line[40:] + "\n").encode())
        s.compaction("THE COMPACT SUMMARY of the conversation")
        self.finish()

    def test_no_precompact_hook(self):
        # manual /compact in a setup without the PreCompact hook: the session start still takes all
        s = self.s
        s.user("ask before")
        s.bash("cmd one", "out one")
        s.bash("cmd two", "out two")
        s.compaction("THE COMPACT SUMMARY of the conversation")
        self.finish()

    def test_two_compactions_in_one_turn(self):
        s = self.s
        s.user("ask before")
        s.bash("cmd one", "out one")
        s.hook("PreCompact")
        s.compaction("first summary")
        s.start("compact")
        s.bash("cmd two", "out two")
        s.hook("PreCompact")
        s.compaction("THE COMPACT SUMMARY of the conversation")
        s.start("compact")
        s.stop()
        log = self.w.log("compact-work")
        for x in ITEMS[:5] + ("first summary", "THE COMPACT SUMMARY"):
            self.assertEqual(log.count(x), 1, x)


if __name__ == "__main__":
    unittest.main()
