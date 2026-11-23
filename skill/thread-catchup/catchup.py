#!/usr/bin/env python3
"""thread-catchup: what a thread's log holds after its last checkpoint, by session. Read-only.

Reads ~/.threads/<id>/log.txt (or under THREADS_HOME) and never writes; it does not bind a
session, so run before `thread open` it captures nothing. Python 3.9+, standard library only.

usage: catchup.py <id-or-unique-prefix> [--back N]
  --back N   start after the Nth checkpoint from the end (default 1, the last; 0 = the whole log)
"""
import argparse
import os
import re
import sys
from pathlib import Path

# The entry header of log.txt, as README "Data" gives it: time, session, entry type, rest.
HDR = re.compile(r"^=== (\S+) (\S+) (\S+)(?: (.*))? ===$")
KEY = re.compile(r"^(\w+): ?(.*)$")
# The input keys of the calls catchup reads; any other `word: text` line is part of a value, such as
# `area: summary` in a heredoc. shortcut: a heredoc line `description: x` still splits, rare enough.
KEYS = {"command", "description", "timeout", "run_in_background", "dangerouslyDisableSandbox",
        "file_path", "notebook_path", "content", "old_string", "new_string", "replace_all", "edits",
        "new_source", "cell_id", "cell_type", "edit_mode"}
EDITS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
GIT_COMMIT = r"\bgit(?:\s+-[Cc]\s+\S+|\s+--?[\w-]+(?:=\S+)?)*\s+commit\b"  # `git [-C dir] commit`, not `git log | grep commit`
HEREDOC = re.compile(r"<<-?[ \t]*(['\"]?)(\w+)\1[^\n]*\n(?:.*\n)*?[ \t]*\2[ \t]*(?:\n|$)")
# thread calls whose text is already in the log as their own entries (notes, checkpoints) or repeats it (grep, show)
OWN = re.compile(r"thread\s+(grep|show|note|checkpoint|close)\b")
WIDTH = 400   # characters per printed line, as `thread grep`
SHOW = 12     # items per list per session; the rest are counted


def home():
    return Path(os.environ.get("THREADS_HOME") or Path.home() / ".threads")


def printable(s):
    """The log holds text from other programs: keep control characters off the terminal."""
    return re.sub("[\x00-\x08\x0b-\x1f\x7f-\x9f‪-‮⁦-⁩]", "", s)


def clip(s, n=WIDTH):
    s = " ".join(printable(s).split())
    return s if len(s) <= n else s[:n - 1] + "…"


def resolve(prefix):
    ids = sorted(p.parent.name for p in home().glob("*/meta.json"))
    hits = [i for i in ids if i == prefix] or [i for i in ids if i.startswith(prefix)]
    if len(hits) != 1:
        sys.exit(f"catchup: {'no thread' if not hits else 'ambiguous prefix'} {prefix!r}"
                 + (f": {', '.join(hits)}" if hits else ""))
    return hits[0]


