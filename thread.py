#!/usr/bin/env python3
"""thread: long-lived units of work for a coding agent, after GrepMem (arXiv 2611.25123).

A thread is an append-only plain-text log, a current summary and a little metadata,
all under ~/.threads/<id>/. Standard library only, no network. See README.md.
"""
import contextlib
import glob
import io
import itertools
import json
import os
import re
import sys
import time
import unicodedata
import zlib
from pathlib import Path

CAP = 6000  # max characters printed back to the agent per page (the paper's figure)
TYPES = ("user", "assistant", "thinking", "tool_use", "tool_result", "subagent", "notification",
         "compaction", "note", "checkpoint", "event")
HDR = re.compile(r"^=== (\S+) (\S+) (\S+)(?: (.*))? ===$")  # time, session, entry type, tool name
NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,23}")  # a writer's name (`--as`)
JOINED = re.compile(r"joined as ([A-Za-z][A-Za-z0-9_-]{0,23})")  # the body of the event that records it


def home():
    v = os.environ.get("THREADS_HOME")
    if not v:
        return Path.home() / ".threads"
    p = Path(os.path.expanduser(os.path.expandvars(v)))  # settings.json `env` and launchd expand nothing
    if not p.is_absolute():  # a relative path would put thread data in every working folder (ADR 0001)
        die(f"THREADS_HOME must be an absolute path (or start with ~), not {v!r}")
    return p


def die(msg):
    print(f"thread: {msg}", file=sys.stderr)
    sys.exit(1)


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def write(path, text):
    made = not home().exists()
    home().mkdir(parents=True, exist_ok=True, mode=0o700)  # mkdir's mode covers only the leaf
    if made or not os.environ.get("THREADS_HOME"):
        os.chmod(home(), 0o700)  # ~/.threads is always private; a THREADS_HOME that was there keeps its mode
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")  # unique, so parallel writers cannot collide
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", errors="replace", newline="\n") as f:
        f.write(text)
    for attempt in range(40):
        try:
            return os.replace(tmp, path)
        except PermissionError:  # Windows: another process (a hook, antivirus) has the target open
            if attempt == 39:
                os.unlink(tmp)
                raise
            time.sleep(0.025)


def read(path, errors="strict"):
    for attempt in range(40):
        try:
            return path.read_text(encoding="utf-8", errors=errors)
        except PermissionError:  # Windows: the file is being replaced at this moment
            if attempt == 39:
                raise
            time.sleep(0.025)


def printable(s):
    """Log text goes back to a terminal and into the agent's context: drop control characters."""
    return re.sub("[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", "", s)  # C0, C1, bidi overrides


def hid(sid):
    """A writer as an entry header holds it: 8 characters of a session id, `@NAME` whole (a writer
    without a session id), or `-`."""
    s = "".join(str(sid or "-").split()) or "-"
    return s if s.startswith("@") else s[:8]


def entry(ts, sid, kind, body, extra=""):
    sid = hid(sid)
    head = f"=== {ts} {sid} {kind}{' ' + extra if extra else ''} ==="
    # a body line that looks like a header, also once it is printed, is indented: the log stays
    # parseable and a captured line cannot pass for an entry header
    lines = [" " + l if printable(l).startswith("=== ") else l for l in str(body).splitlines()]
    return head + "\n" + "\n".join(lines) + "\n"


# ---- masking of obvious secrets, at the moment text is stored (docs/LIMITS.md) ----
# Every pattern stays on one line and is linear in the text: bounded repeats, no nested quantifiers.

RED = "[redacted]"
PEM_BEGIN = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----(?!.*-----END )")  # BLOCK: PGP
# a key inside a JSON string, its newlines escaped once or twice; the body may hold header lines
# (`Proc-Type: 4,ENCRYPTED`) but never five dashes, so it cannot run on into another BEGIN or END
PEM_ONE_LINE = re.compile(r"(-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----)\\{1,2}[rn](?:[A-Za-z0-9+/=\\:,. ]|-(?!----)){1,20000}?(?=-----END )")
SHAPES = re.compile(r"(?<![A-Za-z0-9])(?:sk-[A-Za-z0-9_-]{17,}|gh[pousr]_[A-Za-z0-9]{20,}"
                    r"|github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}(?![A-Z0-9])"
                    r"|AIza[0-9A-Za-z_-]{35,}|hf_[A-Za-z0-9]{30,}|glpat-[A-Za-z0-9_-]{20,}|npm_[A-Za-z0-9]{36,})")
# the password only, up to the last @ before the host; it holds none of ?#"'<>,)]} so
# `http://localhost:8080?mail=a@b.c` is no user:password@
URL_PASS = re.compile(r"""(?i)(\b[a-z][a-z0-9+.-]{0,20}://[^\s:/@]{0,64}:)[^\s/?#"'<>,)\]}]{1,128}(?=@)""")
BEARER = re.compile(r"(?i)(\bBearer[ \t]+)[A-Za-z0-9._~+/=-]{16,}")
# NAME=value, NAME: value, NAME: type = value, "NAME": "value". The match starts at the first keyword in
# the name (what is before it stays as it is); _KEY and _AUTH count only at the end of the name; _assign
# decides by the name. A type may be a union (`str | None`). A bare value that opens a bracket runs on,
# spaces and quotes too, to a closing bracket at its end or the end of the line: masked, it goes whole.
ASSIGN = re.compile(
    r"""(?i)(TOKEN|SECRET|PASSWORD|PASSWD|API[_-]?KEY|ACCESS_KEY|PRIVATE_KEY|CREDENTIAL"""
    r"""|_KEY(?![A-Za-z0-9_.-])|_AUTH(?![A-Za-z0-9_.-]))"""
    r"""([A-Za-z0-9_.-]{0,40}\\?["']?[ \t]*"""                                       # rest of the name
    r"""(?::[ \t]*[A-Za-z_][\w.]{0,40}(?:\[[\w., |\[\]]{0,80}\])?(?:[ \t]*\|[ \t]*[A-Za-z_][\w.]{0,40}(?:\[[\w., |\[\]]{0,80}\])?){0,4}[ \t]*=|[:=])[ \t]*)"""  # separator
    r"""(\\"[^"\\\n]*\\"|"(?:[^"\\\n]|\\.)*"|'[^'\n]*'"""             # \"v\"  "v"  'v'
    r"""|(?:\\?["'])?[^\s"'\\=>:][^\s"'(\[]*(?:[(\[][^\n]*?(?:[)\]](?=[\s,;}`"']|\Z)|(?=\n)|\Z))?)""")  # bare, or a quote never closed
NAME_HEAD = re.compile(r"[A-Za-z0-9_]*$")  # the part of the name before the keyword
# TOKEN and KEY collide with ML code, so they count only at the end of a lower or mixed case name
# (`api_token` counts, `max_tokens`, `token_dtype` do not); SECRET and PASSWORD count anywhere
ANY_NAME = re.compile(r"(?i)API[_-]?KEY|ACCESS_KEY|PRIVATE_KEY|CREDENTIAL|TOKEN")  # with a long quoted value: a secret
CODE_NAME = re.compile(r"(?i)SECRET|PASSW(?:OR)?D|(?:TOKEN|(?:API[_-]?KEY|ACCESS_KEY|PRIVATE_KEY|CREDENTIAL)S?"
                       r"(?:_PASS(?:PHRASE)?)?|_KEY|_AUTH)$")
PLAIN = re.compile(r"(?i)(?:[\d.,]+|null|none|true|false)[,;:)}\]`]{0,3}")
# a bare value that may be code: a dotted name (`mx.int32`), a type (`int)`), or a call or index with
# balanced brackets, two levels deep at most, on a name path (`os.environ["X"]`); _code decides the rest
_ARG = r"[^()\[\]\n]"
_BR1 = rf"(?:\({_ARG}{{0,200}}\)|\[{_ARG}{{0,200}}\])"
_BR2 = rf"(?:\((?:{_ARG}|{_BR1}){{0,200}}\)|\[(?:{_ARG}|{_BR1}){{0,200}}\])"
CODE = re.compile(rf"""(?!eyJ)([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)((?:{_BR2}(?:\.[A-Za-z_]\w*)*)+)?[,;:)}}\]]{{0,3}}(?=[\s"'\\]|$)""")
PY_TYPES = ("int", "str", "bytes", "float", "bool", "dict", "list", "tuple", "object", "Any")


def _code(m):
    """True when the bare value of an ASSIGN match is code: no digit in its name path (`Pass.word123`,
    `hunter2[0]` are secrets), and a call's name parts are lower case or PascalCase words (`Token(a, b)`;
    `P(ass)` is no call). `k=v` without spaces is a shell or .env line: never code."""
    c = CODE.match(m.string, m.start(3))
    if not c or any(ch.isdigit() for ch in c[1]) or "=" in m[2] and not re.search(r"[ \t]=|=[ \t]", m[2]):
        return False
    if not c[2]:
        return "." in c[1] or c[1] in PY_TYPES
    return c[2][0] == "[" or all(re.fullmatch(r"[a-z_]\w*|(?:[A-Z][a-z]+)+", p) for p in c[1].split("."))


def _assign(m):
    v = m[3]
    q = next((q for q in ('\\"', '"', "'") if v.startswith(q)), "")
    end = q if q and v.endswith(q) and len(v) >= 2 * len(q) else ""
    inner = v[len(q):len(v) - len(end)]
    name = NAME_HEAD.search(m.string, max(0, m.start() - 40), m.start())[0] + m[1] + re.match(r"[\w.-]*", m[2])[0]
    if not inner or inner.startswith(RED):  # an empty or absent value
        return m[0]
    # closing marks after a bare value without brackets (`MAX_TOKENS=512`, {"k": 3}) are not part of it
    tail = "" if q or re.search(r"[(\[{]", inner) else re.search(r"[,;:)}\]`]*$", inner)[0]
    core = inner[:len(inner) - len(tail)]
    pw = re.search(r"(?i)SECRET|PASS", name)  # these mask a number and a bare word too (`PASSWORD=12345`, `password: hunter`)
    number = PLAIN.fullmatch(inner) and inner[0].isdigit()
    if q and number:
        return m[1] + m[2] + q + RED + end + tail  # a quoted number is a string: a PIN, an OTP, a key
    small = PLAIN.fullmatch(inner) and (not number or not pw and sum(c.isdigit() for c in inner) < 6)
    # an environment variable: strict; a count or flag (MAX_TOKENS=512, VITE_E2E_AUTH=1) is not a secret, OTP_TOKEN=847291 is
    if name == name.upper():
        if small:
            return m[0]
        if not q and _code(m):  # Python code, not a shell or .env line
            return m[0]
    else:
        loose = re.search(r"(?i)(?:TOKEN|KEY)S?$", name) and not pw  # takes a small number or a short word (`token: Pool`)
        word = len(core) <= 16 and re.fullmatch(r"[a-z_]+|[A-Z][a-z]+", core)  # one case style: not a random string
        if not CODE_NAME.search(name) and not (q and len(inner) >= 12 and ANY_NAME.search(name)) \
                or PLAIN.fullmatch(inner) and (not number or name.upper().endswith("TOKEN")) \
                or loose and (small or not q and word) \
                or not q and (_code(m) or len(inner) <= 2 and m.string[m.end():m.end() + 1] in ("'", '"')):
            return m[0]  # code: a token id (eos_token = 151643), a word (`token: Pool`), a call, a string prefix (f"...")
    return m[1] + m[2] + q + RED + end + tail


