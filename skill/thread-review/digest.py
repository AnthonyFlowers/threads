#!/usr/bin/env python3
"""thread-review digest: one block per thread with what a review needs. Read-only.

Reads the data folder of the `thread` CLI (~/.threads, or THREADS_HOME) and never writes to it.
Python 3.9+, standard library only, no network.

usage: digest.py [id-prefix ...]     (no argument: every thread)
"""
import json
import os
import re
import shlex
import sys
import time
from calendar import timegm
from pathlib import Path

STALE = 10        # entries after the last checkpoint above which the summary is called stale
IDLE_DAYS = 14    # days without an entry above which an open thread is called idle
OLD_DAYS = 30     # days since the last entry above which a closed thread is a removal candidate
CAP = 6000        # characters of a summary that `thread` re-injects after a compaction
# The entry header of log.txt, as README "Data" gives it: time, session, entry type.
HDR = re.compile(r"^=== (\S+) (\S+) (\S+)(?: .*)? ===$")
HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*$")  # a markdown heading; `#123 fixed` is text
SECTIONS = ("next step", "open question")  # the headings of the checkpoint template that say what waits


def home():
    return Path(os.environ.get("THREADS_HOME") or Path.home() / ".threads")


def printable(s):
    """The log holds text from other programs: keep control characters off the terminal."""
    return re.sub(r"[^\S\n ]|[\x00-\x09\x0b-\x1f\x7f-\x9f‪-‮⁦-⁩]", " ", s)


def seconds(ts):
    try:
        return timegm(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return None


def scan(log):
    """Counts over the log; "since" restarts at each checkpoint and leaves out events, as `thread open` does."""
    d = {"last": None, "checkpoint": None, "line": None, "entries": 0, "notes": 0, "sessions": set()}
    if not log.exists():
        return d
    # shortcut: reads the whole log on every run, add a tail read when logs reach hundreds of MB
    # splitlines, as `thread show` counts: the line numbers printed here are the ones it takes
    for n, line in enumerate(log.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if not line.startswith("=== "):
            continue
        m = HDR.match(line)
        if not m:
            continue
        ts, sid, kind = m.groups()
        d["last"] = ts
        if kind == "checkpoint":
            d.update(checkpoint=ts, line=n, entries=0, notes=0, sessions=set())
        elif kind != "event":
            d["entries"] += 1
            d["notes"] += kind == "note"
            d["sessions"].add(sid)
    return d


def cut(line, hint):
    """At most 300 characters of a summary line; a longer one points to the whole checkpoint."""
    return line if len(line) <= 300 else line[:300] + "…" + hint


def sections(summary):
    """The lines under each heading that names next steps or open questions."""
    out, name = {}, None
    for line in summary.splitlines():
        m = HEADING.match(line)
        if m:
            name = m[1] if any(s in m[1].lower() for s in SECTIONS) else None
        elif name and line.strip():
            out.setdefault(name, []).append(line.rstrip())
    return out


def digest(tid, now):
    d = home() / tid
    m = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    # the checks of thread.py's meta(), plus the id: `close -t` writes meta.json to the folder named by "id"
    if any(k not in m for k in ("id", "title", "kind", "status")):
        raise ValueError("meta.json lacks id, title, kind or status")
    if m["id"] != tid:
        raise ValueError(f"meta.json names the id {m['id']!r}, not the folder's")
    summary = (d / "summary.md").read_text(encoding="utf-8", errors="replace") if (d / "summary.md").exists() else ""
    log = d / "log.txt"
    s = scan(log)
    is_open = m.get("status") == "open"
    last = seconds(s["last"] or m.get("created") or "")
    days = None if last is None else int((now - last) // 86400)
    flags = []
    if is_open:
        if not s["checkpoint"]:
            flags.append("NO-CHECKPOINT")
        elif s["entries"] > STALE:
            flags.append("STALE")
        if days is not None and days > IDLE_DAYS:
            flags.append("IDLE")
        if len(summary) > CAP:
            flags.append("OVER-LIMIT")
        if m.get("cwd") and not os.path.isdir(m["cwd"]):
            flags.append("FOLDER-GONE")
    elif days is not None and days > OLD_DAYS:
        flags.append("OLD")
    size = log.stat().st_size if log.exists() else 0
    # summary.md is the body of the last checkpoint entry: `thread show` prints it whole
    show = f"thread show -t {tid} {s['line']}" if s["line"] else ""
    hint = f" [clipped; {show}]" if show else ""
    lines = [f"== {tid}  [{m.get('kind') or '-'}, {m.get('status')}]  flags: {' '.join(flags) or 'none'}",
             f"   title: {m.get('title')}",
             f"   created {str(m.get('created') or '-')[:10]}; last entry {(s['last'] or '-')[:10]}"
             + (f" ({days} days ago)" if days is not None else "")
             + f"; last checkpoint {(s['checkpoint'] or '-')[:10]}" + (f" ({show})" if show else ""),
             f"   since checkpoint: {s['entries']} entries, {s['notes']} notes, {len(s['sessions'])} sessions"
             f" | summary {len(summary)} chars | log {size / 1e6:.1f} MB",
             f"   folder: {m.get('cwd') or '-'}"]
    if is_open:
        for name, body in sections(summary).items():
            lines.append(f"   {name}:")
            lines += [f"     {cut(b, hint)}" for b in body[:8]] + ([f"     ...{hint}"] if len(body) > 8 else [])
    else:
        lines.append(f"   {cut((summary.strip().splitlines() or ['(no summary)'])[0], hint)}")
        if "OLD" in flags:  # quoted, so a hand-made folder name cannot widen the delete
            lines.append(f"   remove: Remove-Item -Recurse -Force -LiteralPath '{str(d).replace(chr(39), chr(39) * 2)}'"
                         if os.name == "nt" else f"   remove: rm -rf -- {shlex.quote(str(d))}")
    return is_open, last or 0, printable("\n".join(lines))


def main(argv):
    if not home().is_dir():
        sys.exit(f"digest: no threads folder at {home()}")
    ids = every = sorted(p.parent.name for p in home().glob("*/meta.json"))
    if argv:
        ids = [i for i in ids if any(i.startswith(a) for a in argv)]
        if not ids:
            sys.exit(f"digest: no thread id starts with {' or '.join(argv)}")
    now, rows = time.time(), []
    for tid in ids:
        try:
            rows.append(digest(tid, now))
        except (OSError, ValueError, TypeError, AttributeError) as e:
            rows.append((True, 0, f"== {printable(tid)}  flags: UNREADABLE ({type(e).__name__}: {printable(str(e))[:200]})"))
    n_open = sum(r[0] for r in rows)
    print(f"threads folder: {home()} | {n_open} open, {len(rows) - n_open} closed | "
          + (f"{len(every) - len(ids)} left out by the prefixes | " if len(ids) < len(every) else "")
          + f"times are UTC; now {time.strftime('%Y-%m-%dT%H:%MZ', time.gmtime(now))}")
    if (home() / "errors.log").exists():
        print(f"hook errors are recorded in {home() / 'errors.log'}")
    # open threads first, each group with the newest activity first, like `thread list`
    for _, _, text in sorted(rows, key=lambda r: (not r[0], -r[1])):
        print("\n" + text)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    main(sys.argv[1:])
