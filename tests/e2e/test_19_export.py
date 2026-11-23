"""Scenario 19 (own): `thread export` hands a thread to someone else. Its notes hold text that looks
like log headers, a grep excerpt, key blocks, markdown headings and code fences. The export keeps
every note whole and in order, leaks no key, and leaves the exported thread's log as it was."""
import re
import unittest

from .harness import World

PASTED = ("the grep showed it:\n"
          "billing-null:3  === 2026-11-23T13:29:00Z 4f2a91c0 note ===\n"
          "> 4: the retry timeout was raised to 30 s\n"
          "=== 2026-11-23T13:29:00Z 4f2a91c0 note ===\n"
          "so the timeout is 30 s")
KEYS = ("rotate the deploy key\n"
        "-----BEGIN OPENSSH PRIVATE KEY-----\nKX01aaaa\nKX02bbbb\n-----END OPENSSH PRIVATE KEY-----\n"
        "-----BEGIN PGP PRIVATE KEY BLOCK-----\nKX03cccc\n-----END PGP PRIVATE KEY BLOCK-----\n"
        "both rotated")
MARKDOWN = ("decision: keep the retry\n\n## Notes\n\n```\n- not an item\n```\n# not a title\nend of decision")
NOTES = (PASTED, KEYS, MARKDOWN)
ITEM = re.compile(r"^- \d{4}-\d\d-\d\dT[0-9:.]+Z: ", re.M)


class Export(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.a = self.w.session("aaaaaaaa-e2e")
        self.a.start()
        self.a.thread("new", "billing", "null")
        self.a.thread("checkpoint", stdin="## Goal\nfix the null currency\n## Next steps\n1. retry")
        for text in NOTES:
            self.a.thread("note", stdin=text)
        self.a.stop()
        self.log = self.w.home / "billing-null" / "log.txt"

    def notes_part(self, out):
        return out[out.rindex("\n## Notes\n") + len("\n## Notes\n"):]

    def test_every_note_whole_in_order_and_no_key(self):
        before = self.log.read_bytes()
        out = self.w.thread("export", "billing-null").out
        self.assertEqual(self.log.read_bytes(), before)  # export writes nothing
        self.assertTrue(out.startswith("# billing null\n\n`billing-null` · kind: - · status: open"), out)
        self.assertIn("## Summary\n\n## Goal\nfix the null currency", out)
        self.assertEqual(re.findall(r"KX\d\d", out), [])
        self.assertEqual(len(ITEM.findall(out)), 3)
        # each note is one entry: the header-like lines did not split it
        self.assertEqual([e[3] for e in self.w.entries("billing-null")].count("note"), 3)
        pos = 0
        for text in NOTES:
            for line in text.split("\n"):
                if re.fullmatch(r"KX\d\d\w+", line):
                    line = "[redacted]"
                elif line.startswith("=== "):
                    line = " " + line  # stored indented, so it cannot pass for a header
                if line:
                    pos = out.index(line, pos)

    def test_export_from_a_session_bound_to_another_thread(self):
        b = self.w.session("bbbbbbbb-e2e")
        b.start()
        b.thread("new", "other", "work")
        before = self.log.read_bytes()
        out = b.thread("export", "billing").out  # a prefix is enough
        b.bash("thread export billing", out)
        b.stop()
        self.assertEqual(self.log.read_bytes(), before)
        other = self.w.log("other-work")
        self.assertIn("so the timeout is 30 s", other)  # captured into the session's own thread, as LIMITS.md says
        self.assertEqual(re.findall(r"KX\d\d", other), [])
        self.assertEqual(self.w.errors(), "")

    def test_closed_thread_exports_notes_added_after_the_close(self):
        self.a.thread("close", stdin="Outcome: done\nretry kept")
        self.w.thread("note", "-t", "billing-null", stdin="late finding after the close")
        out = self.w.thread("export", "billing-null").out
        self.assertIn("status: closed", out)
        self.assertIn("## Summary\n\nOutcome: done", out)
        self.assertTrue(self.notes_part(out).rstrip().endswith("late finding after the close"), out)
        self.assertEqual(len(ITEM.findall(out)), 4)

    @unittest.expectedFailure  # defect: a note's later lines are not indented, so they leave its list item
    def test_a_note_stays_inside_its_list_item(self):
        out = self.notes_part(self.w.thread("export", "billing-null").out)
        loose = [l for l in out.split("\n") if l and not ITEM.match(l) and not l.startswith((" ", "\t"))]
        self.assertEqual(loose, [])  # here `## Notes` and `# not a title` become headings of the export


if __name__ == "__main__":
    unittest.main()
