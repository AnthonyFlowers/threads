"""Scenario 26 (own): meta.json edited by hand but still valid JSON with the four keys: the thread
folder renamed, the title or kind changed, extra keys added, values of the wrong type. Every
command works under the folder's name, and no command prints a traceback."""
import json
import shutil
import unittest

from .harness import World


class MetaEdits(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.a = self.w.session("aaaaaaaa-e2e")
        self.a.start()
        self.a.thread("new", "--kind", "feature", "meta", "test")
        self.a.turn("ask", "reply", ("ls", "out"))
        self.a.stop()

    def edit(self, tid="meta-test", **kv):
        p = self.w.home / tid / "meta.json"
        m = json.loads(p.read_text(encoding="utf-8"))
        m.update(kv)
        p.write_text(json.dumps(m), encoding="utf-8")

    def meta(self, tid):
        return json.loads((self.w.home / tid / "meta.json").read_text(encoding="utf-8"))

    def rename(self):
        shutil.move(str(self.w.home / "meta-test"), str(self.w.home / "renamed"))

    def folders(self):
        return sorted(p.name for p in self.w.home.iterdir() if (p / "meta.json").exists())

    def test_renamed_folder_works_under_the_new_name(self):
        self.rename()
        self.assertIn("renamed  feature  open", self.w.thread("list").out)
        self.assertIn("[renamed]", self.w.thread("open", "renamed").out)
        self.w.thread("note", "-t", "renamed", "NOTE after rename")
        self.assertIn("renamed:", self.w.thread("grep", "-t", "renamed", "NOTE after").out)
        self.assertIn("NOTE after rename", self.w.thread("export", "renamed").out)
        b = self.w.session("bbbbbbbb-e2e")
        b.thread("open", "renamed")
        b.turn("b ask", "b reply")
        b.stop()
        self.assertIn("b reply", self.w.log("renamed"))
        r = self.a.thread("note", "x", check=False)  # bound to the old id
        self.assertIn("was closed or removed", r.err)
        self.assertEqual(self.w.errors(), "")

    @unittest.expectedFailure  # defect: save_meta() writes to the folder named by meta.json's "id", so close leaves `renamed` open and makes a closed `meta-test`
    def test_close_of_a_renamed_folder_closes_that_folder(self):
        self.rename()
        self.w.thread("close", "-t", "renamed", stdin="Outcome: done\n")
        self.assertEqual(self.meta("renamed")["status"], "closed")
        self.assertEqual(self.folders(), ["renamed"])

    def test_title_kind_and_extra_keys(self):
        self.edit(title="NEW TITLE by hand", kind="bug", owner="ant", tags=["x"])
        self.assertIn("meta-test  bug  open", self.w.thread("list", "--kind", "bug").out)
        self.assertIn("NEW TITLE by hand", self.w.thread("list").out)
        self.assertIn("# NEW TITLE by hand  [meta-test]  kind=bug", self.w.thread("open", "meta-test").out)
        self.assertIn("NEW TITLE by hand", self.w.thread("export", "meta-test").out)
        self.w.thread("close", "-t", "meta-test", stdin="Outcome: done\n")
        self.w.thread("reopen", "meta-test")
        m = self.meta("meta-test")
        self.assertEqual((m["owner"], m["tags"], m["status"]), ("ant", ["x"], "open"))  # extra keys survive saves

    def test_values_of_the_wrong_type_print_no_traceback(self):
        for kv in ({"title": 5}, {"kind": None}, {"title": "x\x1b[31mred"}, {"cwd": None}, {"uid": None},
                   {"created": 0}):
            with self.subTest(kv=kv):
                self.edit(**kv)
                for args in (("list", "--all"), ("open", "meta-test"), ("export", "meta-test"),
                             ("checkpoint", "-t", "meta-test", "## Goal\nG\n")):
                    r = self.w.thread(*args, check=False)
                    self.assertEqual(r.code, 0, (kv, args, r))
                    self.assertNotIn("\x1b", r.out, (kv, args))
                self.a.turn("ask " + str(kv), "reply")
                self.a.stop()
                self.assertEqual(self.w.session().start().code, 0)
                self.assertEqual(self.w.errors(), "", kv)
                self.edit(title="meta test", kind="feature", cwd=str(self.w.cwd), uid="0", created="x")

    @unittest.expectedFailure  # defect: a non-number "closes" makes close crash with a TypeError traceback, after the checkpoint is already logged
    def test_closes_of_the_wrong_type_stops_with_a_message(self):
        self.edit(closes="two")
        r = self.w.thread("close", "-t", "meta-test", stdin="Outcome: done\n", check=False)
        self.assertNotIn("Traceback", r.err)
        self.assertIn("meta.json", r.err)


if __name__ == "__main__":
    unittest.main()