def _mask(text):
    if "PRIVATE KEY-----" in text or "PRIVATE KEY BLOCK-----" in text:  # a PEM or PGP block: the BEGIN and END lines stay, each body line goes
        text = PEM_ONE_LINE.sub(r"\1" + RED, text)
        lines, left = text.split("\n"), 0
        for i, line in enumerate(lines):
            if left and "-----END " not in line and not line.lstrip(" >|\t").startswith("=== "):
                lines[i], left = RED, left - 1
            else:
                k = line.find("-----END ")
                if left and k > 0 and any(c.isalnum() for c in line[:k]):  # key material before the END on its line
                    lines[i] = RED + line[k:]
                # shortcut: at most 200 body lines, so a BEGIN line that is only quoted (docs,
                # a test) cannot blank the rest of a capture; raise it if real keys are longer
                left = 200 if PEM_BEGIN.search(line) else 0
        text = "\n".join(lines)
    text = URL_PASS.sub(r"\1" + RED, SHAPES.sub(RED, text))
    return ASSIGN.sub(_assign, BEARER.sub(r"\1" + RED, text))


def mask(text):
    """Text with the value of obvious secrets replaced by [redacted]; line count unchanged.
    It must never cost a write: on any error the text is stored as it is."""
    try:
        return _mask(text)
    except Exception:
        return text


def append(tid, text):
    # one append-mode write per call, so entries from concurrent sessions do not interleave mid-entry
    text = mask(text)
    path = str(home() / tid / "log.txt")
    try:  # a log edited by hand may not end with a newline: the entry header must start its own line
        with open(path, "rb") as f:
            f.seek(-1, 2)
            if f.read(1) != b"\n":
                text = "\n" + text
    except OSError:
        pass  # no log yet, or an empty one
    if os.name == "nt":
        # the C runtime's O_APPEND seeks and then writes, and text mode splits the write at each
        # newline: parallel writers lose data. FILE_APPEND_DATA appends atomically in the kernel.
        import ctypes
        import msvcrt
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create = k32.CreateFileW
        create.restype = ctypes.c_void_p
        create.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                           ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        handle = create(path, 0x4, 0x7, None, 4, 0x80, None)  # append, share all, OPEN_ALWAYS
        if handle in (None, ctypes.c_void_p(-1).value):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_BINARY)
        except OSError:
            k32.CloseHandle(ctypes.c_void_p(handle))
            raise
    else:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        data = text.encode("utf-8", "replace")  # a lone surrogate must not stop capture
        size, done = os.fstat(fd).st_size, 0
        try:
            while data:  # normally one write; a short write (full disk) must not cut an entry silently
                n = os.write(fd, data)
                done, data = done + n, data[n:]
        except OSError:
            # take the cut entry out again, so the retry does not store the turn twice; only when
            # nothing was appended after it (another session writes the same log under its own lock)
            with contextlib.suppress(OSError):
                if done and os.fstat(fd).st_size == size + done:
                    os.ftruncate(fd, size)
            raise
    finally:
        os.close(fd)


# ---- threads ----

def meta(tid):
    m = json.loads(read(home() / tid / "meta.json"))  # invalid JSON or encoding is a ValueError too
    if not isinstance(m, dict) or any(k not in m for k in ("id", "title", "kind", "status")):
        raise ValueError(f"the meta.json of thread {tid} is damaged")
    return m


def save_meta(tid, m):
    m["id"] = tid  # the folder name is the id: a folder renamed by hand is written where it was read
    write(home() / tid / "meta.json", json.dumps(m, indent=1))


def all_ids():
    return sorted(p.parent.name for p in home().glob("*/meta.json"))


def resolve(ref):
    ids = all_ids()
    if ref in ids:
        return ref
    if not ref.strip():  # '' is a prefix of every id
        die("give a thread id; `thread list` shows them")
    hits = [i for i in ids if i.startswith(ref)]
    line = ref.isascii() and ref.isdigit()  # may be meant as a log line number
    if not hits:
        die(f"no thread '{ref}': `thread list --all` shows the ids"
            + (f"; a log line is read with `thread show {ref}`" if line else ""))
    if len(hits) > 1:
        die(f"'{ref}' is ambiguous: {', '.join(hits)}; give the full id, e.g. `thread open {hits[0]}`")
    if line:
        print(f"thread: '{ref}' taken as a prefix of thread {hits[0]}; a log line is read with "
              f"`thread show {ref}`", file=sys.stderr)
    return hits[0]


NO_SUMMARY = "(summary.md is missing: this is the last checkpoint entry of the log; `thread checkpoint` writes the file again)"


def is_open(tid):
    try:
        return meta(tid)["status"] == "open"
    except (OSError, ValueError):
        return False  # removed or unreadable


def generation(tid):
    """Changes when a thread is closed or replaced by a new one of the same id, so a session
    bound before that is not captured into what came after."""
    m = meta(tid)
    return f"{m.get('uid')}/{m.get('closes', 0)}"


def summary(tid):
    """The text of summary.md; when the file is gone, the last checkpoint entry of the log."""
    p = home() / tid / "summary.md"
    if p.exists():
        return read(p, errors="replace")  # a stray byte must not silence a hook
    last = None
    for e in entries(tid):
        if e[3] == "checkpoint":
            last = e[5]
    return "" if last is None else f"{NO_SUMMARY}\n{last}"


def entries(tid):
    """Yield (lineno, ts, session, kind, extra, body) for each entry in the log."""
    p = home() / tid / "log.txt"
    if not p.exists():
        return
    cur = None
    with open(p, encoding="utf-8", errors="replace") as f:
        for n, line in enumerate(f, 1):
            m = HDR.match(line.rstrip("\n"))
            if m:
                if cur:
                    yield (*cur[:5], "".join(cur[5]).rstrip("\n"))
                cur = [n, m[1], m[2], m[3], m[4] or "", []]
            elif cur:
                cur[5].append(line)
    if cur:
        yield (*cur[:5], "".join(cur[5]).rstrip("\n"))


def log_lines(tid):
    p = home() / tid / "log.txt"
    return p.read_text(encoding="utf-8", errors="replace").splitlines() if p.exists() else []


def names(lines):
    """{session id as in headers: [(log line index of the event, name)]} from the `joined as` events
    of a log, oldest first. A name is kept as an event, not in the header: old logs and every header
    parser stay as they were. A writer without a session id is named by its header (`@NAME`)."""
    out = {}
    for i, l in enumerate(lines[:-1]):
        j = JOINED.fullmatch(lines[i + 1])
        h = j and HDR.match(l)
        # not a tool_result whose call id is "event", not `-` or `@NAME`, and the body is the one line
        if h and h[3] == "event" and not h[4] and h[2] != "-" and not h[2].startswith("@"):
            more = next((m for m in itertools.islice(lines, i + 2, None) if m.strip()), None)
            if more is None or HDR.match(more):
                out.setdefault(h[2], []).append((i, j[1]))
    return out


def named(nm, sid, i=None):
    """The name of writer `sid` at log line index i (None: at the end of the log), or None:
    a name applies from its event on."""
    if sid.startswith("@"):
        return sid[1:]
    return next((n for j, n in reversed(nm.get(sid, [])) if i is None or j <= i), None)


def writer_ids(lines):
    """The writers of a log as its headers hold them, in order of their first entry."""
    return list(dict.fromkeys(h[2] for h in map(HDR.match, lines) if h))


def writer_list(sids, nm):
    return ", ".join(f"{named(nm, s)} ({s})" if named(nm, s) else s for s in sids) or "none"


def by_filter(tid, lines, who, nm, strict=True):
    """`--by`, resolved once per log: a test on (session, header line index). An exact name wins;
    `@NAME` is that writer without a session id; otherwise a session id prefix that only one writer
    of the log has. None when no single writer matches and not strict."""
    if not who.strip():
        die("--by takes a name or a session id prefix")
    sids = writer_ids(lines)
    if not who.startswith("@") and who in {n for evs in nm.values() for _, n in evs} | {s[1:] for s in sids if s[:1] == "@"}:
        return lambda s, i: named(nm, s, i) == who
    if who.startswith("@"):
        hits = [who] if who in sids else []
    else:
        hits = [s for s in sids if s[:1] != "@" and (s.startswith(who) or len(s) == 8 and who.startswith(s))]
    if len(hits) == 1:
        return lambda s, i: s == hits[0]
    if not strict:
        return None  # --all: a log where the prefix names no writer, or more than one, is skipped
    die(f"--by {who}: {'more than one writer has that session id prefix' if hits else 'no writer by that name or session id'}"
        f" in the log of {tid}; its writers: {writer_list(sids, nm)}")


def check_name(tid, me, name, takeover=None):
    """Dies when another writer than `me` (as headers hold it) holds or ever held `name` in tid's
    log, or when the name is a writer's session id there (as headers hold it): `--by` would read the
    name and never that writer. `takeover`: None where the command has no --takeover. Run it unlocked
    first, so a taken name fails before anything is printed or changed, then again in `claimed`."""
    if not name:
        return
    lines = log_lines(tid)
    nm, sids = names(lines), writer_ids(lines)
    ids = [s for s in sids if s == name]
    if ids:
        die(f"the name {name} is the session id of a writer of {tid} ({', '.join(ids)}); choose another")
    held = [s for s in sids if s != hid(me) and (s == "@" + name or name in (n for _, n in nm.get(s, [])))]
    if held and not takeover:
        die(f"the name {name} is taken in {tid} by {', '.join(held)}; choose another"
            + (", or pass --takeover to continue under it" if takeover is not None else "")
            + f". Writers: {writer_list(sids, nm)}")


@contextlib.contextmanager
def claimed(tid, me, name, takeover=None):
    """`--as NAME`: the thread lock held while the name is checked and its first use appended, so two
    writers cannot take one name at once (taken before any session lock, as `locked` orders them).
    Keep the block short: a lock older than LOCK_STALE is taken over."""
    if not name:
        yield
        return
    with locked("", tid):
        check_name(tid, me, name, takeover)
        yield


def join(tid, sid, name):
    """The `joined as` event, when the name is new for session sid in tid; inside `claimed`."""
    if name and state_path(sid) and named(names(log_lines(tid)), hid(sid)) != name:
        append(tid, entry(now(), sid, "event", f"joined as {name}"))


def tag(sid, nm, i):
    n = named(nm, sid, i)
    return f" by {n}" if n else ""


# ---- sessions and capture ----

def session_id():
    # an `@` writer comes only from a checked `--as`: a session id cannot pass for one
    return (os.environ.get("CLAUDE_CODE_SESSION_ID") or "").lstrip("@")


def state_path(sid):
    if not re.fullmatch(r"[\w-]+", sid or ""):  # sid becomes a file name
        return None
    return home() / ".sessions" / f"{sid}.json"


