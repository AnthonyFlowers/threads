import contextlib
import importlib.util
import io
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import thread  # noqa: E402

spec = importlib.util.spec_from_file_location("digest", ROOT / "skill" / "thread-review" / "digest.py")
digest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(digest)

DAY = 86400


class DigestCase(unittest.TestCase):
    """Threads are made through the real thread.py, so a change of the log format fails here."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        transcript = root / "claude" / "projects" / "p" / "sess-1.jsonl"
        transcript.parent.mkdir(parents=True)
        transcript.write_text("")
        self.env = {"THREADS_HOME": str(root / "threads"), "CLAUDE_CONFIG_DIR": str(root / "claude"),
                    "CLAUDE_CODE_SESSION_ID": "sess-1", "HOME": str(root / "home"), "USERPROFILE": str(root / "home")}
        self.old = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)

    def tearDown(self):
        for k, v in self.old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        self.tmp.cleanup()

    def cli(self, *argv, stdin=""):
        old = sys.stdin
        sys.stdin = io.StringIO(stdin)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                thread.main(list(argv))
        finally:
            sys.stdin = old

    def block(self, tid, days=0):
        return digest.digest(tid, time.time() + days * DAY)[2]

    def flags(self, tid, days=0):
        return self.block(tid, days).splitlines()[0].split("flags: ")[1].split()

    def test_flags_sections_and_read_only(self):
        self.cli("new", "alpha one", "--kind", "feature")
        self.cli("new", "beta two", "--kind", "bug")
        self.cli("checkpoint", stdin="## Progress\nhalf\n## Next steps\n1. do the thing\n"
                                     "## Open questions\n- owner: yes or no?\n")
        self.assertEqual(self.flags("beta-two"), ["none"])
        for i in range(digest.STALE + 1):
            self.cli("note", stdin=f"finding {i}")
        self.cli("new", "gamma three")
        self.cli("close", stdin="Outcome: done - in commit abc1234\nmore")

        self.assertEqual(self.flags("alpha-one"), ["NO-CHECKPOINT"])
        self.assertEqual(self.flags("beta-two"), ["STALE"])
        self.assertEqual(self.flags("beta-two", days=digest.IDLE_DAYS + 2), ["STALE", "IDLE"])
        self.assertEqual(self.flags("gamma-three"), ["none"])
        self.assertEqual(self.flags("gamma-three", days=digest.OLD_DAYS + 2), ["OLD"])

        beta = self.block("beta-two")
        self.assertIn(f"since checkpoint: {digest.STALE + 1} entries, {digest.STALE + 1} notes, 1 sessions", beta)
        self.assertIn("1. do the thing", beta)
        self.assertIn("- owner: yes or no?", beta)
        self.assertNotIn("half", beta)
        self.assertIn("Outcome: done - in commit abc1234", self.block("gamma-three"))

        # a damaged thread is reported, and the run changes no file
        bad = thread.home() / "broken"
        bad.mkdir()
        (bad / "meta.json").write_text("{not json")
        files = [p for p in thread.home().rglob("*") if p.is_file()]
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in files}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            digest.main([])
        self.assertEqual(before, {p: (p.read_bytes(), p.stat().st_mtime_ns)
                                  for p in thread.home().rglob("*") if p.is_file()})
        text = out.getvalue()
        self.assertIn("3 open, 1 closed", text)  # the unreadable one is counted as open
        self.assertNotIn("left out", text)
        self.assertIn("== broken  flags: UNREADABLE", text)
        self.assertLess(text.index("== alpha-one"), text.index("== gamma-three"))  # open before closed

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            digest.main(["beta"])
        self.assertIn("== beta-two", out.getvalue())
        self.assertIn("1 open, 0 closed | 3 left out by the prefixes |", out.getvalue())
        self.assertNotIn("== alpha-one", out.getvalue())
        with self.assertRaises(SystemExit) as cm, contextlib.redirect_stdout(io.StringIO()):
            digest.main(["zzz"])
        self.assertIn("no thread id starts with zzz", str(cm.exception))

    def test_show_hints(self):
        self.cli("new", "eps five")
        self.cli("note", stdin="before")
        long_q = "- " + "q" * 320 + " END-OF-QUESTION"
        self.cli("checkpoint", stdin="## Open questions\n" + long_q + "\n" + "".join(f"- q{i}\n" for i in range(9)))
        self.cli("note", stdin="after")
        block = self.block("eps-five")
        n = re.search(r"last checkpoint \S+ \(thread show -t eps-five (\d+)\)", block)[1]
        self.assertIn(f"… [clipped; thread show -t eps-five {n}]", block)
        self.assertNotIn("END-OF-QUESTION", block)
        self.assertIn(f"     ... [clipped; thread show -t eps-five {n}]", block)  # more than 8 lines
        self.assertNotIn("- q0 [clipped", block)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            thread.main(["show", "-t", "eps-five", n])
        self.assertIn("checkpoint ===\n  ## Open questions", out.getvalue())
        self.assertIn("END-OF-QUESTION", out.getvalue())
        self.cli("new", "zeta six")  # no checkpoint: no hint
        self.assertNotIn("thread show", self.block("zeta-six"))

    def test_odd_threads(self):
        self.cli("new", "delta four")
        self.cli("checkpoint", stdin="## Next steps\n#123 is the bug to fix\n- then this\n")
        self.assertIn("#123 is the bug to fix", self.block("delta-four"))  # `#123` is text, not a heading
        self.assertIn("- then this", self.block("delta-four"))

        def hand_made(tid, text):
            (thread.home() / tid).mkdir()
            (thread.home() / tid / "meta.json").write_text(text)
        hand_made("nostatus", '{"id": "nostatus", "title": "x", "kind": "bug"}')
        hand_made("mismatch", '{"id": "other", "title": "x", "kind": "bug", "status": "open"}')
        hand_made("two words", '{"id": "two words", "title": "t", "kind": "", "status": "closed",'
                               ' "created": "2020-01-01T00:00:00Z"}')
        for tid in ("nostatus", "mismatch"):  # thread.py would misread these: they need the user
            with self.assertRaises(ValueError):
                self.block(tid)
        old = self.block("two words")
        self.assertIn("(no summary)", old)
        self.assertIn("last entry -", old)
        if os.name != "nt":
            self.assertIn(f"remove: rm -rf -- '{thread.home() / 'two words'}'", old)


if __name__ == "__main__":
    unittest.main()
