"""Scenario 29 (own): every kind of transcript content the README names, through the real Stop
hook: thinking (with text, empty, redacted), images in a prompt and in a tool result, a prompt typed
while a turn runs (queued attachment), injected lines (isMeta, system, other attachments), a message
from another session, background-task notices and sidechain lines. Each lands under its documented
entry type or not at all; no image data is stored."""
import unittest

from .harness import World

B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"


class BlockTypes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        w = cls.w = World()
        s = cls.s = w.session("aaaaaaaa-e2e")
        s.start()
        s.thread("new", "blocks")
        img = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": B64}}
        s.write(s._line("user", {"role": "user", "content": [{"type": "text", "text": "PROMPT with picture"}, img]}))
        s.assistant({"type": "thinking", "thinking": "THINK visible", "signature": "sig1"},
                    {"type": "thinking", "thinking": "", "signature": "sig2"},
                    {"type": "redacted_thinking", "data": "ENCRYPTED-BLOB"})
        s.tool("Read", {"file_path": "/x/shot.png"}, [{"type": "text", "text": "RESULT text part"}, img])
        s.write(s._line("attachment", None, attachment={"type": "queued_command", "prompt": "QUEUED typed mid-turn"}))
        s.write(s._line("attachment", None, attachment={"type": "file", "content": "ATTACHED file body"}))
        s.write(s._line("user", {"role": "user", "content": "SKILL body injected"}, isMeta=True))
        s.write({"type": "system", "subtype": "informational", "content": "SYSTEM line", "sessionId": s.sid,
                 "uuid": "sys-1", "timestamp": w.tick()})
        s.user("Another Claude session sent a message: CROSS report text")
        s.user("<task-notification>TASK bg done</task-notification>")
        s.user("<task-notification>AGENT done<subagent_tokens>12</subagent_tokens></task-notification>")
        s.write(s._line("assistant", {"role": "assistant", "content": [{"type": "text", "text": "SIDECHAIN step"}]},
                        isSidechain=True))
        s.assistant("REPLY final")
        s.stop()
        cls.entries = w.entries("blocks")
        cls.log = w.log("blocks")

    @classmethod
    def tearDownClass(cls):
        cls.w.close()

    def kind_of(self, text):
        hits = [e[3] for e in self.entries if text in e[4]]
        self.assertEqual(len(hits), 1, (text, hits))
        return hits[0]

    def test_each_block_under_its_entry_type(self):
        for text, kind in (("PROMPT with picture", "user"), ("THINK visible", "thinking"),
                           ("RESULT text part", "tool_result"), ("QUEUED typed mid-turn", "user"),
                           ("CROSS report text", "subagent"), ("TASK bg done", "notification"),
                           ("AGENT done", "subagent"), ("REPLY final", "assistant")):
            self.assertEqual(self.kind_of(text), kind, text)
        self.assertIn("file_path: /x/shot.png", self.log)

    def test_images_and_redacted_thinking_are_markers(self):
        self.assertNotIn(B64, self.log)
        self.assertNotIn("ENCRYPTED-BLOB", self.log)
        self.assertNotIn("sig1", self.log)
        bodies = [e[4] for e in self.entries]
        i = bodies.index("PROMPT with picture")  # in a prompt each block is an entry of its own
        self.assertEqual((bodies[i + 1], self.entries[i + 1][3]), ("[image]", "user"))
        self.assertIn("RESULT text part\n[image]", bodies)
        self.assertIn("[redacted_thinking]", bodies)

    def test_injected_and_sidechain_lines_are_left_out(self):
        for x in ("ATTACHED file body", "SKILL body injected", "SYSTEM line", "SIDECHAIN step"):
            self.assertNotIn(x, self.log)
        self.assertEqual([e[4] for e in self.entries if e[3] == "thinking"], ["THINK visible"])  # the empty one too
        self.assertNotIn("capture skipped", self.log)
        self.assertEqual(self.w.errors(), "")

    def test_grep_and_open_see_them(self):
        self.assertIn("QUEUED typed mid-turn", self.s.thread("grep", "QUEUED").out)
        out = self.s.thread("open", "blocks").out
        self.assertIn("1 thinking", out)
        self.assertIn("REPLY final", out)
        self.assertIn("QUEUED typed mid-turn", out)  # a user message: among the latest messages


if __name__ == "__main__":
    unittest.main()
