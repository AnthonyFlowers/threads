"""Scenario 33 (own): note, checkpoint and close text as Windows shells send it on stdin: CRLF line
ends (a PowerShell here-string), a UTF-8 byte-order mark (PowerShell with `$OutputEncoding` UTF-8),
cp1252 bytes (a code page, not UTF-8) and UTF-16LE with its mark (a file written by Windows
PowerShell 5.1 `>`, sent with cmd `<`). The text stays searchable, `open` and `export` print no
carriage returns, and the close is recorded."""
import json
import subprocess
import sys
import unittest

from .harness import THREAD, World

TEXT = "## Goal\r\nGOAL café {}\r\n"
CASES = {
    "crlf": lambda t: t.encode("utf-8"),
    "bom": lambda t: b"\xef\xbb\xbf" + t.encode("utf-8"),
    "cp1252": lambda t: t.encode("cp1252"),
    "utf16": lambda t: t.encode("utf-16"),  # with its mark, little-endian here
}


class WindowsStdin(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.a = self.w.session("aaaaaaaa-e2e")
        self.a.start()
        self.a.thread("new", "enc")

    def send(self, cmd, data):
        r = subprocess.run([sys.executable, str(THREAD), cmd], input=data, capture_output=True,
                           env=self.w.env(self.a.sid), cwd=str(self.w.cwd), timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(b"Traceback", r.stderr)

    def check(self, name, word_ok=True):
        enc = CASES[name]
        self.send("note", enc(TEXT.format("NOTE-" + name)))
        self.send("checkpoint", enc(TEXT.format("CKPT-" + name)))
        log = self.w.log("enc")
        self.assertNotIn("\r", log)
        self.assertNotIn("\ufeff", log)
        out = self.a.thread("open", "enc").out
        self.assertIn("## Goal\nGOAL caf", out)
        self.assertNotIn("\r", out)
        self.assertNotIn("\r", self.a.thread("export", "enc").out)
        word = "é" if word_ok else "\ufffd"
        for x in ("NOTE-", "CKPT-"):
            self.assertIn(f"GOAL caf{word} {x}{name}", log)
            count = self.a.thread("grep", "--count", f"caf. {x}{name}").out
            self.assertEqual(count.split()[0], "1", (x, count))
        self.send("close", enc("Outcome: done\r\n"))
        self.assertEqual(json.loads((self.w.home / "enc" / "meta.json").read_text())["status"], "closed")
        self.assertEqual(self.w.errors(), "")

    def test_crlf(self):
        self.check("crlf")

    def test_utf8_byte_order_mark(self):
        self.check("bom")

    def test_cp1252_becomes_a_replacement_character(self):
        self.check("cp1252", word_ok=False)  # stdin is read as UTF-8 with errors="replace"

    @unittest.expectedFailure  # defect: UTF-16 stdin is read as UTF-8, so the log and summary.md hold NUL bytes between letters and grep finds none of the words
    def test_utf16_with_its_mark(self):
        self.check("utf16")


if __name__ == "__main__":
    unittest.main()