def state(sid):
    p = state_path(sid)
    try:
        st = json.loads(read(p)) if p and p.exists() else None
    except (ValueError, FileNotFoundError):
        st = None
    return st if isinstance(st, dict) else None  # corrupt state file: start over, do not crash


def bound(st):
    """The thread a session state is validly bound to, or None."""
    tid = (st or {}).get("thread")
    if isinstance(tid, str) and is_open(tid) and st.get("gen") == generation(tid):
        return tid
    return None  # detached, or the thread was closed or removed since this session bound to it


def active(sid):
    return bound(state(sid))


def find_transcript(sid):
    base = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    hits = glob.glob(os.path.join(glob.escape(base), "projects", "*", f"{sid}.jsonl"))
    return hits[0] if hits else None


def own_transcript(path, sid):
    """False for a transcript file that is named after another session and holds no line of sid,
    and for a subagent's own file (<sid>/subagents/agent-<id>.jsonl): its lines carry sid too."""
    if Path(path).name == f"{sid}.jsonl" or not os.path.isfile(path):
        return True  # not a file: handled as before (nothing captured, or an error in errors.log)
    if Path(path).parent.name == "subagents":
        return False
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if sid in line:
                try:
                    if json.loads(line).get("sessionId") == sid:
                        return True
                except (ValueError, AttributeError):
                    pass
    return False


def flat(content):
    if isinstance(content, str):
        return content
    out = []
    for b in content or []:
        if isinstance(b, dict):
            t = b.get("text")
            t = "" if t is None else t if isinstance(t, str) else json.dumps(t, ensure_ascii=False)
            out.append(t if b.get("type") == "text" else f"[{b.get('type')}]")
    return "\n".join(out)


# `thread <command>` in command position: at the start of a line or after ; & | ( and, optionally,
# VAR=value assignments, a python launcher and a path. A mere mention in an argument does not count.
THREAD_CALL = re.compile(
    r"""(?m)(?:^|[;&|({!`])[ \t]*"""  # command position; a line start is one too, so no \s*: a blanked heredoc body would be quadratic
    r"""(?:(?:rtk|time|command|exec|xargs|sudo|do|then|else|timeout\s+\S+)\s+"""
    r"""|(?:\S*/)?env\s+(?:-u\s+\S+\s+|-\S+\s+)*)*"""
    r"""(?:\w+=\S*\s+)*"""                                                      # VAR=value
    r"""(?:(?:\S*python[\d.]*(?:\.exe)?|py(?:\.exe)?)\s+(?:-\S+\s+)*|uv\s+run\s+)?"""  # launcher
    r"""["']?(?:\S*[/\\])?thread(?:\.py|\.cmd)?["']?\s+(grep|note|checkpoint|close|open|show|export)(?=\s|$)""")
# a heredoc opener: <<WORD, <<'WORD', <<"WORD", <<\WORD, <<-WORD (not the here-string <<<)
OPENER = re.compile(r"""(?<!<)<<(?!<)(-)?[ \t]*(?:'([^'\n]+)'|"([^"\n]+)"|\\?([\w-]+))""")
INPUT_KEY = re.compile(r"(?:description|timeout|run_in_background|dangerouslyDisableSandbox): ")  # Bash's other keys
THREAD_WORD = re.compile(r"\b(?:grep|note|checkpoint|close|open|show|export)\b")
QUOTED = re.compile(r"""'[^']*'|"(?:[^"\\]|\\.)*"|\\.""")  # \\. : an escaped character outside quotes (`'\\''`)
COMMENT = re.compile(r"(?m)(?:^|(?<=\s))#.*")
ONLY_CD = re.compile(r"\s*cd(?:\s+\S+)?\s*$")


def _blank(s):
    return re.sub(r"[^\n]", " ", s)


# what a shell scan stops at: a quoted span (to the end when never closed), an escaped character,
# a comment, a heredoc opener, a newline
SHELL_TOKEN = re.compile(r"""'[^']*(?:'|\Z)|"(?:[^"\\]|\\.)*(?:"|\Z)|\\.|(?<!\S)#[^\n]*|<<|\n""", re.S)
ARG_TOKEN = re.compile(r"""'[^']*(?:'|\Z)|"(?:[^"\\]|\\.)*(?:"|\Z)|\\.|[;&|)`\n]""", re.S)


def _heredocs(command):
    """[(position of a heredoc opener, start and end of its body)]: the body runs from the newline that
    ends the opener's line through the line that holds only its delimiter (tabs before it after <<-).
    The bodies of one line's openers follow each other in order. An opener in quotes or a comment, or
    one whose delimiter never comes, is none."""
    out, waiting, i, n = [], [], 0, len(command)
    if "<<" not in command:
        return out
    while True:
        t = SHELL_TOKEN.search(command, i)
        if not t:
            return out
        i = t.end()
        h = OPENER.match(command, t.start()) if t[0] == "<<" else None
        if h:
            waiting.append((t.start(), h[2] or h[3] or h[4], h[1]))
            i = h.end()
        elif t[0] == "\n" and waiting:
            j = t.start()
            for at, word, tabs in waiting:
                k, end = j + 1, None
                while k <= n:
                    e = command.find("\n", k)
                    e = n if e < 0 else e
                    if (command[k:e].lstrip("\t") if tabs else command[k:e]) == word:
                        end = e
                        break
                    k = e + 1
                if end is None:
                    break
                out.append((at, j, end))
                j = end
            waiting, i = [], max(j, i)


def _shell(command):
    """A shell command without what only mentions a thread command: heredoc bodies, quoted text, comments.
    Blanked in place, newlines kept, so a position in it is the same position in the command."""
    for _, b, e in _heredocs(command):
        command = command[:b] + _blank(command[b:e]) + command[e:]
    # a # in quotes is no comment
    command = QUOTED.sub(lambda m: re.sub(r"[^\n]", "_", m[0]) if m[0][0] == "\\" else m[0][0] + _blank(m[0][1:-1]) + m[0][-1]
                         if THREAD_WORD.search(m[0]) else m[0].replace("#", "_"), command)
    return COMMENT.sub(lambda m: _blank(m[0]), command)


def _arg_end(command, i):
    """Where the arguments of a command that starts before i end: at a ; & | ) ` or newline outside quotes."""
    while True:
        t = ARG_TOKEN.search(command, i)
        if not t:
            return len(command)
        if t[0] in ";&|)`\n":
            return t.start()
        i = t.end()


def quiet(command):
    """The command with the text of its `thread note|checkpoint|close` calls (their heredoc body or
    argument) blanked in place: that text is logged as the note itself, so grep must not find it twice."""
    s, out, docs = _shell(command), list(command), _heredocs(command)
    for m in THREAD_CALL.finditer(s):
        if m[1] in ("note", "checkpoint", "close"):
            end = _arg_end(command, m.end())
            out[m.end():end] = _blank(command[m.end():end])
            for at, b, e in docs:
                if m.end() <= at < end:
                    out[b:e] = _blank(command[b:e])
    return "".join(out)


def thread_cmds(command):
    """The `thread` commands (grep, note, checkpoint, close, open, show, export) a shell command
    runs. Text that only mentions them (a heredoc body, a quoted commit message) does not count."""
    return {m[1] for m in THREAD_CALL.finditer(_shell(command))}


def only_thread(command):
    """True when a shell command runs nothing but `thread` (after an optional `cd`): what it
    prints is the log again. `pytest && thread open a` prints pytest's output too."""
    parts = re.split(r"&&|\|\||[;&|\n]", re.sub(r"\d*>&\d*", " ", _shell(command)))
    return all(not p.strip() or ONLY_CD.match(p) or THREAD_CALL.match(p) for p in parts)


def tool_input(inp):
    """A tool call as `key: value` lines, strings raw: commands and paths are searchable as typed."""
    if not isinstance(inp, dict):
        return json.dumps(inp, ensure_ascii=False)
    return "\n".join(f"{k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}"
                     for k, v in inp.items())


REPORT = ("Another Claude session sent a message", "<agent-message", "<cross-session-message")


def render(line, own=None, since=None, seen=None):
    """One transcript JSONL line -> log entries. Raises on a line it cannot read.

    `own` is the session being captured; lines that carry another session's id belong to that
    session's own transcript. `since` is the moment a forked session began: its file starts with
    a copy of the parent's lines (under the fork's id, with their old timestamps).

    shortcut: reads Claude Code's transcript JSONL, which is not a documented format;
    revisit when a Claude Code release changes it (tests/test_thread.py pins the shape).
    """
    if not line.strip():
        return ""
    since = since if isinstance(since, str) else None  # a damaged state file
    d = json.loads(line)
    if not isinstance(d, dict) or d.get("isSidechain"):
        return ""
    if seen is not None and d.get("uuid"):
        if d["uuid"] in seen:
            return ""  # Claude Code sometimes writes a line again; one copy is enough
        seen.add(d["uuid"])
    if own and d.get("sessionId") and d["sessionId"] != own:
        return ""
    if d.get("type") == "attachment":
        # whatever arrives while a turn is running is delivered as a queued attachment: the
        # user's own words, a subagent's notice or report
        att = d.get("attachment")
        prompt = att.get("prompt") if isinstance(att, dict) and att.get("type") == "queued_command" else None
        if not isinstance(prompt, str):
            return ""
        d = {**d, "type": "user", "message": {"content": prompt}}
    if d.get("type") not in ("user", "assistant"):
        return ""
    ts, sid, role = "".join(str(d.get("timestamp") or "").split()) or now(), str(d.get("sessionId") or "").lstrip("@"), d["type"]
    if since and (not d.get("timestamp") or ts[:19] <= since[:19]):  # no time: it cannot be shown to be later
        return ""
    content = (d.get("message") or {}).get("content")
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    out = []
    for b in content or []:
        if not isinstance(b, dict):
            continue
        t = b.get("type")
        if t == "text":
            text = b.get("text", "")
            text = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)
            start, kind = text.lstrip(), role
            if role == "user":  # not everything on a user line was said by the user
                if d.get("isCompactSummary"):
                    kind = "compaction"  # Claude Code's own summary at a compaction
                elif start.startswith(REPORT):
                    kind = "subagent"  # a report handed back by another agent
                elif start.startswith("<task-notification>"):
                    kind = "subagent" if "<subagent_tokens>" in text else "notification"
                elif d.get("isMeta"):
                    continue  # injected by Claude Code: skill bodies, reminders
            out.append(entry(ts, sid, kind, text))
        elif t == "thinking":
            if b.get("thinking"):
                out.append(entry(ts, sid, "thinking", b["thinking"]))
        elif t == "tool_use":  # the id in the header ties a result to its call
            name = "_".join(str(b.get("name", "")).split()) or "tool"
            out.append(entry(ts, sid, "tool_use", tool_input(b.get("input")),
                             f"{name} {'_'.join(str(b.get('id') or '-').split())}"))
        elif t == "tool_result":
            out.append(entry(ts, sid, "tool_result", flat(b.get("content")),
                             "_".join(str(b.get("tool_use_id") or "-").split())))
        else:
            out.append(entry(ts, sid, role, f"[{t}]"))  # images and other binary blocks
    return "".join(out)


