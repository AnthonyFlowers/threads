"""Scenario 14: made-up secrets of every shape docs/LIMITS.md lists, sent through every write path,
never reach log.txt or summary.md; grep's line numbers still work with `thread show`; a masker that
fails does not lose the write."""
import json
import re
import sys
import unittest

from .harness import REPO, World

# every secret below is made up; each value carries "SV" + a number, so a leak is easy to find
GH = "ghp_" + "Sv01" * 9
SECRETS = (
    "GH_TOKEN=SV01aa", "export MY_SECRET=SV02bb", "db_password: SV03cc", "PASSWD = 'SV04 dd'",
    '{"api_key": "SV05ee"}', "APIKEY=SV06ff", "api-key: SV07gg", "AWS_ACCESS_KEY_ID=SV08hh",
    "ssl_private_key: SV09ii", "CREDENTIALS=SV10jj", "SIGNING_KEY=SV11kk", "BASIC_AUTH: SV12ll",
    "Authorization: Bearer SV13" + "m" * 16, "key sk-SV14" + "n" * 20, GH, "gho_SV16" + "o" * 20,
    "ghs_SV17" + "p" * 20, "github_pat_SV18" + "q" * 20, "xoxb-SV19-" + "r" * 10,
    "AKIASV20SSSSSSSSSSSS",
)
PEM = "-----BEGIN RSA PRIVATE KEY-----\nSV21tttt\nSV22uuuu\n-----END RSA PRIVATE KEY-----"
PGP = "-----BEGIN PGP PRIVATE KEY BLOCK-----\nSV23vvvv\n-----END PGP PRIVATE KEY BLOCK-----"  # since 0fad0fb
LEAK = re.compile(r"SV\d\d|Sv01")


def blob(tag):
    """All shapes, one per line, a PEM and a PGP block, then a plain line that grep can find."""
    return "\n".join((f"{tag} start",) + SECRETS + (PEM, PGP, f"{tag} after the key"))


