"""Scenario 41 (own): a hook that fires inside a subagent (it carries `agent_id`) of a bound session.
With the main transcript as its transcript_path, nothing changes. A subagent's own file
(<sid>/subagents/agent-<id>.jsonl) holds lines with the parent's sessionId, so if a hook passes that
path, its length must not become the parent's offset (until 622980d it did: the parent's turns were
logged again, or the next ones skipped). Whether Claude Code passes that path is not verified."""
import json
import unittest

from .harness import World


class SubagentTranscript(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.s = self.w.session("aaaaaaaa-e2e")
        self.s.start()
        self.s.thread("new", "par")
        for i in range(6):
            self.s.turn(f"P{i} ask", f"P{i} reply", (f"echo {i}", f"o{i}"))
        self.s.stop()
        self.sub = self.s.transcript.parent / self.s.sid / "subagents" / "agent-abc123.jsonl"
        self.sub.parent.mkdir(parents=True)

    def subagent_lines(self, n):
        with open(self.sub, "a", encoding="utf-8") as f:
            for i in range(n):
                f.write(json.dumps({"parentUuid": None, "isSidechain": True, "sessionId": self.s.sid,
                                    "agentId": "abc123", "type": "user", "uuid": f"sub-{i}", "timestamp": self.w.tick(),
                                    "message": {"role": "user", "content": f"SUB{i} task"}}) + "\n")

    def said(self):
        return [e[4] for e in self.w.entries("par") if e[3] in ("user", "assistant")]

    def then_one_more_turn(self, **hook):
        self.s.hook("PreCompact", agent_id="abc123", agent_type="general-purpose", **hook)
        self.s.turn("P6 ask", "P6 reply")
        self.s.stop()
        self.assertEqual(self.w.errors(), "")
        return self.said()

    def test_subagent_hook_with_the_main_transcript(self):
        self.subagent_lines(3)
        said = self.then_one_more_turn()
        self.assertEqual(said, [f"P{i} {x}" for i in range(7) for x in ("ask", "reply")])

    def test_shorter_subagent_file_as_transcript_path(self):
        self.subagent_lines(3)
        said = self.then_one_more_turn(transcript_path=str(self.sub))
        self.assertEqual(said.count("P1 ask"), 1, said)

    def test_longer_subagent_file_as_transcript_path(self):
        # the next turn writes a queue line, the user line, the reply: an offset 2 past now skips the ask
        self.subagent_lines(len(self.s.transcript.read_text(encoding="utf-8").splitlines()) + 2)
        said = self.then_one_more_turn(transcript_path=str(self.sub))
        self.assertIn("P6 ask", said)
        self.assertNotIn("SUB0 task", said)


if __name__ == "__main__":
    unittest.main()