LOCK_STALE = 5  # seconds; a capture takes well under one, so an older lock belongs to a dead process
LOCK_WAIT = LOCK_STALE + 3  # seconds; never wait for ever: a hook that hangs holds up every turn
_held = set()


@contextlib.contextmanager
def locked(sid, tid=None):
    """One process at a time reads a session's offset, appends and saves the offset: without this,
    parallel `thread` commands store the same transcript lines several times. With `tid` the lock
    is the thread's: one checkpoint or close of it at a time. Order: thread lock, then session lock."""
    p = state_path(sid)
    lock = home() / tid / ".lock" if tid else p and p.with_suffix(".lock")
    sid = ("thread", tid) if tid else sid
    if not lock or sid in _held:
        yield
        return
    if not tid:  # the folder of a thread is there, or the thread was removed: do not make it again
        home().mkdir(parents=True, exist_ok=True, mode=0o700)
        lock.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    end = time.monotonic() + LOCK_WAIT
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            break
        except (FileExistsError, PermissionError) as e:  # PermissionError: Windows, while it is being deleted
            if isinstance(e, PermissionError) and not lock.exists() and not os.access(lock.parent, os.W_OK):
                raise PermissionError(e.errno, "the folder is not writable (no lock file can be made)",
                                      str(lock.parent)) from None
            if time.monotonic() > end:
                raise TimeoutError(e.errno, f"no lock after {LOCK_WAIT} s", str(lock)) from None
            try:
                if abs(time.time() - lock.stat().st_mtime) > LOCK_STALE:  # abs: a lock dated in the future (clock set back, folder copied) is dead too
                    os.unlink(lock)  # its holder died; two waiters doing this at once is the rare leftover race
                    continue
            except OSError:
                continue
            time.sleep(0.02)
    _held.add(sid)
    try:
        yield
    finally:
        _held.discard(sid)
        with contextlib.suppress(OSError):
            os.unlink(lock)


def transcript_lines(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    if lines and not lines[-1].endswith("\n"):
        lines.pop()  # half-written line; take it next time
    return lines


def mark(line):
    """What names a transcript line wherever it moves in its file: its uuid, else its time; or None."""
    try:
        d = json.loads(line)
        v = d.get("uuid") and f"u:{d['uuid']}" or d.get("timestamp") and f"t:{d['timestamp']}"
        return v if isinstance(v, str) else None
    except Exception:
        return None


MARKS = 10  # captured lines whose marks the state keeps, to find the place again after a rewrite


def marked_at(line, m):
    return m[2:] in line and mark(line) == m  # the substring test first: a line may be megabytes of JSON


def relocate(lines, marks):
    """(the index after the last captured line in a rewritten file, whether a uuid placed it), or
    None when no stored mark is left. The latest stored mark still present wins; where it occurs
    more than once (a timestamp shared by several lines, a line written twice), the place with the
    longest run of the stored marks before it, the earliest of equals, so no new line is skipped."""
    known = [(j, m) for j, m in enumerate(marks) if isinstance(m, str)]
    want = {m for _, m in known}
    seq = [(i, m) for i, l in enumerate(lines) for m in [mark(l) if any(w[2:] in l for w in want) else None]
           if m in want]  # the file's lines that carry a stored mark, in order
    best = None
    for q in range(len(known) - 1, -1, -1):
        for p, (i, m) in enumerate(seq):
            if m != known[q][1]:
                continue
            run = 0
            while run <= min(p, q) and seq[p - run][1] == known[q - run][1]:
                run += 1
            if best is None or run > best[0]:
                best = (run, i, q)
        if best:
            break
    if not best:
        return None
    run, i, q = best
    uid = any(m.startswith("u:") for _, m in known[q - run + 1:q + 1])  # a time alone may be a new line's
    first, k = i + 1, known[q][0] + 1
    while k < len(marks) and first < len(lines) and mark(lines[first]) == marks[k]:  # lines after it with no or other marks
        first, k = first + 1, k + 1
    return first, uid


def uncaptured(st, lines):
    """(index of the first uncaptured transcript line, the mark of the file's first line)."""
    first = st.get("offset", 0)
    marks = st.get("marks")
    if not isinstance(marks, list):
        marks = [st["last"]] if isinstance(st.get("last"), str) else []  # a state from before `marks`
    if not isinstance(first, int) or first < 0:
        first, marks = 0, []  # the state is damaged
    known = [(j, m) for j, m in enumerate(marks) if isinstance(m, str)]
    uids = [x for x in known if x[1].startswith("u:")]
    found = False  # a uuid seen where it was or found again: the same file, whatever its first line
    if known:
        # the captured lines are where they were: every stored mark at its place (one alone may be
        # a time that a new line shares)
        if all(0 <= first - len(marks) + j < len(lines) and marked_at(lines[first - len(marks) + j], m) for j, m in known):
            found = bool(uids)
        else:
            # rewritten (a resume after a compaction): go on after the last captured line still
            # there, found by its mark; capture from the start only when none is left
            first, found = relocate(lines, marks) or (0, False)
    if first > len(lines):
        first = 0
    # the first line names the file: another one means a new file at the same path, however long.
    # A state written before this was stored has none and is trusted as before.
    head = f"{len(lines[0])}-{zlib.crc32(lines[0].encode('utf-8', 'replace')):08x}" if lines else None
    if st.get("head") not in (None, head) and not found:
        first = 0
    return first, head


def captured_uuids(st):
    """The uuids of the last captured lines: a copy of one written again later is not logged twice."""
    marks = st.get("marks")
    return {m[2:] for m in marks if isinstance(m, str) and m[:2] == "u:"} if isinstance(marks, list) else set()


def pending(st, path, sid):
    """What a capture of the session would append now, as entry text; reads only."""
    lines, seen, out = transcript_lines(path), captured_uuids(st), []
    for line in lines[uncaptured(st, lines)[0]:]:
        with contextlib.suppress(Exception):
            out.append(render(line, sid, st.get("since"), seen))
    return "".join(out)


def capture(sid, tpath=None):
    """Append the uncaptured part of the session transcript to the session's active thread.
    Returns the number of transcript lines that produced entries."""
    with locked(sid):
        return _capture(sid, tpath)


def _capture(sid, tpath):
    st = state(sid)
    if not st:
        return 0
    was = st.get("thread")
    tid = st["thread"] = bound(st)  # None also when it was closed or removed by another session
    if isinstance(was, str) and not tid:
        st["lost"] = was  # kept until the session's next command has said so (see target)
    if tpath and not own_transcript(tpath, sid):
        tpath = None  # another session's file: its length must not become this session's offset
    tpath = tpath or find_transcript(sid)
    if tpath and os.path.exists(tpath):
        lines = transcript_lines(tpath)
        first, head = uncaptured(st, lines)
        parts, seen = [], captured_uuids(st)
        for n, line in enumerate(lines[first:] if tid else [], first + 1):
            try:
                parts.append(render(line, sid, st.get("since"), seen))
            except Exception as e:  # an unknown line shape must not block the lines after it
                parts.append(entry(now(), sid, "event",
                                   f"capture skipped transcript line {n}: {type(e).__name__}"))
        parts = [x for x in parts if x]
        if parts:
            append(tid, "".join(parts))
        st["offset"], st["head"] = len(lines), head  # with no thread (detached) the lines are skipped for good
        st["marks"] = [mark(l) for l in lines[-MARKS:]]
        st.pop("last", None)  # kept by an earlier version; `marks` replaces it
        write(state_path(sid), json.dumps(st))
        return len(parts)
    write(state_path(sid), json.dumps(st))
    return 0


def detach(sid):
    with locked(sid):
        st = state(sid)
        if st:
            st["thread"] = None
            st.pop("lost", None)
            write(state_path(sid), json.dumps(st))


def bind(sid, tid, name=None, takeover=None):
    """Make tid the session's active thread. The transcript so far goes to the previous thread.
    A session that never had a thread is captured from its start (a fork: from the fork on)
    (backfill); otherwise capture starts here. `name` (`--as`) is checked and recorded in tid's log
    as a `joined as` event when it is new for this session there; it names the session's entries of
    tid from the event on. Returns the number of backfilled transcript lines."""
    if not state_path(sid):
        print("(no Claude Code session id: nothing bound, nothing will be captured"
              + ("; without one, `--as NAME` goes on `thread note`, `thread checkpoint` and `thread close`)" if name else ")"))
        return 0
    # before the binding and the backfill: the name covers what is backfilled
    with claimed(tid, sid, name, takeover):
        join(tid, sid, name)
    with locked(sid):  # the whole switch, so a hook cannot capture in the middle of it
        st = state(sid) or {"offset": 0, "fresh": True}
        fresh = st.pop("fresh", False)  # never bound: no state yet, or a fork marked by the hook
        st.pop("name", None)  # kept here by an earlier version; a name lives in the log of its thread
        if fresh:
            start = st.pop("start", 0)  # a fork: its transcript length at its SessionStart
            st["offset"] = start if isinstance(start, int) else 0
        else:
            write(state_path(sid), json.dumps(st))
            capture(sid)  # to the previous thread; with none, this skips what came before
            st = state(sid)
            if not find_transcript(sid):
                # no transcript in reach to skip: a later hook, which is given its path, must not
                # go back before this second
                st["since"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 1))
        st["thread"], st["gen"] = tid, generation(tid)
        st.pop("lost", None)
        write(state_path(sid), json.dumps(st))
        n = capture(sid)
        if fresh and not find_transcript(sid):
            print(f"(this session's transcript is not in reach yet: its earlier lines are captured "
                  f"into {tid} at the end of this turn)")
        return n if fresh else 0


def try_capture(sid):
    """Capture ahead of a deliberate entry; a failure must not cost the entry itself."""
    try:
        capture(sid)
    except Exception as e:
        print(f"thread: capture failed ({type(e).__name__}: {e}); continuing", file=sys.stderr)


def target(args):
    if getattr(args, "thread", None) is not None:  # -t '' is an error, not the active thread
        return resolve(args.thread)
    tid = active(session_id())
    if not tid:
        st = state(session_id()) or {}
        was = st.get("lost") or st.get("thread")  # "lost": a hook's capture cleared the binding first
        if isinstance(was, str):
            detach(session_id())  # said once; from here on the session is simply unbound
            die(f"thread {was} was closed or removed by another session, so this session is no longer "
                f"captured: `thread open {was}` (or `thread reopen {was}`) to continue, or pass -t <id>")
        die("no active thread: run `thread open <id>` or pass -t <id>")
    return tid


def stdin_ready(seconds=5):
    """False when stdin is an open pipe that sends nothing: an agent's shell can hand over one
    that never ends, and reading it would wait forever."""
    try:
        if os.name == "nt":
            import ctypes
            import msvcrt
            handle = ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdin.fileno()))
            waiting, end = ctypes.c_ulong(), time.time() + seconds
            while time.time() < end:
                peek = ctypes.windll.kernel32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(waiting), None)
                if not peek or waiting.value:
                    return True  # not a pipe, a closed pipe, or data is waiting
                time.sleep(0.05)
            return False
        import select
        return bool(select.select([sys.stdin], [], [], seconds)[0])
    except (ValueError, OSError, TypeError, AttributeError):
        return True  # not a real file (tests), or it cannot be watched


