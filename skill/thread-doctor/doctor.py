#!/usr/bin/env python3
"""thread-doctor: check the install of the `thread` CLI, its skill and its hooks. Read-only.

Prints one line per check, `OK|WARN|FAIL  <check>: <detail>`, with a `fix:` line under each
WARN or FAIL, and exits 1 when any check fails. Reads Claude Code's settings and the threads
folder (~/.threads, or THREADS_HOME); writes nothing. Python 3.9+, standard library only.

usage: doctor.py [--project DIR] [--repo DIR]
  --project DIR   the project whose .claude/ settings also count (default: the folder this Claude
                  Code session was started in, when the current folder is inside it; else the current folder)
  --repo DIR      a checkout of the threads repo: report an installed thread.py or skill that differs
"""
import argparse
import glob
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

# The events of the repo's hooks.json; tests/test_doctor.py fails when the two drift apart.
EVENTS = ("Stop", "StopFailure", "PreCompact", "SessionEnd", "SessionStart")
HOOK_CMD = re.compile(r"""(^|[\s/\\"'])thread(\.py)?["']?\s+hook\b""")
LOCK_STALE = 5  # seconds, as in thread.py
ALLOW = {"Bash", "Bash(*)", "Bash(thread:*)", "Bash(thread *)", "Bash(thread*)"}  # rules that let `thread` run

results = []


def report(level, check, detail, fix=None):
    results.append(level)
    print(f"{level:<4}  {check}: {detail}")
    if fix and level != "OK":
        print(f"      fix: {fix}")


def config_dir():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def threads_home():
    return Path(os.environ.get("THREADS_HOME") or Path.home() / ".threads")


def default_project():
    """The folder Claude Code was started in, which is the project whose settings count; the Bash
    tool's current folder may be below it. Found from the transcript's folder name."""
    sid, cwd = os.environ.get("CLAUDE_CODE_SESSION_ID"), Path.cwd()
    if sid:
        # shortcut: the projects/<name> encoding (every character but [A-Za-z0-9] becomes `-`) is
        # undocumented; on a mismatch we fall back to the current folder and say so
        for t in glob.glob(os.path.join(glob.escape(str(config_dir())), "projects", "*", glob.escape(sid) + ".jsonl")):
            for d in (cwd, *cwd.parents, cwd.resolve(), *cwd.resolve().parents):
                if re.sub(r"[^A-Za-z0-9]", "-", str(d)) == Path(t).parent.name:
                    return d, "the folder this session was started in"
    return cwd, "the current folder"


def load_settings(project):
    """(path, dict) for each settings file that exists; a file that does not parse is reported."""
    paths = [config_dir() / "settings.json", project / ".claude" / "settings.json",
             project / ".claude" / "settings.local.json"]
    out = []
    for p in dict.fromkeys(paths):  # the project may be the home folder: read each file once
        if not p.is_file():
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            out.append((p, d if isinstance(d, dict) else {}))
        except (OSError, ValueError) as e:
            report("FAIL", "settings", f"{p} does not parse ({e})", "fix the JSON; Claude Code ignores the file")
    return out


