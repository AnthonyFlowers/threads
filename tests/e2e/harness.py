"""End-to-end harness: the real thread.py run as Claude Code runs it.

A `World` is a temp folder with its own THREADS_HOME, CLAUDE_CONFIG_DIR and HOME. A `Session` writes
transcript lines in Claude Code's JSONL shape (one content block per line, uuids, a parent chain,
lines thread.py must skip) and runs the hook commands of hooks.json and the `thread` CLI as
subprocesses, with a minimal environment: nothing can reach ~/.threads or the live session.
"""
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
THREAD = REPO / "thread.py"
SCRIPTS = {"digest": REPO / "skill" / "thread-review" / "digest.py",
           "doctor": REPO / "skill" / "thread-doctor" / "doctor.py",
           "catchup": REPO / "skill" / "thread-catchup" / "catchup.py"}
HOOKS = json.loads((REPO / "hooks.json").read_text(encoding="utf-8"))["hooks"]
TIMEOUT = 60


def hook_argv(event):
    """The command hooks.json runs for an event, with `thread` resolved to this checkout's thread.py."""
    (group,) = HOOKS[event]
    (h,) = group["hooks"]
    argv = shlex.split(h["command"])
    assert argv[0] == "thread", h["command"]
    return [sys.executable, str(THREAD)] + argv[1:]


def printed_argv(cmd):
    """A command exactly as thread or a companion script printed it (`thread show -t x 12`)."""
    argv = shlex.split(cmd)
    assert argv[0] == "thread", cmd
    return [sys.executable, str(THREAD)] + argv[1:]