def stdin_text():
    """Stdin as text. Windows PowerShell 5.1 sends UTF-16 (`>` files, some pipes): read as UTF-8 it
    would be stored with a NUL between letters, which no search finds. Other bytes that are not
    UTF-8 (cp1252) become U+FFFD, as before."""
    raw = getattr(sys.stdin, "buffer", None)
    if raw is None:
        return sys.stdin.read()  # not a real file (tests)
    data = raw.read()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = data.decode("utf-16", "replace")  # the mark says which byte order
    elif b"\0" in data:  # no mark: ASCII text in UTF-16 has its NULs at the odd places (LE) or the even ones
        le = data[1::2].count(0) >= data[0::2].count(0)
        text = data.decode("utf-16-le" if le else "utf-16-be", "replace")
    else:
        text = data.decode("utf-8", "replace")
    return text.replace("\0", "").replace("\r\n", "\n").replace("\r", "\n")


def read_text(parts):
    parts = parts[1:] if parts[:1] == ["--"] else parts
    if not parts:
        if sys.stdin is None or sys.stdin.isatty():
            die("no text: pass it as arguments or on stdin")
        if not stdin_ready():
            die("no text arrived on stdin within 5 s: pass it as arguments or a heredoc")
    text = (" ".join(parts) if parts else stdin_text()).lstrip("\ufeff")  # PowerShell may add a BOM
    if not text.strip():
        die("empty text")
    return text.strip()


# ---- commands ----

def since_checkpoint(tid):
    since = []
    for e in entries(tid):
        if e[3] == "checkpoint":
            since = []
        elif e[3] != "event":
            since.append(e)
    return since


def by_type(since):
    """What a list of entries is made of, most frequent entry type first: `3 tool_use, 1 note`."""
    n = {}
    for e in since:
        n[e[3]] = n.get(e[3], 0) + 1
    return ", ".join(f"{v} {k}" for k, v in sorted(n.items(), key=lambda kv: -kv[1]))


def activity(tid):
    """Time of the last write to the thread's log; 0 when it has none."""
    log = home() / tid / "log.txt"
    return log.stat().st_mtime if log.exists() else 0


def show_cmd(tid, n, cur):
    """The command that prints log line n of tid whole; it names the thread unless that is the
    caller's active thread, so the hint as printed never shows a line of another thread."""
    return f"thread show {'' if tid == cur else f'-t {tid} '}{n}"


def brief(tid, e, cur, nm={}):
    """An entry as `thread open` prints it: `[time type] text` (`[time type by name]` for a named
    writer), clipped at 600 characters."""
    # later lines of an entry are indented: a captured line cannot pass for the `[time type]` start of one
    return (f"[{e[1]} {e[3]}{tag(e[2], nm, e[0] - 1)}] " + re.sub(r"\n(?=[^\n])", "\n  ", e[5][:600])
            + (f"… [clipped; {show_cmd(tid, e[0], cur)}]" if len(e[5]) > 600 else ""))


def show(tid, cur=None, own=""):
    m = meta(tid)
    print(printable(f"# {m['title']}  [{tid}]  kind={m['kind'] or '-'}  status={m['status']}") + "\n")
    print(printable(summary(tid).strip()) or "(no checkpoint yet)")
    since = since_checkpoint(tid)
    if not since:
        if summary(tid).strip():
            print("\n-- 0 entries since the last checkpoint: the summary is current. --")
        return
    nm = names(log_lines(tid))
    notes = [e for e in since if e[3] == "note"]
    msgs = [e for e in since if e[3] in ("user", "assistant", "subagent")][-6:]
    picked = sorted(notes + msgs)
    text = printable("\n".join(brief(tid, e, cur, nm) for e in picked))
    while len(text) > CAP and len(picked) > 1:  # whole entries go, oldest message first, notes last
        picked.remove(next((e for e in picked if e[3] != "note"), picked[0]))
        text = f"[{len(notes) + len(msgs) - len(picked)} left out, oldest messages first]\n" + printable("\n".join(brief(tid, e, cur, nm) for e in picked))
    own, others = hid(own) if state_path(own) else None, {}  # a reader without a session id has no entries
    for e in since:
        if e[2] != own:
            others[e[2]] = others.get(e[2], 0) + 1
    if others:  # a joining session should know it is not alone
        label = {s: named(nm, s) or s for s in others}
        twice = {n for n in label.values() if list(label.values()).count(n) > 1}  # one name, two sessions (--takeover)
        print(printable("\n-- other sessions wrote here since the last checkpoint: " + ", ".join(
            f"{label[s]}{f' ({s})' if label[s] in twice else ''} {k}" for s, k in sorted(others.items(), key=lambda kv: -kv[1]))
            + " entries; `--by <name|id>` on grep and show reads one --"))
    print(f"\n-- {len(since)} entries since the last checkpoint ({by_type(since)}); "
          f"notes and latest messages: --")
    print(text)
    print("-- `thread grep <regex>` for more; `thread checkpoint` once caught up --")


def who(sid, name):
    """The caller as a writer: its session id, or `@NAME` for a named writer without one."""
    return sid if state_path(sid) or not name else "@" + name


def takeover(a, sid):
    """--takeover for `claimed`: None when it cannot apply (no session id: the error has no hint of it)."""
    if a.takeover and not a.name:
        die("--takeover goes with --as NAME")
    if a.takeover and not state_path(sid):
        die("--takeover needs a Claude Code session id (CLAUDE_CODE_SESSION_ID)")
    return a.takeover if state_path(sid) else None


def cmd_new(a):
    title = printable(" ".join(" ".join(a.title).split()))  # one line, single spaces
    if not title:
        die("empty title")
    base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:50].strip("-") or "thread"
    tid, n = base, 1
    home().mkdir(parents=True, exist_ok=True, mode=0o700)
    while True:
        try:
            os.mkdir(home() / tid, 0o700)  # exclusive: two `thread new` with one title get two ids
            break
        except FileExistsError:
            n += 1
            tid = f"{base}-{n}"
    save_meta(tid, {"id": tid, "title": title, "kind": printable(" ".join((a.kind or "").lower().split())), "status": "open",
               "created": now(), "cwd": os.path.realpath(os.getcwd()), "uid": os.urandom(4).hex()})
    sid = session_id()
    was = active(sid)
    with claimed(tid, who(sid, a.name), a.name):  # a new log: only a race can have taken the name
        join(tid, sid, a.name)
        append(tid, entry(now(), who(sid, a.name), "event", f"created: {title}"))
    n = bind(sid, tid, a.name)
    print(f"created thread {tid}"
          + (f"; this session is now captured into it, no longer into {was}" if was else "")
          + (f"; {n} earlier transcript lines of this session were captured into it" if n else ""))


LIVE = 120  # seconds; a session whose transcript was written this recently is taken to be running


def recover(tid, sid, cur=None, closing=False):
    """Capture the uncaptured tail of other sessions bound to tid whose transcript is still on
    disk: a session that was interrupted and then archived got no hook for its last turn. A session
    that may still be running is left to its own hooks. `cur` is the caller's active thread once
    the command is done; `closing`: the caller closes tid next. The line it prints names log line
    numbers, which stay true whatever is appended after them."""
    log = home() / tid / "log.txt"
    for p in sorted((home() / ".sessions").glob("*.json")):
        other = p.stem
        if other == sid:
            continue
        own = "".join(other.split())[:8]
        try:
            with locked(other):  # the binding is checked and the tail captured as one step
                st, t = state(other), find_transcript(other)
                if bound(st) != tid or not t:
                    continue
                text = pending(st, t, other)
                if not text:
                    continue
                age = time.time() - os.path.getmtime(t)
                # shortcut: "may be running" is a transcript written in the last LIVE seconds with no
                # interrupt marker in the last entry of its uncaptured part (an earlier one is followed by a
                # new prompt: a turn running now); a turn stuck longer in one tool call reads as ended
                rows = text.splitlines()
                last = rows[max((i for i, l in enumerate(rows) if HDR.match(l)), default=0):]
                if 0 <= age < LIVE and not any(l.startswith("[Request interrupted") for l in last):
                    who = named(names(log_lines(tid)), own) or own
                    print(printable(f"session {who} may still be running (its transcript was written {int(age)} s ago): "
                                    + (f"its latest lines are not in the log, and the close ends their capture\n"
                                       if closing else
                                       f"its latest lines are not in the log yet; if it has stopped, run "
                                       f"`thread open {tid}` again in {LIVE - int(age)} s to recover them\n")))
                    continue
                size = log.stat().st_size if log.exists() else 0
                n = capture(other)  # under that session's id; its offset advances
        except Exception as e:
            print(f"thread: could not check session {own} for uncaptured work ({type(e).__name__})",
                  file=sys.stderr)
            continue
        if n:
            data = log.read_bytes()  # where the entries just added are, for the command that shows them
            first = len(data[:size].decode("utf-8", "replace").splitlines()) + 1  # numbered as show and grep do
            lines = data.decode("utf-8", "replace").splitlines()
            # the recovered entries, from the same lines the numbers count; only that session's, so
            # what another session appended meanwhile is not shown as recovered
            tail = []
            for i, l in enumerate(lines[first - 1:], first):
                h = HDR.match(l)
                if h:
                    tail.append([i, h[1], h[2], h[3], h[4] or "", []])
                elif tail:
                    tail[-1][5].append(l)
            tail = [e for e in tail if e[2] == own]
            lo, hi = (tail[0][0], tail[-1][0] + len(tail[-1][5])) if tail else (first, len(lines))
            tail = [(*e[:5], "\n".join(e[5]).rstrip("\n")) for e in tail]
            k = len(tail) or sum(1 for l in lines[first - 1:] if HDR.match(l))
            nm = names(lines)
            head = (f"recovered {n} transcript lines from session {named(nm, own) or own} that ended without a "
                    f"capture (or is still running); they are log lines {lo}-{hi}, after later entries")
            text = printable(f"{head}:\n" + "\n".join(brief(tid, e, cur, nm) for e in tail))
            if k > 10 or not tail or len(text) > CAP:
                print(printable(f"{head}: see them with `{show_cmd(tid, f'--from {lo} {k}', cur)}`")
                      + (" (add `--type assistant,tool_use` for a shorter page)" if k > 10 else "") + "\n")
            else:  # few: print them here, so the agent need not run a second command
                print(text + "\n")


def cmd_open(a):
    tid = resolve(a.id)
    sid = session_id()
    tk = takeover(a, sid)
    check_name(tid, who(sid, a.name), a.name, tk)  # before anything is printed; bind checks it again, locked
    _open(a, tid, sid, tk)


def _open(a, tid, sid, tk=None):
    # after this command the thread is the caller's active one only if it is open and can be bound
    cur = tid if is_open(tid) and state_path(sid) else None
    if active(sid) == tid:
        try_capture(sid)  # already bound: the view counts this session's turns not yet captured
    recover(tid, sid, cur)
    show(tid, cur, sid)
    if meta(tid)["status"] == "closed":
        print(f"\n(closed: shown read-only, not bound; `thread reopen {tid}` to work on it again)")
    else:
        # after the view: the session's own earlier work does not fill the view or bury the summary
        n = bind(sid, tid, a.name, tk)
        if n:
            print(f"\n({n} earlier transcript lines of this session were captured into {tid})")


