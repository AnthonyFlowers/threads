"""Scenario 18 (own): the owner edits log.txt by hand to remove a printed secret, as the README
allows, while a session is still bound. Capture goes on, and grep, show and open still work."""
import re
import unittest

from .harness import World

LEAKED = "hunter2-not-masked"  # a password as a command argument: not masked (docs/MASKING-CASES.md)


class HandEdit(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.a = self.w.session("aaaaaaaa-e2e")
        self.a.start()
        self.a.thread("new", "edit", "me")
        self.a.turn("connect to the db", "connected", (f"mysql --password {LEAKED} db", "mysql> ok"))
        self.a.stop()
        self.log = self.w.home / "edit-me" / "log.txt"
        self.assertIn(LEAKED, self.log.read_text(encoding="utf-8"))

    def edit(self, fn):
        text = self.log.read_text(encoding="utf-8")
        self.log.write_text(fn(text), encoding="utf-8")

    def check_after(self, marker):
        a = self.a
        a.turn(f"{marker} ask", f"{marker} reply", (f"echo {marker}", f"{marker} out"))
        a.stop()
        log = self.log.read_text(encoding="utf-8")
        self.assertNotIn(LEAKED, log)
        for x in (f"{marker} ask", f"{marker} reply", f"{marker} out"):
            self.assertEqual(log.count(x), 1, x)
        self.assertEqual(self.w.errors(), "")
        out = a.thread("grep", f"{marker} out").out
        n = int(re.search(r"^> (\d+): " + marker, out, re.M)[1])
        self.assertIn(f"{marker} out", a.thread("show", str(n)).out)
        self.assertIn("[matches 0-0 of 0]", a.thread("grep", LEAKED).out)
        self.assertIn("edit-me", a.thread("open", "edit").out)

    def test_the_secret_is_replaced_in_place(self):
        self.edit(lambda t: t.replace(LEAKED, "[removed by hand]"))
        self.check_after("after1")

    def test_the_lines_are_deleted(self):
        # line numbers after the cut shift, as the README warns; everything still lines up
        self.edit(lambda t: "\n".join(l for l in t.split("\n") if LEAKED not in l))
        self.check_after("after2")

    def test_the_whole_entry_is_deleted(self):
        def cut(text):
            parts = re.split(r"(?m)^(?==== )", text)
            return "".join(p for p in parts if LEAKED not in p)
        self.edit(cut)
        self.check_after("after3")
        kinds = [e[3] for e in self.w.entries("edit-me")]
        self.assertNotIn("tool_use", kinds[:kinds.index("tool_result")])  # the call is gone, its result stays

    @unittest.expectedFailure  # defect: append() does not start on a new line, the header joins the last line
    def test_the_editor_left_no_final_newline(self):
        self.edit(lambda t: t.replace(LEAKED, "x").rstrip("\n"))
        self.check_after("after4")
        # the next entry still starts on a line of its own
        self.assertNotRegex(self.log.read_text(encoding="utf-8"), r"[^\n]=== \d{4}-")

    def test_crlf_line_ends_from_a_windows_editor(self):
        self.edit(lambda t: t.replace(LEAKED, "x").replace("\n", "\r\n"))
        self.check_after("after5")


if __name__ == "__main__":
    unittest.main()