class Masking(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.a = self.w.session("aaaaaaaa-e2e")
        self.a.start()
        self.a.thread("new", "masked", "work")

    def stored(self, tid="masked-work"):
        summary = self.w.home / tid / "summary.md"
        return self.w.log(tid) + (summary.read_text(encoding="utf-8") if summary.exists() else "")

    def assert_clean(self, *tags, tid="masked-work"):
        text = self.stored(tid)
        self.assertEqual(LEAK.findall(text), [])
        for tag in tags:
            self.assertIn(f"{tag} after the key", text, tag)  # the write happened

    def a_turn(self, tag):
        """One turn with the blob in the ask, a tool call, its result and the reply."""
        a = self.a
        a.user(blob(f"{tag}-user"))
        a.bash("deploy --env\n" + blob(f"{tag}-cmd"), blob(f"{tag}-out"))
        a.assistant(blob(f"{tag}-reply"))

    def test_turn_end_capture(self):
        self.a_turn("T1")
        self.a.stop()
        self.assert_clean("T1-user", "T1-cmd", "T1-out", "T1-reply")
        # an Agent call's result and a structured (list) tool result take the same path
        self.a.tool("Agent", {"prompt": blob("T2-prompt")}, [{"type": "text", "text": blob("T2-report")}])
        self.a.stop()
        self.assert_clean("T2-prompt", "T2-report")
        self.assertEqual(self.w.errors(), "")

    def test_recovery_at_open_and_at_close(self):
        self.a_turn("R1")  # no Stop: the session ends without a capture
        b = self.w.session("bbbbbbbb-e2e")
        out = b.thread("open", "masked").out
        self.assertIn("recovered", out)
        self.assertEqual(LEAK.findall(out), [])  # the latest messages printed come from the stored text
        self.assert_clean("R1-user", "R1-cmd", "R1-out", "R1-reply")
        b.stop()
        self.a_turn("R2")  # the first session works on after b's open, and again ends without a capture
        out = b.thread("close", "-t", "masked", stdin="Outcome: done\n").out
        self.assertIn("recovered", out)
        self.assert_clean("R2-user", "R2-cmd", "R2-out", "R2-reply")

    def test_note_checkpoint_close_summary(self):
        a = self.a
        a.thread("note", stdin=blob("N1") + "\n")
        a.thread("checkpoint", stdin="## Progress\n" + blob("C1") + "\n")
        summary = (self.w.home / "masked-work" / "summary.md").read_text(encoding="utf-8")
        self.assertIn("C1 after the key", summary)
        self.assertEqual(LEAK.findall(summary), [])
        out = a.thread("open", "masked").out  # the summary as printed is the masked one
        self.assertEqual(LEAK.findall(out), [])
        a.thread("close", stdin="Outcome: done\n" + blob("X1") + "\n")
        self.assert_clean("N1", "C1", "X1")
        a.thread("note", "-t", "masked", stdin=blob("N2") + "\n")  # a note on a closed thread
        self.assert_clean("N2")
        self.assertEqual(LEAK.findall(self.w.thread("export", "masked").out), [])

    def test_compaction(self):
        a = self.a
        a.user(blob("K1"))
        a.hook("PreCompact")
        a.compaction("Summary of the conversation:\n" + blob("K2"))
        a.start("compact")
        a.stop()
        self.assert_clean("K1", "K2")
        self.assertIn("compaction", [e[3] for e in self.w.entries("masked-work")])

    def test_grep_line_numbers_work_with_show(self):
        # masking keeps the line count, so a line number grep prints after a PEM block (lines
        # replaced) and after many masked lines points at the same line in `thread show`
        a = self.a
        self.a_turn("G1")
        a.stop()
        a.thread("note", stdin=blob("G2") + "\n")
        lines = self.w.log("masked-work").splitlines()
        for tag in ("G1-user", "G1-out", "G1-reply", "G2"):
            out = a.thread("grep", f"{tag} after the key").out
            n = int(re.search(r"^> (\d+): " + re.escape(f"{tag} after the key"), out, re.M)[1])
            self.assertIn(f"{tag} after the key", lines[n - 1], (tag, n, out))
            shown = a.thread("show", str(n)).out
            self.assertIn(f"{tag} after the key", shown)
            self.assertIn(f"{tag} start", shown)  # the whole entry, from its first line
            self.assertEqual(LEAK.findall(shown), [])
        self.assertIn("[matches 0-0 of 0]", a.thread("grep", "SV0").out)  # a masked value is not found

    def test_a_failing_masker_does_not_lose_the_write(self):
        broken = ("import sys; sys.path.insert(0, %r); import thread; "
                  "thread._mask = lambda t: 1 / 0; thread.main()" % str(REPO))
        hook = json.dumps({"session_id": self.a.sid, "transcript_path": str(self.a.transcript),
                           "cwd": str(self.w.cwd), "hook_event_name": "Stop", "stop_hook_active": False})

        def run(*args, stdin=""):
            r = self.w.run([sys.executable, "-c", broken, *args], self.a.sid, stdin)
            self.assertEqual(r.code, 0, r)
            return r

        self.a.user("captured anyway TOKEN=SV90zz")
        self.a.end_turn()
        run("hook", stdin=hook)
        run("note", stdin="noted anyway\n")
        run("checkpoint", stdin="summed anyway\n")
        log = self.w.log("masked-work")
        for text in ("captured anyway TOKEN=SV90zz", "noted anyway", "summed anyway"):
            self.assertIn(text, log)  # stored as it is: unmasked, but not lost
        self.assertEqual((self.w.home / "masked-work" / "summary.md").read_text(encoding="utf-8"),
                         "summed anyway\n")
        self.assertEqual(self.w.errors(), "")  # mask() swallows the error; nothing is reported


if __name__ == "__main__":
    unittest.main()
