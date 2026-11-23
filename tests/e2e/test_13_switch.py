"""Scenario 13 (own): the agent switches threads in the middle of a turn (`thread open`/`new` as a tool
call). What the transcript held at the switch goes to the old thread, the rest to the new one, once."""
import shutil
import unittest
from datetime import datetime, timedelta, timezone

from .harness import World


class Switch(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.s = self.w.session("aaaaaaaa-e2e")
        self.s.start()
        self.s.thread("new", "alpha")
        self.s.turn("alpha ask", "alpha reply", ("make", "alpha built"))
        self.s.stop()
        self.w.thread("new", "beta")  # made elsewhere, so this session is not bound to it

    def switch(self, *args):
        """Mid-turn: the tool_use line is in the transcript before the command runs, its result after."""
        self.s.calls += 1
        cid = f"toolu_switch_{self.s.calls}"
        self.s.assistant({"type": "tool_use", "id": cid, "name": "Bash",
                          "input": {"command": "thread " + " ".join(args)}})
        self.s.thread(*args)
        # a fixed result: open's real output repeats the thread's latest messages, which would skew counts
        self.s.write(self.s._line("user", {"role": "user", "content": [
            {"tool_use_id": cid, "type": "tool_result", "content": "bound"}]}))

    def count(self, tid, text):
        return self.w.log(tid).count(text)

    def test_mid_turn_switch_splits_the_turn(self):
        self.s.user("switch ask")
        self.s.bash("ls", "before switch out")
        self.switch("open", "beta")
        self.s.bash("pwd", "after switch out")
        self.s.assistant("switched reply")
        self.s.stop()
        for x in ("switch ask", "before switch out", "command: thread open beta"):
            self.assertEqual((self.count("alpha", x), self.count("beta", x)), (1, 0), x)
        for x in ("after switch out", "switched reply"):
            self.assertEqual((self.count("alpha", x), self.count("beta", x)), (0, 1), x)
        self.assertEqual(self.count("beta", "alpha ask"), 0)
        self.assertEqual(self.s.state()["thread"], "beta")

    def test_switch_back_and_forth_and_new(self):
        for i, args in enumerate([("open", "beta"), ("open", "alpha"), ("new", "gamma"), ("open", "alpha")]):
            self.s.user(f"ask {i}x")
            self.switch(*args)
            self.s.assistant(f"reply {i}x")
            self.s.stop()
        # turn i's ask goes to the thread before its switch, its reply to the one after
        where = ["alpha", "beta", "alpha", "gamma", "alpha"]
        for i in range(4):
            for text, tid in ((f"ask {i}x", where[i]), (f"reply {i}x", where[i + 1])):
                counts = {t: self.count(t, text) for t in ("alpha", "beta", "gamma")}
                self.assertEqual(counts, {t: int(t == tid) for t in counts}, text)
        self.assertEqual(self.count("gamma", "alpha ask"), 0)  # `new` in a bound session: no backfill
        self.assertEqual(self.count("alpha", "alpha ask"), 1)

    def test_switch_without_a_findable_transcript_loses_the_old_threads_tail(self):
        # documented limit (LIMITS.md): the file is not under CLAUDE_CONFIG_DIR/projects at the switch
        moved = self.w.root / "elsewhere" / self.s.transcript.name
        moved.parent.mkdir()
        shutil.move(str(self.s.transcript), str(moved))
        self.s.transcript = moved  # hooks still get its path
        self.s.user("lost ask")
        self.switch("open", "beta")
        self.w._clock = datetime.now(timezone.utc) + timedelta(seconds=5)  # lines after the switch
        self.s.assistant("kept reply")
        self.s.stop()
        self.assertEqual((self.count("alpha", "lost ask"), self.count("beta", "lost ask")), (0, 0))
        self.assertEqual((self.count("alpha", "kept reply"), self.count("beta", "kept reply")), (0, 1))
        self.assertEqual(self.count("alpha", "alpha ask"), 1)


if __name__ == "__main__":
    unittest.main()