class World:
    def __init__(self, prefix="thread-e2e-"):
        self._tmp = tempfile.TemporaryDirectory(prefix=prefix)
        self.root = Path(self._tmp.name)
        self.home = self.root / "threads"
        self.claude = self.root / "claude"
        self.cwd = self.root / "work" / "proj"
        self.cwd.mkdir(parents=True)
        (self.root / "home").mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        # a `thread` on PATH for doctor.py, which looks it up there as an install would
        shim = self.bin / ("thread.cmd" if os.name == "nt" else "thread")
        shim.write_text(f'@"{sys.executable}" "{THREAD}" %*\n' if os.name == "nt" else
                        f'#!/bin/sh\nexec "{sys.executable}" "{THREAD}" "$@"\n')
        shim.chmod(0o755)
        self._clock = datetime(2026, 11, 1, 9, 0, 0, tzinfo=timezone.utc)

    def close(self):
        self._tmp.cleanup()

    def tick(self, seconds=1):
        self._clock += timedelta(seconds=seconds)
        return self._clock.strftime("%Y-%m-%dT%H:%M:%S.") + f"{self._clock.microsecond // 1000:03d}Z"

    def env(self, sid=None):
        """Only what thread.py needs; HOME too, so a missing THREADS_HOME still stays in the temp folder."""
        e = {"PATH": os.pathsep.join([str(self.bin), os.environ.get("PATH", "")]),
             "HOME": str(self.root / "home"), "USERPROFILE": str(self.root / "home"),
             "THREADS_HOME": str(self.home), "CLAUDE_CONFIG_DIR": str(self.claude),
             "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
        for k in ("SYSTEMROOT", "TMPDIR", "TEMP", "TMP", "LANG"):
            if k in os.environ:
                e[k] = os.environ[k]
        if sid:
            e["CLAUDE_CODE_SESSION_ID"] = sid
        return e

    def run(self, argv, sid=None, stdin="", check=True, timeout=TIMEOUT):
        r = subprocess.run(argv, input=stdin.encode("utf-8"), capture_output=True, env=self.env(sid),
                           cwd=str(self.cwd), timeout=timeout)
        out, err = r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")
        if check and r.returncode != 0:
            raise AssertionError(f"{argv[1:]} exit {r.returncode}\nstdout:\n{out}\nstderr:\n{err}")
        return Result(r.returncode, out, err)

    def thread(self, *args, sid=None, stdin="", check=True):
        """`thread <args>` with no session id: nothing is bound or captured."""
        return self.run([sys.executable, str(THREAD), *args], sid, stdin, check)

    def printed(self, cmd, sid=None, check=True):
        return self.run(printed_argv(cmd), sid, check=check)

    def script(self, name, *args, sid=None, check=True):
        return self.run([sys.executable, str(SCRIPTS[name]), *args], sid, check=check)

    def session(self, sid=None, project="-proj"):
        return Session(self, sid or f"{uuid.uuid4().hex[:12]}-e2e", project)

    def log(self, tid):
        p = self.home / tid / "log.txt"
        return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""

    def entries(self, tid):
        """(line, time, session, type, body) of each log entry, parsed as thread.py does."""
        sys.path.insert(0, str(REPO))
        import thread
        old = os.environ.get("THREADS_HOME")
        os.environ["THREADS_HOME"] = str(self.home)
        try:
            return [(e[0], e[1], e[2], e[3], e[5]) for e in thread.entries(tid)]
        finally:
            os.environ.pop("THREADS_HOME") if old is None else os.environ.__setitem__("THREADS_HOME", old)

    def errors(self):
        p = self.home / "errors.log"
        return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""


class Result:
    def __init__(self, code, out, err):
        self.code, self.out, self.err = code, out, err

    def __repr__(self):
        return f"Result({self.code}, out={self.out!r}, err={self.err!r})"


class Session:
    """One Claude Code session: a transcript file and the hook events of its life."""

    def __init__(self, world, sid, project):
        self.w, self.sid = world, sid
        self.transcript = world.claude / "projects" / project / f"{sid}.jsonl"
        self.transcript.parent.mkdir(parents=True, exist_ok=True)
        self.transcript.touch()
        self.parent = None
        self.calls = 0

    # ---- transcript lines ----

    def write(self, *records, raw=None):
        with open(self.transcript, "ab") as f:
            for d in records:
                f.write((json.dumps(d, ensure_ascii=False) + "\n").encode("utf-8"))
            if raw is not None:
                f.write(raw)

    def _line(self, kind, message, **extra):
        u = str(uuid.uuid4())
        d = {"parentUuid": self.parent, "isSidechain": False, "userType": "external", "cwd": str(self.w.cwd),
             "sessionId": self.sid, "version": "2.1.140", "gitBranch": "main", "type": kind,
             "message": message, "uuid": u, "timestamp": self.w.tick(), **extra}
        self.parent = u
        return d

    def user(self, text, **extra):
        self.write({"type": "queue-operation", "operation": "dequeue", "timestamp": self.w.tick(),
                    "sessionId": self.sid}, self._line("user", {"role": "user", "content": text}, **extra))

    def assistant(self, *blocks):
        """Each block on its own line, as Claude Code writes them; a str is a text block."""
        mid = f"msg_{uuid.uuid4().hex[:20]}"
        for b in blocks:
            b = {"type": "text", "text": b} if isinstance(b, str) else b
            self.write(self._line("assistant", {"id": mid, "type": "message", "role": "assistant",
                                                "model": "claude-test", "content": [b], "stop_reason": None}))

    def tool(self, name, inp, result, text=None):
        """A tool call and its result (optionally after a text block). Returns the call id."""
        self.calls += 1
        cid = f"toolu_{self.sid[-6:]}_{self.calls:04d}"
        self.assistant(*([text] if text else []), {"type": "tool_use", "id": cid, "name": name, "input": inp})
        self.write(self._line("user", {"role": "user", "content": [
            {"tool_use_id": cid, "type": "tool_result", "content": result}]},
            toolUseResult={"stdout": result[:50]} if isinstance(result, str) else {}))
        return cid

    def bash(self, command, output, description=""):
        inp = {"command": command, **({"description": description} if description else {})}
        return self.tool("Bash", inp, output)

    def turn(self, ask, reply, *tools):
        """A user turn: the ask, tool calls ((command, output) pairs), the reply; Stop hook not run."""
        self.user(ask)
        for command, output in tools:
            self.bash(command, output)
        self.assistant(reply)

    def compaction(self, summary_text):
        """What Claude Code writes at a compaction: a boundary line, then its summary as a user line."""
        self.write({"parentUuid": None, "logicalParentUuid": self.parent, "isSidechain": False,
                    "type": "system", "subtype": "compact_boundary", "content": "Conversation compacted",
                    "sessionId": self.sid, "uuid": str(uuid.uuid4()), "timestamp": self.w.tick(),
                    "compactMetadata": {"trigger": "auto", "preTokens": 160000}})
        self.parent = None
        self.write(self._line("user", {"role": "user", "content": summary_text}, isCompactSummary=True,
                              isVisibleInTranscriptOnly=True))

    def end_turn(self):
        self.write({"type": "last-prompt", "lastPrompt": "x", "sessionId": self.sid})

    # ---- hooks and commands ----

    def hook(self, event, source=None, **more):
        d = {"session_id": self.sid, "transcript_path": str(self.transcript), "cwd": str(self.w.cwd),
             "hook_event_name": event, **more}
        if event == "SessionStart":
            d["source"] = source or "startup"
        elif event == "PreCompact":
            d["trigger"], d["custom_instructions"] = "auto", ""
        elif event == "Stop":
            d["stop_hook_active"] = False
        elif event == "SessionEnd":
            d["reason"] = "other"
        r = self.w.run(hook_argv(event), self.sid, json.dumps(d))
        assert r.code == 0, r  # a hook must never fail the session
        return r

    def start(self, source="startup"):
        return self.hook("SessionStart", source)

    def stop(self):
        self.end_turn()
        return self.hook("Stop")

    def thread(self, *args, stdin="", check=True):
        return self.w.run([sys.executable, str(THREAD), *args], self.sid, stdin, check)

    def printed(self, cmd, check=True):
        return self.w.printed(cmd, self.sid, check)

    def state(self):
        p = self.w.home / ".sessions" / f"{self.sid}.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def wait_until(fn, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.02)
    return False