def cmd_reopen(a):
    tid = resolve(a.id)
    if is_open(tid):
        die(f"thread {tid} is already open; use `thread open {tid}`")
    sid = session_id()
    tk = takeover(a, sid)
    check_name(tid, who(sid, a.name), a.name, tk)  # before anything is changed
    capture(sid)  # while it is still closed, so what a bound session did meanwhile stays out
    with locked("", tid):  # the name, the status and their events as one step; one of two reopens wins
        check_name(tid, who(sid, a.name), a.name, tk)
        if is_open(tid):
            die(f"thread {tid} is already open; use `thread open {tid}`")
        join(tid, sid, a.name)
        m = meta(tid)
        m["status"] = "open"
        save_meta(tid, m)
        append(tid, entry(now(), who(sid, a.name), "event", "reopened"))
    n = bind(sid, tid, a.name, tk)
    print(f"reopened thread {tid}" + (f"; {n} earlier transcript lines of this session were captured into it" if n else ""))


def sessionless(a):
    """The writer of a note, checkpoint or close: the session, or `@NAME` (`--as`) without one."""
    if a.name and state_path(session_id()):
        die("--as on note, checkpoint and close is for a writer without a session id; "
            "name this session with `thread open <id> --as NAME`")
    return who(session_id(), a.name)


def cmd_note(a):
    sid = sessionless(a)
    tid, text = target(a), read_text(a.text)
    with claimed(tid, sid, a.name):
        try_capture(sid)  # keep the log chronological
        append(tid, entry(now(), sid, "note", text))
    n = len(since_checkpoint(tid))
    print(f"noted in {tid} ({n} since the last checkpoint)" + (": checkpoint now" if n > 100 and is_open(tid) else ""))


def cmd_checkpoint(a, close=False):
    sid = sessionless(a)
    tid, text = target(a), read_text(a.text)
    check_name(tid, sid, a.name)  # before anything is printed
    if close and is_open(tid):
        try_capture(sid)
        # before the close (afterwards those sessions are of an earlier generation) and before the
        # lock: it may take longer than a lock lives. Each capture holds that session's lock.
        recover(tid, sid, closing=True)
    with locked(sid, tid):  # status check, log, summary and meta.json as one step: one of two parallel closes wins
        with claimed(tid, sid, a.name):  # the thread lock is held already: no wait
            _checkpoint(tid, text, sid, close)


def _checkpoint(tid, text, sid, close):
    if not is_open(tid):
        die(f"thread {tid} is closed; only notes can be added. `thread reopen {tid}` first")
    try_capture(sid)
    if len(text) > CAP:
        print(f"thread: summary is {len(text)} characters; only the first {CAP} are re-injected "
              f"after a compaction", file=sys.stderr)
    append(tid, entry(now(), sid, "checkpoint", text))  # the log first: it is the record
    write(home() / tid / "summary.md", mask(text) + "\n")
    if close:
        mine = active(sid) == tid
        m = meta(tid)
        n = m.get("closes", 0)
        if type(n) is not int:
            print(f'thread: "closes" in the meta.json of {tid} was not a number; counted from 0', file=sys.stderr)
            n = 0
        m["status"], m["closes"] = "closed", n + 1
        save_meta(tid, m)
        append(tid, entry(now(), sid, "event", "closed"))
        if mine:
            detach(sid)  # other sessions bound to it are detached at their next capture
    print(f"{'closed' if close else 'checkpointed'} thread {tid}")


def cmd_close(a):
    cmd_checkpoint(a, close=True)


def cmd_detach(a):
    sid = session_id()
    st = state(sid) or {}
    if not (st.get("thread") or st.get("lost")):  # also clears a binding to a thread closed elsewhere
        die("no active thread")
    capture(sid)
    detach(sid)
    print("detached: this session is no longer captured")


def clip(line, start=0, n=None):
    """At most 400 characters of a log line; `n` is the command that prints the whole entry."""
    line = printable(line)
    if len(line) <= 400:
        return line
    s = max(0, start - 150)
    return ("…" if s else "") + line[s:s + 400] + "…" + (f" [clipped; {n}]" if n else "")


def block(tid, lines, s, e, nm={}):
    """Log lines s..e (one entry) as `thread show` prints them: `<id>:<line>  <header>` (then
    `  by <name>` for a named writer), then the body indented by two spaces, so only a real header
    starts in the first column."""
    h = HDR.match(lines[s])
    t = tag(h[2], nm, s) if h else ""
    return printable("\n".join([f"{tid}:{s + 1}  {lines[s]}{'  ' + t.strip() if t else ''}"]
                                + [l and "  " + l for l in lines[s + 1:e]]))


LAST_MAX = 30  # entries `thread show --last` prints at most


def show_last(tid, lines, n, start=None, types=(), who=None):
    """The last n entries of the log, or n entries from the one that holds line `start`; oldest
    first, whole unless together they pass CAP."""
    if not re.fullmatch(r"\d+", n) or int(n) < 1:  # a string, as `line` is: the message says what to give
        die("--last takes a number of entries, 1 or more: `thread show --last 5`" if start is None else
            "--from takes a log line number, then a number of entries, 1 or more: `thread show --from 120 5`")
    n = int(n)
    every = [i for i, l in enumerate(lines) if HDR.match(l)]
    if not every:
        die(f"the log of {tid} has no entries")
    spans = list(zip(every, every[1:] + [len(lines)]))
    if start is not None:
        if not re.fullmatch(r"\d+", start) or not 1 <= int(start) <= len(lines):
            die(f"no line {start} in the log of {tid}: it has {len(lines)} lines")
        lo = sum(1 for h in every if h < int(start)) - 1
        if lo < 0:
            die(f"line {start} of the log of {tid} is not inside an entry")
        spans = spans[lo:]
    nm = names(lines)
    mine = by_filter(tid, lines, who, nm) if who is not None else None
    spans = [s for s in spans if (not types or HDR.match(lines[s[0]])[3] in types)
             and (not mine or mine(HDR.match(lines[s[0]])[2], s[0]))]
    if not spans:
        die(f"no {', '.join(sorted(types)) + ' ' if types else ''}entries"
            f"{' by ' + who if who else ''} there in the log of {tid}")
    rest = spans[LAST_MAX:]  # what --from leaves for the next page
    spans = spans[:min(n, LAST_MAX)] if start is not None else spans[-min(n, LAST_MAX):]
    heads, ends = [s for s, _ in spans], [e for _, e in spans]
    cur = active(session_id())
    blocks = [block(tid, lines, s, e, nm) for s, e in zip(heads, ends)]
    budget, cut = CAP, 0
    # shortest first, so what a short entry leaves of its share goes to the longer ones
    for k, i in enumerate(sorted(range(len(blocks)), key=lambda i: len(blocks[i]))):
        share = budget // (len(blocks) - k)
        budget -= min(len(blocks[i]), share)
        if len(blocks[i]) > share:
            blocks[i], cut = f"{blocks[i][:share]}… [clipped; {show_cmd(tid, heads[i] + 1, cur)}]", cut + 1
    print("\n".join(blocks))
    if cut:
        print(f"[{cut} of {len(blocks)} entries clipped to keep the page near {CAP} characters; "
              f"`thread show <line>` prints one whole]")
    if n > LAST_MAX and start is None:
        print(f"[--last prints at most {LAST_MAX} entries]")
    elif n > LAST_MAX and rest:
        more = f"--from {rest[0][0] + 1} {n - LAST_MAX}" + (f" --type {','.join(sorted(types))}" if types else "") \
            + (f" --by {who}" if who is not None else "")
        print(f"[--from prints at most {LAST_MAX} entries; the next ones: `{show_cmd(tid, more, cur)}`]")


def entry_types(arg):
    types = set((arg or "").replace(",", " ").split())
    if types - set(TYPES):
        die(f"unknown entry type {', '.join(sorted(types - set(TYPES)))}; the types are {', '.join(TYPES)}")
    return types


def cmd_show(a):
    if (a.line is None) == (a.last is None) and a.start is None or a.start is not None and a.last is not None:
        die("show takes a log line number (see `thread grep`) or `--last N`, one of the two; "
            "`--from LINE [N]` prints N entries from a line on")
    types = entry_types(a.type)
    if (types or a.by is not None) and a.last is None and a.start is None:
        die(f"{'--type' if types else '--by'} goes with `--last N` or `--from LINE [N]`")
    try_capture(session_id())  # `--last` sees the turn in progress; line numbers stay true (append-only)
    if a.last is not None or a.start is not None:
        tid = target(a)
        return show_last(tid, log_lines(tid), (a.line or str(LAST_MAX)) if a.last is None else a.last, a.start,
                         types, a.by)
    if not re.fullmatch(r"[+-]?\d+", a.line):
        die("show takes a log line number (see `thread grep`); to read a thread use "
            "`thread open <id>` or `thread export <id>`")
    tid = target(a)
    lines = log_lines(tid)  # splitlines, as in cmd_grep: the line numbers are the ones grep prints
    start = int(a.line) - 1
    if not 0 <= start < len(lines):
        die(f"no line {a.line} in the log of {tid}: it has {len(lines)} lines")
    while start >= 0 and not HDR.match(lines[start]):
        start -= 1
    if start < 0:
        die(f"line {a.line} of the log of {tid} is not inside an entry")
    end = start + 1
    while end < len(lines) and not HDR.match(lines[end]):
        end += 1
    print(block(tid, lines, start, end, names(lines)))


SAID = ("note", "checkpoint", "compaction", "assistant", "user", "subagent")  # listed first by grep
GREP_SECONDS = 3  # a search of the log takes far less; a pattern with nested repeats can take years
GREP_TICK = 4096  # log lines between two signs of progress to the watchdog

# A second process, because the regex engine holds the interpreter lock while it matches: no thread
# of this process could stop it, and SIGALRM does not exist on Windows. It ends when its stdin
# closes (the search is done, or this process is gone); after the deadline it stops this process.
WATCHDOG = """import os, signal, sys, threading, time
last = [time.time()]
def read():
    while os.read(0, 4096):  # a byte arrives as the search moves on through the log lines
        last[0] = time.time()
t = threading.Thread(target=read, daemon=True)
t.start()
t.join(float(sys.argv[2]))
if t.is_alive():
    if time.time() - last[0] >= float(sys.argv[2]) / 2:
        why = ("stuck on the pattern: simplify it (a repeat inside a repeat, like `(a+)+`, "
               "is the usual cause)")
    else:
        why = ("still reading through very large logs: narrow it with `-t <id>` (not `--all`) or "
               "`--type <types>`; if the pattern is slow on every line, simplify it")
    sys.stderr.write("thread: the search was stopped after %s s, %s\\n" % (sys.argv[2], why))
    sys.stderr.flush()
    os.kill(int(sys.argv[1]), signal.SIGTERM)
"""