def entries(log):
    """(time, session, type, rest of header, body, line number of the header) per entry."""
    cur = None
    # splitlines, as `thread show` counts: the line numbers printed here are the ones it takes
    for n, line in enumerate(log.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        m = HDR.match(line)
        if m:
            if cur:
                yield (*cur[:4], "\n".join(cur[4]).rstrip("\n"), cur[5])
            cur = [m[1], m[2], m[3], m[4] or "", [], n]
        elif cur:
            cur[4].append(line)
    if cur:
        yield (*cur[:4], "\n".join(cur[4]).rstrip("\n"), cur[5])


def item(text, n, cut=False):
    """A listed item: its text, the entry's line number, and whether the text is less than the entry."""
    return text, n, cut or len(" ".join(printable(text).split())) > WIDTH


def shown(tid, it):
    text, n, cut = it
    return clip(text) + (f" [clipped; thread show -t {tid} {n}]" if cut else "")


def outside_heredocs(cmd):
    """The command without its heredoc bodies: a script that writes `git commit` into a test commits nothing."""
    return HEREDOC.sub(lambda m: m[0].split("\n", 1)[0] + "\n", cmd)


def fields(body):
    """A tool call's `key: value` lines; a value's further lines belong to it."""
    out, key = {}, None
    for line in body.splitlines():
        m = KEY.match(line)
        if m and m[1] in KEYS and m[1] not in out:
            key = m[1]
            out[key] = m[2]
        elif key:
            out[key] += "\n" + line
    return out


def catchup(tid, back=1):
    log = home() / tid / "log.txt"
    # events (created, closed, reopened) carry no work and are left out, as `thread open` does:
    # otherwise a closed thread shows the `closed` event as a session that left no note
    es = [e for e in entries(log) if e[2] != "event"] if log.exists() else []
    cps = [i for i, e in enumerate(es) if e[2] == "checkpoint"]
    start = cps[-back] + 1 if 0 < back <= len(cps) else 0
    since = (f"checkpoint {es[start - 1][0]} (log line {es[start - 1][5]})" if start else "the start of the log"
             + (" (no checkpoint yet)" if not cps else f" (it has {len(cps)} checkpoints)" if back else ""))
    sessions = {}
    for ts, sid, kind, rest, body, n in es[start:]:
        s = sessions.setdefault(sid, {"first": ts, "last": ts, "types": {}, "user": [], "files": [],
                                      "commands": [], "commits": [], "notes": [], "assistant": None,
                                      "checkpoint": False})
        s["last"] = ts
        s["types"][kind] = s["types"].get(kind, 0) + 1
        if kind == "user" and body.strip():
            text = body.strip().splitlines()
            s["user"].append(item(text[0], n, len(text) > 1))
        elif kind == "assistant" and body.strip():
            s["assistant"] = item(body.strip(), n)
        elif kind == "note":
            s["notes"].append(item(body.strip() or "(EMPTY NOTE)", n))
        elif kind == "checkpoint":
            s["checkpoint"] = True
        elif kind == "tool_use":
            tool, f = rest.split(" ")[0], fields(body)
            if tool in EDITS and (f.get("file_path") or f.get("notebook_path")):
                path = f.get("file_path") or f.get("notebook_path")
                if path not in (p[0] for p in s["files"]):
                    s["files"].append(item(path, n))
            cmd = (f.get("command") or "").strip()
            if tool in ("Bash", "PowerShell") and cmd and not OWN.match(cmd):
                run = outside_heredocs(cmd)
                msg = re.search(GIT_COMMIT + r"[^\n]*?\s-\w*m\s*(\"[^\"]*\"|'[^']*')", run)
                multi = "\n" in cmd
                if msg or re.search(GIT_COMMIT, run):
                    s["commits"].append(item(msg[1][1:-1], n) if msg else item(cmd.splitlines()[0], n, multi))
                else:  # a heredoc's first line says little: the call's description says what it was for
                    desc = f.get("description", "").strip()
                    first = cmd.splitlines()[0]
                    s["commands"].append(item(clip(first, 200) + (f" # {desc}" if desc else ""), n,
                                              multi or len(" ".join(first.split())) > 200))
    lines = [f"# {tid}: {len(es) - start} entries after {since}, {len(sessions)} sessions (times UTC)"]
    for sid, s in sessions.items():
        types = ", ".join(f"{n} {k}" for k, n in sorted(s["types"].items(), key=lambda kv: -kv[1]))
        lines.append(f"\n## session {sid}  {s['first'][:19]} .. {s['last'][11 if s['last'][:10] == s['first'][:10] else 0:19]}  ({types})")
        if not s["notes"] and not s["checkpoint"]:
            lines.append("   ! left no note and no checkpoint: its findings are only in the entries below")
        for label, items in (("asked", s["user"]), ("notes", s["notes"]), ("files changed", s["files"]),
                             ("commits", s["commits"]), ("commands", s["commands"])):
            if items:
                lines.append(f"   {label}:")
                lines += [f"     - {shown(tid, i)}" for i in items[-SHOW:]]
                if len(items) > SHOW:
                    lines.append(f"     ({len(items) - SHOW} earlier not shown)")
        if s["assistant"]:
            lines.append(f"   last said: {shown(tid, s['assistant'])}")
    if not sessions:
        lines.append("nothing after it: the summary is current" if start else "the log holds no entries")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="catchup.py", description=__doc__.splitlines()[0])
    ap.add_argument("id")
    ap.add_argument("--back", type=int, default=1)
    a = ap.parse_args(argv)
    if not home().is_dir():
        sys.exit(f"catchup: no threads folder at {home()}")
    print(catchup(resolve(a.id), max(a.back, 0)))


if __name__ == "__main__":
    main()
