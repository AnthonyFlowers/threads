"""Scenario 40 (own): the project folder is reached through a symbolic link. A thread made in the
real folder is hinted to a session whose hook `cwd` is the link, and the reverse; a link to a parent
folder still matches (one folder inside the other). A dangling link as the hook's cwd is no error."""
import os
import unittest

from .harness import World


@unittest.skipUnless(hasattr(os, "symlink"), "no symbolic links here")
class SymlinkedFolder(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.real = self.w.cwd
        self.link = self.w.root / "link-to-proj"
        try:
            os.symlink(self.real, self.link, target_is_directory=True)
        except OSError:
            self.skipTest("this account may not make symbolic links")
        self.w.thread("new", "linked")  # made in the real folder

    def hint(self, cwd):
        return self.w.session().hook("SessionStart", "startup", cwd=str(cwd)).out

    def test_link_and_real_folder_match(self):
        self.assertIn("Open threads for this folder: linked.", self.hint(self.link))
        self.w.cwd = self.link  # a thread made through the link
        self.w.thread("new", "via link")
        self.assertIn('"cwd": "' + os.path.realpath(self.real).replace("\\", "\\\\") + '"',
                      (self.w.home / "via-link" / "meta.json").read_text(encoding="utf-8"))
        self.assertRegex(self.hint(self.real), r"Open threads for this folder: (via-link, linked|linked, via-link)\.")

    def test_link_to_the_parent_and_a_dangling_link(self):
        up = self.w.root / "link-to-work"
        os.symlink(self.real.parent, up, target_is_directory=True)
        self.assertIn("linked", self.hint(up / self.real.name))
        gone = self.w.root / "gone"
        os.symlink(self.w.root / "nowhere", gone, target_is_directory=True)
        self.assertNotIn("linked", self.hint(gone))
        self.assertEqual(self.w.errors(), "")


if __name__ == "__main__":
    unittest.main()