@contextlib.contextmanager
def deadline(seconds):
    import subprocess
    try:
        # -B -S: it writes no bytecode files and skips site, so it starts faster
        w = subprocess.Popen([sys.executable, "-BS", "-c", WATCHDOG, str(os.getpid()), str(seconds)],
                             stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
    except OSError:
        w = None  # shortcut: no second process, no time bound; the search itself must not fail for it
    def tick():  # progress: at the deadline the watchdog can tell large logs from a stuck pattern
        if w:
            with contextlib.suppress(OSError):
                os.write(w.stdin.fileno(), b".")
    try:
        yield tick
    finally:
        if w:
            with contextlib.suppress(OSError):
                w.stdin.close()
            w.returncode = 0  # not waited for: it ends by itself, and this keeps Popen's warning away


def cmd_grep(a):
    try:
        rx = re.compile(a.pattern, re.I)
    except re.error as e:
        die(f"bad regex: {e}")
    if a.all and a.thread:
        die("use --all or -t, not both")
    if a.offset <= 0:
        try_capture(session_id())  # page 1 sees the turn in progress; later pages need a stable log
    types = entry_types(a.type)
    ctx = min(max(a.context, 0), 3)
    cur = active(session_id())
    hits = []  # (entry time, thread, entry line, line, header, {line: text} with context)
    by_type, by_thread = {}, {}
    ids = all_ids() if a.all else [target(a)]
    with deadline(GREP_SECONDS) as tick:  # state changes (the capture) are done; only reading from here on
        _search(a, rx, ids, types, ctx, cur, hits, by_type, by_thread, tick)
    if a.by is not None and not getattr(a, "by_found", False):
        die(f"--by {a.by}: no writer by that name or session id (prefix of one writer only) in any thread")
    total = sum(by_type.values())
    spread = lambda d: ", ".join(f"{k} {v}" for k, v in sorted(d.items(), key=lambda kv: -kv[1]))
    extra = ([f"[by type: {spread(by_type)}]"] if len(by_type) > 1 else []) + \
            ([f"[by thread: {spread(by_thread)}]"] if a.all and by_thread else [])
    if a.count:
        print("\n".join([str(total)] + extra))
        return
    # newest entry first (a later decision replaces an earlier one); inside an entry, top to bottom
    hits.sort(key=lambda h: (h[0], h[1], h[2]), reverse=not a.oldest)
    said = not a.type and not a.oldest and {k in SAID for k in by_type} == {True, False}
    if said:  # what was said or noted first: tool output is most of the matches and buries the decisions
        hits.sort(key=lambda h: h[6] not in SAID)  # stable: newest first inside each group
    hits = [h for _, group in _grouped(hits) for h in sorted(group, key=lambda h: h[3])]
    first, size = max(a.offset, 0), min(max(a.max, 1), 30)
    shown, text = 0, ""
    for n in range(1, len(hits[first:first + size]) + 1):
        trial = _page(hits[first:first + n])
        if shown and len(trial) > CAP:
            break  # the page ends early; the footer points at the first match not shown
        shown, text = n, trial
    if text:
        print(text)
    end = first + shown
    more = (f"; next page: --offset {end}" if end < total else "") + ("; notes and messages first" if said else "")
    print("\n".join([f"[matches {first + 1 if shown else 0}-{end if shown else 0} of {total}{more}]"] + extra))


def _search(a, rx, ids, types, ctx, cur, hits, by_type, by_thread, tick=lambda: None):
    for tid in ids:
        p = home() / tid / "log.txt"
        if not p.exists():
            continue
        # shortcut: reads the whole log into memory; stream it if logs reach hundreds of MB
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        tick()
        heads = []
        for k in range(0, len(lines), GREP_TICK * 16):
            heads += [bool(HDR.match(l)) for l in lines[k:k + GREP_TICK * 16]]
            tick()
        head, start, kind, skip, calls, own_ids, echo_ids, alt = "", 0, "", False, {}, set(), set(), {}
        nm = names(lines)
        mine = by_filter(tid, lines, a.by, nm, strict=not a.all) if a.by is not None else None
        if a.by is not None and not mine:
            continue  # --all: no writer of this log is a.by
        a.by_found = True
        for i, line in enumerate(lines):
            if not i % GREP_TICK:
                tick()
            if heads[i]:
                f = line.split()
                t = tag(f[2], nm, i)
                head, start, kind = printable(line + ("  " + t.strip() if t else "")), i, f[3]
                skip = bool(types) and kind not in types or bool(mine) and not mine(f[2], i)
                # the call id: `tool_use <name> <id>` or `tool_result <id>`; "-" when it had none
                cid = f[-2] if len(f) == (7 if kind == "tool_use" else 6) and f[-2] != "-" else None
                if kind == "tool_use" and cid:
                    j = i + 1
                    while j < len(lines) and not heads[j]:
                        j += 1
                    c = next((n for n in range(i + 1, j) if lines[n].startswith("command: ")), None)
                    calls[cid] = f"{f[4]}: {clip(lines[c if c else i + 1] if j > i + 1 else '')[:160]}"
                    # an earlier `thread grep` call holds its own pattern, and its result repeats
                    # the log: searching them would make the match count grow with every page.
                    # A note's call repeats the note; what open, show and export print repeats the log.
                    run, only = set(), False
                    if c and f[4] in ("Bash", "PowerShell"):
                        e = j  # the command only: Bash's other keys follow it (a heredoc may hold `timeout: `)
                        while e > c + 1 and (INPUT_KEY.match(lines[e - 1]) or not lines[e - 1].strip()):
                            e -= 1
                        cmd = "\n".join(lines[c:e])[9:]
                        run, only = thread_cmds(cmd), only_thread(cmd)
                        if run & {"note", "checkpoint", "close"} and not only:  # searched without the note's text
                            alt.update(enumerate(("command: " + quiet(cmd)).split("\n"), c))
                    if "grep" in run:
                        own_ids.add(cid)
                    if only and run & {"open", "show", "export"}:
                        echo_ids.add(cid)
                    if only and run & {"note", "checkpoint", "close"}:
                        skip = True
                if kind in ("tool_use", "tool_result") and cid in own_ids or kind == "tool_result" and cid in echo_ids:
                    skip = True
                if kind == "tool_result" and cid in calls:
                    head = f"{head}  <- {calls[cid]}"  # which call printed this
            m = None if skip else rx.search(alt.get(i, line))  # same length as line: m.start() holds
            if not m:
                continue
            by_type[kind] = by_type.get(kind, 0) + 1
            by_thread[tid] = by_thread.get(tid, 0) + 1
            if a.count:
                continue
            lo = hi = i  # context stays inside the entry: a neighbour's text is not this match's
            while i - lo < ctx and lo > start + 1:
                lo -= 1
            while hi - i < ctx and hi + 1 < len(lines) and not heads[hi + 1]:
                hi += 1
            near = {j + 1: clip(lines[j], m.start() if j == i else 0, show_cmd(tid, j + 1, cur)) for j in range(lo, hi + 1) if j > start}
            hits.append((head.split()[1][:19] if head else "", tid, start + 1, i + 1, head, near, kind))


def _grouped(hits):
    """Consecutive hits of the same entry, as (key, [hits])."""
    out = []
    for h in hits:
        if out and out[-1][0] == h[1:3]:
            out[-1][1].append(h)
        else:
            out.append((h[1:3], [h]))
    return out


def _page(hits):
    """One header per entry, its matching lines in order with merged context (as in the paper)."""
    blocks = []
    for (tid, start), group in _grouped(hits):
        near, marked = {}, {h[3] for h in group}
        for h in group:
            near.update(h[5])
        rows, last = [f"{tid}:{start}  {group[0][4]}"], None
        for n in sorted(near):
            if last is not None and n > last + 1:
                rows.append("  --")
            rows.append(f"{'>' if n in marked else ' '} {n}: {near[n]}")
            last = n
        blocks.append("\n".join(rows))
    return "\n--\n".join(blocks)


def cmd_list(a):
    cur = active(session_id())
    rows = []
    for tid in all_ids():
        try:
            m = meta(tid)
            if (m["status"] == "open" or a.all) and (not a.kind or str(m["kind"]).lower() == a.kind.lower()):
                t = activity(tid)  # shown in UTC, as the log and meta.json are
                rows.append((t, printable(f"{'*' if tid == cur else ' '} {tid}  {m['kind'] or '-'}  {m['status']}"
                                          f"  {time.strftime('%Y-%m-%d %H:%M', time.gmtime(t))}  {m['title']}")))
        except (OSError, ValueError, KeyError, TypeError):
            continue  # unreadable meta.json: leave it out rather than fail the listing
    print("\n".join(r for _, r in sorted(rows, reverse=True)) or "(no threads)")
    if rows:
        print("(dates: last log activity, UTC)")
    if (home() / "errors.log").exists():
        print(f"(hook errors are recorded in {home() / 'errors.log'})")


def cmd_export(a):
    tid = resolve(a.id)
    m = meta(tid)
    print(printable(f"# {m['title']}\n\n`{tid}` · kind: {m['kind'] or '-'} · status: {m['status']} · "
                    f"created: {m.get('created')}\n\n## Summary\n\n{summary(tid).strip() or '(none)'}\n\n## Notes\n"))
    nm = names(log_lines(tid))
    for e in entries(tid):
        if e[3] == "note":
            n = named(nm, e[2], e[0] - 1)
            # later lines are indented: they stay in the list item and cannot be headings of the export
            print(printable(f"- {e[1]}{f' ({n})' if n else ''}: " + re.sub(r"\n(?=[^\n])", "\n  ", e[5])))


def cmd_writers(a):
    tid = target(a)
    lines = log_lines(tid)
    nm, rows, last_cp = names(lines), {}, None
    for i, l in enumerate(lines):
        h = HDR.match(l)
        if h:
            r = rows.setdefault(h[2], [0, h[1], h[1], i])  # entries, first time, last time, last line
            r[0], r[2], r[3] = r[0] + 1, h[1], i
            last_cp = h[2] if h[3] == "checkpoint" else last_cp
    out = []
    for s, (n, first, last, _) in sorted(rows.items(), key=lambda kv: -kv[1][3]):  # newest activity first
        name = named(nm, s) or "-"
        was = [x for x in dict.fromkeys(x for _, x in nm.get(s, [])) if x != name]
        day = lambda t: t[:16].replace("T", " ")
        out.append(f"{name}{' (was ' + ', '.join(was) + ')' if was else ''}  {s}  {n} entries  "
                   f"{day(first)} .. {day(last)}{'  * last checkpoint' if s == last_cp else ''}")
    print(printable("\n".join(out)) + "\n(times: first and last entry, UTC)" if out else "(no writers)")


def folds_case(path):
    """True when the file system at path (or at its nearest folder that exists) takes another
    letter case for the same file, as macOS and Windows do."""
    while not os.path.exists(path):
        path, was = os.path.dirname(path), path
        if path == was:
            return False
    try:
        return path.swapcase() != path and os.path.samefile(path, path.swapcase())
    except OSError:
        return False


def file_id(path):
    try:
        s = os.stat(path)
        return (s.st_dev, s.st_ino) if s.st_ino else None
    except OSError:
        return None


def cmd_hook(a):
    """Claude Code hook entry point. Never fails the session: errors go to errors.log."""
    try:
        raw = sys.stdin.read().lstrip("\ufeff")  # PowerShell may put a byte-order mark first
        if not raw.strip():
            return  # run by hand with nothing on stdin
        d = json.loads(raw)
        sid = d.get("session_id") or ""
        if not state_path(sid):
            return
        start = d.get("hook_event_name") == "SessionStart"
        tpath, failed = d.get("transcript_path"), None
        if d.get("agent_id") and Path(str(tpath)).name != f"{sid}.jsonl":
            tpath = None  # a subagent's hook: its own file must never set the session's offset
        if start and d.get("source") == "fork" and not state(sid):
            # the fork's transcript begins with a copy of its parent's lines: backfill starts after them
            try:
                t = tpath if tpath and own_transcript(tpath, sid) else find_transcript(sid)
                n = len(transcript_lines(t)) if t and os.path.isfile(t) else 0
                st = {"offset": n, "start": n, "thread": None, "fresh": True}
                if not n:  # the copy may not be on disk yet: lines stamped before this second are the parent's
                    st["since"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 1))
                write(state_path(sid), json.dumps(st))
            except Exception as e:  # logged below, after the session-start text is printed
                failed = e
        capture(sid, tpath)
        tid = active(sid)
        if not start or d.get("agent_id"):
            return  # only a session start of the main agent prints anything
        if tid and d.get("source") == "compact":
            text, since = printable(summary(tid).strip()), since_checkpoint(tid)
            print(f"Active thread: {tid} ({meta(tid)['title']}). Find earlier details with `thread grep "
                  f"'<pattern>'` (earlier threads of this work: `thread grep --all '<pattern>'`).\n\n"
                  # Claude Code keeps only a preview of hook output above 10,000 characters
                  f"Thread summary:\n{text[:CAP] or '(no checkpoint yet)'}"
                  + (f"\n…[cut at {CAP} characters; `thread open {tid}` prints all of it]"
                     if len(text) > CAP else "")
                  + (f"\n\n{len(since)} entries{' (' + by_type(since) + ')' if since else ''} were logged "
                     f"after this summary, so it may be out of date: "
                     f"write a fresh `thread checkpoint` now." if since or not text else ""))
        elif tid:
            print(printable(f"Active thread: {tid} ({meta(tid)['title']}). This session is captured into it."))
        else:
            lost = (state(sid) or {}).get("lost")
            if isinstance(lost, str):  # not cleared here: the session's next command says it once more
                print(printable(f"Thread {lost} was closed or removed by another session, so this session is no "
                                f"longer captured. Continue it (`thread open {lost}`, or `thread reopen {lost}` "
                                f"when it is closed) only if you are asked to."))
            # One folder has more than one spelling where the file system ignores letter case and
            # Unicode form (macOS, Windows): the strings are compared folded there, and a folder that
            # exists also by what it is on disk (as os.path.samefile does), one stat per thread.
            real = os.path.realpath(d.get("cwd") if isinstance(d.get("cwd"), str) and d["cwd"] else os.getcwd())
            fold = (lambda p: unicodedata.normalize("NFC", unicodedata.normalize("NFC", p).casefold())) \
                if folds_case(real) else (lambda p: p)
            norm = lambda path: fold(os.path.normcase(os.path.realpath(path))).rstrip(os.sep)
            is_root = lambda path: os.path.dirname(path + os.sep) == path + os.sep  # "" is "/"
            here, near, above = norm(real), [], set()  # above: this folder and the ones it is in
            while os.path.dirname(real) != real:
                above.add(file_id(real))
                real = os.path.dirname(real)
            above.discard(None)
            for t in all_ids():
                try:
                    m = meta(t)
                    c = norm(m["cwd"]) if m.get("cwd") else None
                    # the same folder, or one of the two inside the other (a thread is often started
                    # after the shell moved into a subfolder). A root folder on either side would
                    # match everything, so it matches nothing.
                    if m["status"] == "open" and c is not None and not is_root(c) and not is_root(here) and \
                            (here == c or here.startswith(c + os.sep) or c.startswith(here + os.sep)
                             or file_id(m["cwd"]) in above):
                        near.append((activity(t), t))
                except (OSError, ValueError, KeyError, TypeError):
                    pass
            if near:
                near = [t for _, t in sorted(near, reverse=True)]  # most recent log activity first
                more = f" (and {len(near) - 8} more: `thread list`)" if len(near) > 8 else ""
                print(f"Open threads for this folder: {', '.join(near[:8])}{more}. None is active, so "
                      f"this session is not captured. Open one only if you are asked to continue that "
                      f"work (`thread open <id>`). Load the `thread` skill before you run a `thread` command.")
        if failed:
            raise failed
    except SystemExit:
        pass  # die() on the hook path (a relative THREADS_HOME): said on stderr, the session goes on
    except Exception:
        try:
            home().mkdir(parents=True, exist_ok=True, mode=0o700)
            log = home() / "errors.log"
            big = log.exists() and log.stat().st_size > 1_000_000  # start over, do not grow forever
            fd = os.open(log, os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if big else os.O_APPEND), 0o600)
            with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as f:
                import traceback  # here, not at the top: every hook run would pay for it
                f.write(f"{now()}\n{traceback.format_exc()}\n")
        except BaseException:  # the log cannot be written (or die() on a relative THREADS_HOME): the session goes on
            pass


