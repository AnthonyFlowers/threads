import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import thread  # noqa: E402

spec = importlib.util.spec_from_file_location("doctor", ROOT / "skill" / "thread-doctor" / "doctor.py")
doctor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(doctor)


class DoctorCase(unittest.TestCase):
    """A fake install in a temp folder; `thread` on PATH runs this checkout's thread.py."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = root = Path(self.tmp.name)
        self.cfg, self.project, self.bin = root / "claude", root / "project", root / "bin"
        for d in (self.cfg, self.project, self.bin):
            d.mkdir()
        transcript = self.cfg / "projects" / "p" / "sess-1.jsonl"
        transcript.parent.mkdir(parents=True)
        transcript.write_text("")
        self.env = {"THREADS_HOME": str(root / "threads"), "CLAUDE_CONFIG_DIR": str(self.cfg),
                    "CLAUDE_CODE_SESSION_ID": "sess-1", "HOME": str(root / "home"),
                    "USERPROFILE": str(root / "home"), "PATH": str(self.bin)}
        self.old = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)

    def tearDown(self):
        for k, v in self.old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        self.tmp.cleanup()

    def install(self, hooks=True, skill=True):
        if os.name == "nt":
            (self.bin / "thread.cmd").write_text(f'@"{sys.executable}" "{ROOT / "thread.py"}" %*\n')
        else:
            exe = self.bin / "thread"
            exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{ROOT / "thread.py"}" "$@"\n')
            exe.chmod(0o755)
        settings = {"permissions": {"allow": ["Bash(thread:*)"]}}
        if hooks:
            settings.update(json.loads((ROOT / "hooks.json").read_text()))
        (self.cfg / "settings.json").write_text(json.dumps(settings))
        if skill:
            shutil.copytree(ROOT / "skill" / "thread", self.cfg / "skills" / "thread")

    def doctor(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = doctor.main(["--project", str(self.project), *argv])
        return code, out.getvalue()

    def test_events_match_hooks_json(self):
        self.assertEqual(set(doctor.EVENTS), set(json.loads((ROOT / "hooks.json").read_text())["hooks"]))

    def test_good_install_passes(self):
        self.install()
        code, out = self.doctor("--repo", str(ROOT))
        self.assertEqual(code, 0, out)
        self.assertNotIn("FAIL", out)
        self.assertIn("OK    thread hook: exit 0", out)
        self.assertIn("OK    hook SessionStart:", out)
        self.assertIn("OK    permission:", out)
        self.assertIn("active thread: none", out)
        self.assertNotIn("thread show", out)  # this checkout's thread.py has `show`

    def test_empty_install_fails_each_part(self):
        code, out = self.doctor()
        self.assertEqual(code, 1)
        for check in ("PATH", "skill", *[f"hook {e}" for e in doctor.EVENTS]):
            self.assertIn(f"FAIL  {check}:", out)
        self.assertIn("WARN  permission:", out)
        self.assertIn("fix:", out)

    def test_policy_matcher_errors_and_stale_skill(self):
        self.install()
        s = json.loads((self.cfg / "settings.json").read_text())
        s["hooks"]["SessionStart"][0]["matcher"] = "startup"
        s["disableAllHooks"] = True
        (self.cfg / "settings.json").write_text(json.dumps(s))
        (self.cfg / "skills" / "thread" / "SKILL.md").write_text("old copy\n")
        Path(self.env["THREADS_HOME"]).mkdir()
        (Path(self.env["THREADS_HOME"]) / "errors.log").write_text("2026-11-23T00:00:00Z\nTraceback: boom\n")
        code, out = self.doctor("--repo", str(ROOT))
        self.assertEqual(code, 1)
        self.assertIn("FAIL  hooks: disableAllHooks", out)
        self.assertIn("WARN  hook SessionStart: only with matcher 'startup'", out)
        self.assertIn("WARN  skill copy:", out)
        self.assertIn("WARN  errors.log:", out)
        self.assertIn("Traceback: boom", out)

    def test_repo_paths_are_absolute(self):
        self.install()
        old = os.getcwd()
        os.chdir(ROOT)
        try:
            code, out = self.doctor("--repo", ".")
        finally:
            os.chdir(old)
        self.assertIn(f"same as {ROOT / 'skill' / 'thread' / 'SKILL.md'}", out)

    def test_old_thread_without_show_warns(self):
        self.install()
        old = self.bin / "old_thread.py"  # a thread.py from before `show`: its help lists no such command
        old.write_text("import sys\nprint('usage: thread {new,open,grep,list,hook} ...')\n")
        exe = self.bin / ("thread.cmd" if os.name == "nt" else "thread")
        exe.write_text(f'@"{sys.executable}" "{old}" %*\n' if os.name == "nt"
                       else f'#!/bin/sh\nexec "{sys.executable}" "{old}" "$@"\n')
        code, out = self.doctor()
        self.assertIn("WARN  thread show: the installed thread.py has no `show` command", out)

    def test_project_settings_count_and_hook_paths_match(self):
        self.install(hooks=False)
        hooks = {e: [{"hooks": [{"type": "command", "command": f'"{ROOT / "thread.py"}" hook'}]}] for e in doctor.EVENTS}
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "settings.local.json").write_text(json.dumps({"hooks": hooks}))
        code, out = self.doctor()
        self.assertEqual(code, 0, out)
        self.assertIn("settings.local.json", out)

    def test_active_thread_is_reported_and_doctor_does_not_capture(self):
        self.install()
        with contextlib.redirect_stdout(io.StringIO()):
            thread.main(["new", "doctor demo"])
        log = Path(self.env["THREADS_HOME"]) / "doctor-demo" / "log.txt"
        before = log.read_text()
        code, out = self.doctor()
        self.assertEqual(code, 0, out)
        self.assertIn(f"active thread: doctor-demo, log {len(before.splitlines())} lines", out)
        self.assertEqual(log.read_text(), before)

    def test_project_is_the_launch_folder(self):
        # Claude Code reads the settings of the folder it was started in; the Bash tool may be below it
        self.install(hooks=False)
        (self.cfg / "settings.json").write_text("{}")
        hooks = {e: [{"hooks": [{"type": "command", "command": "thread hook"}]}] for e in doctor.EVENTS}
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "settings.json").write_text(
            json.dumps({"hooks": hooks, "permissions": {"allow": ["Bash(thread *)"]}}))
        launch = re.sub(r"[^A-Za-z0-9]", "-", str(self.project.resolve()))
        (self.cfg / "projects" / launch).mkdir()
        (self.cfg / "projects" / launch / "sess-1.jsonl").write_text("")
        (self.project / "sub").mkdir()
        old = os.getcwd()
        os.chdir(self.project / "sub")
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = doctor.main([])
        finally:
            os.chdir(old)
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn(f"project: {self.project.resolve()} (the folder this session was started in)", out.getvalue())
        self.assertIn("OK    permission: Bash(thread *) allowed", out.getvalue())
        code, out = self.doctor("--project", str(self.root / "missing"))  # the later one wins in argparse
        self.assertIn("FAIL  project:", out)

    def test_outside_claude_code_warns(self):
        self.install()
        del os.environ["CLAUDE_CODE_SESSION_ID"]
        code, out = self.doctor()
        self.assertEqual(code, 0, out)
        self.assertIn("WARN  session:", out)


if __name__ == "__main__":
    unittest.main()
