"""Scenario 10: the companion scripts, run on the data scenarios 2 to 5 leave behind, count what
`thread open` counts: entries, notes and entry types after the last checkpoint, sessions, log lines."""
import json
import re
import unittest

from . import test_02_two_sessions as s2, test_03_recover_tail as s3, test_04_recover_after_reopen as s4
from . import test_05_compaction as s5

OPEN = re.compile(r"-- (\d+) entries since the last checkpoint(?: \(([^)]*)\))?")
DIGEST = re.compile(r"since checkpoint: (\d+) entries, (\d+) notes, (\d+) sessions")
CATCHUP = re.compile(r"^# \S+: (\d+) entries after .*, (\d+) sessions", re.M)
SESSION = re.compile(r"^## session \S+ .*\(([^)]*)\)$", re.M)
DOCTOR = re.compile(r"active thread: (\S+), log (\d+) lines")


def types(text):
    """`3 tool_use, 1 note` -> {"tool_use": 3, "note": 1}"""
    return {k: int(n) for n, k in re.findall(r"(\d+) (\w+)", text or "")}


def cases():
    for mod in (s2, s3, s4, s5):
        for cls in vars(mod).values():
            if isinstance(cls, type) and cls.__module__ == mod.__name__ and hasattr(cls, "setUp"):
                for name in dir(cls):
                    if name.startswith("test_") and callable(getattr(cls, name)):
                        yield cls, name


class CompanionCounts(unittest.TestCase):
    def compare(self, w, tid):
        w.thread("open", tid)  # once first: an uncaptured tail is recovered now, not between the reads
        out = w.thread("open", tid).out
        m = OPEN.search(out)
        n, by = (int(m[1]), types(m[2])) if m else (0, {})
        self.assertNotIn("recovered", out)
        d = DIGEST.search(w.script("digest", tid).out)
        c = w.script("catchup", tid).out
        cm = CATCHUP.search(c)
        cat_types = {}
        for t in SESSION.findall(c):
            for k, v in types(t).items():
                cat_types[k] = cat_types.get(k, 0) + v
        self.assertTrue(d and (cm or "nothing after it" in c), c)
        self.assertEqual(int(d[1]), n, "digest entries")
        self.assertEqual(int(cm[1]) if cm else 0, n, "catchup entries")
        self.assertEqual(int(d[2]), by.get("note", 0), "digest notes")
        self.assertEqual(cat_types, by, "catchup types")
        self.assertEqual(int(d[3]), int(cm[2]) if cm else 0, "sessions")
        return n

    def doctor(self, w):
        checked = 0
        for p in sorted((w.home / ".sessions").glob("*.json")):
            st = json.loads(p.read_text(encoding="utf-8"))
            if not st.get("thread"):
                continue
            out = w.script("doctor", "--project", str(w.cwd), sid=p.stem, check=False).out
            m = DOCTOR.search(out)
            if m is None:  # its thread was closed meanwhile: not bound, nothing to count
                self.assertIn("active thread: none", out)
                continue
            self.assertEqual(m[2], str(w.log(m[1]).count("\n")), out)
            checked += 1
        return checked

    def test_counts_agree_on_the_data_of_scenarios_2_to_5(self):
        seen = threads = doctored = 0
        for cls, name in cases():
            with self.subTest(f"{cls.__name__}.{name}"):
                case = cls(name)
                case.setUp()
                try:
                    getattr(case, name)()
                    w = case.w
                    for tid in sorted(p.parent.name for p in w.home.glob("*/meta.json")):
                        seen += self.compare(w, tid)
                        threads += 1
                    doctored += self.doctor(w)
                finally:
                    case.doCleanups()
        self.assertEqual(threads, 12)  # 3 + 3 + 2 + 4 test cases
        self.assertGreater(seen, 50)
        self.assertGreater(doctored, 5)


if __name__ == "__main__":
    unittest.main()