def writer(v):
    if not NAME.fullmatch(v):
        import argparse
        raise argparse.ArgumentTypeError(f"{v!r}: a name is a letter, then up to 23 letters, digits, `_` or `-`")
    return v


def main(argv=None):
    import argparse  # here, not at the top: the hook, run at every turn, does not need it
    p = argparse.ArgumentParser(prog="thread", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    def cmd(name, fn, help, thread=False):
        s = sub.add_parser(name, help=help)
        s.set_defaults(fn=fn)
        if thread:
            s.add_argument("-t", "--thread", help="thread id (default: the session's active thread)")
        return s

    s = cmd("new", cmd_new, "create a thread and make it this session's active thread")
    s.add_argument("title", nargs="+")
    s.add_argument("--kind", help="free-text label: project, feature, idea, bug, ...")
    s.add_argument("--as", dest="name", type=writer, help="write under this name (an adviser beside a lead)")
    for name, fn, help in (("open", cmd_open, "show a thread and make it active"),
                           ("reopen", cmd_reopen, "reopen a closed thread and make it active")):
        s = cmd(name, fn, help)
        s.add_argument("id")
        s.add_argument("--as", dest="name", type=writer, help="write under this name (an adviser beside a lead)")
        s.add_argument("--takeover", action="store_true", help="with --as: continue under a name another session holds")
    # REMAINDER: words after the first are text even when they look like flags; -t and --as go before the text
    for name, fn, help in (("note", cmd_note, "append a note to the log (text, or stdin)"),
                           ("checkpoint", cmd_checkpoint, "replace the summary (text, or stdin)"),
                           ("close", cmd_close, "close a thread with a final summary (text, or stdin)")):
        s = cmd(name, fn, help, thread=True)
        s.add_argument("--as", dest="name", type=writer, help="a writer without a session id: write as @NAME")
        s.add_argument("text", nargs=argparse.REMAINDER)
    cmd("detach", cmd_detach, "stop capturing this session")
    s = cmd("grep", cmd_grep, "regex search of the log (case-insensitive)", thread=True)
    s.add_argument("pattern")
    s.add_argument("--all", action="store_true", help="search every thread, open and closed")
    s.add_argument("--count", action="store_true", help="print only the number of matches")
    s.add_argument("--max", type=int, default=10, help="matches per page (default 10, max 30)")
    s.add_argument("--offset", type=int, default=0, help="skip this many matches")
    s.add_argument("--context", type=int, default=1, help="context lines (default 1, max 3)")
    s.add_argument("--type", help="search only these entry types, e.g. user,assistant,note")
    s.add_argument("--oldest", action="store_true", help="list the oldest matches first")
    s.add_argument("--by", metavar="WHO", help="only entries by this writer: a name (`--as`) or a session id prefix")
    s = cmd("show", cmd_show, "print the whole log entry that contains a log line number, or the last entries",
            thread=True)
    s.add_argument("line", nargs="?", help="a line number, as `thread grep` and `thread open` print them")
    s.add_argument("--last", metavar="N", help="print the last N entries of the log (max 30), oldest first")
    s.add_argument("--from", dest="start", metavar="LINE",
                   help="print the entries from this log line on: `--from LINE [N]`, N entries (default and max 30)")
    s.add_argument("--type", help="with --last or --from: print only these entry types, e.g. user,assistant")
    s.add_argument("--by", metavar="WHO", help="with --last or --from: only entries by this writer (name or session id prefix)")
    s = cmd("list", cmd_list, "list open threads")
    s.add_argument("--all", action="store_true", help="include closed threads")
    s.add_argument("--kind")
    cmd("export", cmd_export, "print the summary and all notes as markdown").add_argument("id")
    cmd("writers", cmd_writers, "list the writers of a thread's log", thread=True)
    cmd("hook", cmd_hook, "Claude Code hook entry point (reads the hook JSON on stdin)")

    utf8()

    def hinted(parser, grep):
        plain = parser.error

        def error(msg):  # argparse takes `-x` for an option and says only that the pattern is missing
            if grep() and ("required: pattern" in msg or "unrecognized arguments: -" in msg):
                msg += "; a pattern that starts with `-` goes after `--`: `thread grep -- -x`"
            plain(msg)
        parser.error = error
    hinted(sub.choices["grep"], lambda: True)
    hinted(p, lambda: (sys.argv[1:] if argv is None else argv)[:1] == ["grep"])
    a = p.parse_args(argv)
    run(a.fn, a)


def utf8():
    for s in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):  # Windows pipes default to the locale code page
            s.reconfigure(encoding="utf-8", errors="replace")


def run(fn, a):
    # Output is collected and written once the command is done: everything a command changes (bind,
    # recover, capture, save) happens whether or not stdout can be written (`thread open x | head`).
    out, real = io.StringIO(), sys.stdout
    sys.stdout = out
    try:
        try:
            fn(a)
        except ValueError as e:  # a damaged meta.json; the hook has its own handler and never gets here
            die(f"{e}: repair or remove the file under {home()}")
        except OSError as e:  # a read-only log or folder, a full disk: one line, no traceback
            die(f"cannot write {e.filename or 'the thread data'}: {e.strerror or e}")
    finally:
        sys.stdout = real
        try:
            real.write(out.getvalue())
            real.flush()
        except OSError:  # the reader closed the pipe (BrokenPipeError; EINVAL on Windows): end quietly
            with contextlib.suppress(Exception):  # so the flush at exit does not fail again
                os.dup2(os.open(os.devnull, os.O_WRONLY), real.fileno())


if __name__ == "__main__":
    if sys.argv[1:2] == ["hook"]:  # every turn runs the hook: no argument parser (it exits 2 on a stray argument)
        with contextlib.suppress(Exception):
            utf8()
        run(cmd_hook, None)
    else:
        main()