def run(cmd, stdin=""):
    try:
        r = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=20)
        return r.returncode, (r.stdout + r.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, str(e)


def check_cli():
    exe = shutil.which("thread")
    if not exe:
        report("FAIL", "PATH", "`thread` is not on PATH",
               "link thread.py as `thread` into a PATH folder (README Install step 1); hooks inherit "
               "the PATH Claude Code was started with")
        return None
    real = os.path.realpath(exe)
    report("OK", "PATH", f"{exe}" + (f" -> {real}" if real != exe else ""))
    code, out = run([exe, "--help"])
    report("OK" if code == 0 else "FAIL", "thread --help", f"exit {code}" + ("" if code == 0 else f": {out[:200]}"),
           "run `thread --help` in a terminal; it needs Python 3.9+ and an executable thread.py")
    if code == 0 and not re.search(r"[{,]show[,}]", out):  # the clip hints of grep, open and the companion skills
        report("WARN", "thread show", "the installed thread.py has no `show` command",
               "it predates `thread show`, which every `[clipped; thread show N]` hint needs: "
               "upgrade thread.py (README Daily use, Upgrade)")
    # `{}` carries no session id, so the hook returns before it captures anything
    code, out = run([exe, "hook"], "{}")
    report("OK" if code == 0 else "FAIL", "thread hook", f"exit {code} on `{{}}`"
           + (" (exit 2 would block turns and compaction)" if code == 2 else "") + (f": {out[:200]}" if out else ""),
           "the hook must exit 0; read the error above and errors.log")
    return real


def hook_commands(groups):
    """Commands of one event's hook groups that run `thread hook`, with each group's matcher."""
    hits = []
    for g in groups if isinstance(groups, list) else []:
        if not isinstance(g, dict):
            continue
        for h in g.get("hooks") or []:
            if isinstance(h, dict) and h.get("type", "command") == "command" and HOOK_CMD.search(str(h.get("command", ""))):
                hits.append(g.get("matcher") or "")
    return hits


def check_hooks(settings):
    for p, d in settings:
        if d.get("disableAllHooks") is True:
            report("FAIL", "hooks", f"disableAllHooks is true in {p}", "remove it, or no hook runs")
        if d.get("allowManagedHooksOnly") is True:
            report("WARN", "hooks", f"allowManagedHooksOnly is true in {p}",
                   "only managed (policy) hooks run; ask whoever manages the policy to add hooks.json there")
    for ev in EVENTS:
        where = [(p, m) for p, d in settings
                 for m in hook_commands((d.get("hooks") or {}).get(ev) if isinstance(d.get("hooks"), dict) else None)]
        if not where:
            report("FAIL", f"hook {ev}", "no `thread hook` command in any settings file",
                   f"merge the {ev} group of hooks.json into {config_dir() / 'settings.json'} (README Install step 3)")
        elif ev == "SessionStart" and all(m not in ("", "*") for _, m in where):
            report("WARN", f"hook {ev}", f"only with matcher {where[0][1]!r} ({where[0][0]})",
                   "drop the matcher: the hook must also run on resume, clear and compact")
        else:
            report("OK", f"hook {ev}", str(where[0][0]))


def check_skill(project, repo):
    copies = [d / "skills" / "thread" / "SKILL.md" for d in (config_dir(), project / ".claude")]
    found = [c for c in copies if c.is_file()]
    if not found:
        report("FAIL", "skill", f"no {copies[0]}", "cp -r skill/thread ~/.claude/skills/ (README Install step 2)")
        return
    report("OK", "skill", str(found[0]))
    if repo:
        src = repo / "skill" / "thread" / "SKILL.md"
        for c in found:
            if src.is_file() and c.read_bytes() != src.read_bytes():
                report("WARN", "skill copy", f"{c} differs from {src}", f"cp -r {repo / 'skill' / 'thread'} {c.parent.parent}/")
            elif src.is_file():
                report("OK", "skill copy", f"{c} same as {src}")


def check_permission(settings):
    hit = [(p, r) for p, d in settings for r in ((d.get("permissions") or {}).get("allow") or []) if r in ALLOW]
    report("OK" if hit else "WARN", "permission", f"{hit[0][1]} allowed in {hit[0][0]}" if hit else "Bash(thread:*) is not allowed",
           'optional: add "Bash(thread:*)" to permissions.allow, or every call asks (README Install step 4)')


def check_data():
    h = threads_home()
    if not h.is_dir():
        report("OK", "data", f"{h} not created yet (the first `thread new` makes it)")
        return
    mode = stat.S_IMODE(h.stat().st_mode)
    private = mode & 0o077 == 0
    report("OK" if private or os.environ.get("THREADS_HOME") else "WARN", "data", f"{h} mode {mode:04o}",
           f"chmod 700 {h}: the logs hold whatever the tools printed")
    err = h / "errors.log"
    if err.exists():
        tail = err.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-1:]
        report("WARN", "errors.log", f"{err} exists; last line: {tail[0][:200] if tail else '(empty)'}",
               "read it: a hook failed and nothing was captured then; delete it when solved")
    else:
        report("OK", "errors.log", "none")
    old = []
    for p in (h / ".sessions").glob("*.lock"):
        try:
            old += [p] if time.time() - p.stat().st_mtime > LOCK_STALE else []
        except OSError:
            pass  # removed by a capture since the glob
    if old:
        report("WARN", "locks", f"{len(old)} lock file(s) older than {LOCK_STALE} s in {h / '.sessions'}",
               "harmless: the next capture removes a stale lock; many mean `thread` processes are being killed")


def check_session(exe):
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not sid:
        report("WARN", "session", "CLAUDE_CODE_SESSION_ID is not set: not run by Claude Code, nothing can bind",
               "run the doctor from a Claude Code session (2.1.132 or later) to check capture")
        return
    report("OK", "session", sid)
    if not exe:
        return
    code, out = run([exe, "list"])  # `thread list` does not capture
    row = next((r for r in out.splitlines() if r.startswith("*")), None) if code == 0 else None
    if not row:
        report("OK", "active thread", "none: this session is not captured")
        return
    tid = row[1:].split()[0]
    log = threads_home() / tid / "log.txt"
    n = 0
    if log.exists():
        with open(log, encoding="utf-8", errors="replace") as f:
            n = sum(1 for _ in f)
    report("OK", "active thread", f"{tid}, log {n} lines. Run the doctor again next turn: "
           "if the count has not risen, the Stop hook did not run")


def check_repo(repo, real):
    src = repo / "thread.py"
    if not src.is_file():
        report("FAIL", "repo", f"no thread.py in {repo}", "pass the threads checkout with --repo")
        return
    if real and Path(real).resolve() != src.resolve() and Path(real).read_bytes() != src.read_bytes():
        report("WARN", "thread.py", f"{real} differs from {src}", f"replace it with {src} (README Daily use, Upgrade)")
    elif real:
        report("OK", "thread.py", f"same as {src}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="doctor.py", description=__doc__.splitlines()[0])
    ap.add_argument("--project", type=Path)
    ap.add_argument("--repo", type=Path)
    a = ap.parse_args(argv)
    a.repo = a.repo and a.repo.resolve()  # `--repo .` would print "same as thread.py"
    results.clear()
    a.project, how = (a.project, "given with --project") if a.project else default_project()
    report("OK" if a.project.is_dir() else "FAIL", "project", f"{a.project} ({how})",
           "pass the folder Claude Code was started in with --project")
    real = check_cli()
    settings = load_settings(a.project.resolve())
    check_hooks(settings)
    check_skill(a.project.resolve(), a.repo)
    check_permission(settings)
    check_data()
    check_session(real)
    if a.repo:
        check_repo(a.repo, real)
    print(f"{results.count('FAIL')} fail, {results.count('WARN')} warn, {results.count('OK')} ok")
    return 1 if "FAIL" in results else 0


if __name__ == "__main__":
    sys.exit(main())
