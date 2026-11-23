"""Scenario 20 (own): the hook's transcript_path is missing, empty, wrong, a folder, or another
session's file. The hook never fails, the session's own lines reach its thread exactly once, and no
line of another session gets in."""
import json
import unittest

from .harness import World, hook_argv


class TranscriptPath(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.a = self.w.session("aaaaaaaa-e2e")
        self.a.start()
        self.a.thread("new", "path", "test")
        self.a.turn("first ask", "first reply", ("echo one", "one out"))
        self.a.stop()

    def stop_with(self, **payload):
        """A Stop hook for session a with transcript_path replaced (None: the key left out)."""
        self.a.end_turn()
        d = {"session_id": self.a.sid, "transcript_path": str(self.a.transcript), "cwd": str(self.w.cwd),
             "hook_event_name": "Stop", "stop_hook_active": False, **payload}
        if d["transcript_path"] is None:
            del d["transcript_path"]
        r = self.w.run(hook_argv("Stop"), self.a.sid, json.dumps(d))
        self.assertEqual(r.code, 0, r)  # a hook must never fail the session
        return r

    def assert_once(self, *texts):
        log = self.w.log("path-test")
        for x in ("first ask", "first reply", "one out") + texts:
            self.assertEqual(log.count(x), 1, x)

    def test_missing_or_empty_path_falls_back_to_the_session_file(self):
        for n, path in enumerate((None, "")):
            self.a.turn(f"ask {n}", f"reply {n}", (f"echo {n}", f"out {n}"))
            self.stop_with(transcript_path=path)
            self.assert_once(f"ask {n}", f"reply {n}", f"out {n}")
        self.assertEqual(self.w.errors(), "")

    def test_a_path_that_does_not_exist_loses_nothing(self):
        self.a.turn("second ask", "second reply")
        self.stop_with(transcript_path=str(self.w.root / "gone" / "x.jsonl"))
        self.a.turn("third ask", "third reply")
        self.a.stop()  # the right path again: both turns arrive, once
        self.assert_once("second ask", "second reply", "third ask", "third reply")
        self.assertEqual(self.w.errors(), "")

    def test_a_folder_is_an_error_in_the_log_not_in_the_session(self):
        self.a.turn("second ask", "second reply")
        self.stop_with(transcript_path=str(self.w.root))
        self.assertIn("Error", self.w.errors())  # IsADirectoryError or PermissionError, written to errors.log
        self.a.stop()
        self.assert_once("second ask", "second reply")
        self.assertEqual(self.a.thread("list").out.split()[0], "*")  # still bound

    # defect: its lines are dropped (sessionId), but a's offset is set to that file's length, so a's next
    # capture repeats lines (here: offset past a's end, reset to 0) or skips them (offset inside a)
    @unittest.expectedFailure
    def test_another_sessions_file_is_not_captured(self):
        b = self.w.session("bbbbbbbb-e2e")
        for i in range(6):
            b.turn(f"b ask {i}", f"b reply {i}")
        self.a.turn("second ask", "second reply")
        self.stop_with(transcript_path=str(b.transcript))
        self.a.turn("third ask", "third reply")
        self.a.stop()
        self.assertNotIn("b ask", self.w.log("path-test"))
        self.assert_once("second ask", "second reply", "third ask", "third reply")


if __name__ == "__main__":
    unittest.main()
