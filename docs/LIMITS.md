# Limits and what is not in v1

What the tool does not capture or guarantee, and the features that were considered and left out.
The short version is in the [README](../README.md#what-it-does-not-capture).

## Limits

- Capture reads Claude Code's transcript files, whose format is not documented and may change.
- Only the main session is captured. A subagent's work appears as the prompt it was given and the
  report it handed back; its internal steps are not captured.
- Capture runs when a turn ends (also when it ends in an API error), before compaction, at session
  start and end, and on `new`, `open` (of an open thread), `reopen`, `note`, `checkpoint`, `close`, `detach`,
  `show` and the first page of `grep`.
- `thread new`, `thread open` and `thread reopen` in a session that had no thread capture the session from its start. That includes
  what the session read from other threads before (`thread show -t <id> <line>`, `thread grep -t <id> <regex>` or `--all`), so the
  new log can hold copies of older threads' text. `thread grep` leaves them out by the rule for
  `thread` output below; a copy printed some other way (a file read under `~/.threads`, a `thread
  show` chained with another command) is matched. In a session
  that was bound before (it switched threads, or detached), they capture from that moment on; what
  the session did in between is not stored.
- When the tool cannot find the session's transcript file at the moment of `thread open` (or of a
  switch to another thread), a session that was bound before captures only lines stamped from that
  second on, and a switch loses the last lines that belonged to the previous thread. A session
  never bound is backfilled at the end of the turn, when a hook gives the transcript's path; the
  command says so: `(this session's transcript is not in reach yet: its earlier lines are captured
  into <id> at the end of this turn)`.
- No hook runs when you interrupt a turn or when a session is killed. That turn is captured by the
  next hook or `thread` command in the same session. If the session is never used again (interrupted,
  then archived), the next `thread open` or `thread close` of that thread from any session captures
  the rest of its transcript, under the earlier session's id, and prints `recovered N transcript lines from session
  <id> that ended without a capture (or is still running); ...`. The recovered entries are appended
  to the log, after entries that are newer by their time stamp; the line names their log lines and ends
  with the command that prints them (`thread show --from A K`), which stays exact when more is
  logged after them; 10 or fewer recovered entries are printed after the line instead. Nothing is recovered when the
  transcript file is gone (deleted, or made on another machine), when that session is bound to
  another thread or detached by then, or for what that session did after the thread was closed
  (`thread reopen` recovers nothing); that work is then not in the log, and nothing says so. A session that may still be running is
  not captured from outside: when its transcript was written in the last 2 minutes and the last
  entry of its uncaptured part has no line starting `[Request interrupted` (an earlier one is
  followed by a new prompt: a turn running now), `open` prints `session NAME may still be
  running (its transcript was written S s ago): its latest lines are not in the log yet; if it has
  stopped, run \`thread open <id>\` again in R s to recover them` and leaves those lines to its own
  hooks. A session whose last uncaptured entry is the interrupt marker is recovered at once. A
  session killed (SIGKILL, closed terminal) less than 2 minutes before is reported that
  way too; its lines come in only with a later `open`. `thread close` follows the same rule and says
  `... are not in the log, and the close ends their capture`: those lines are then lost, since a
  close ends capture for every session bound to the thread. A running
  session that has spent more than 2 minutes in one tool call is captured from outside (`recovered`);
  its own next hook may then store a line twice (a duplicate line split across the two captures), and
  after a rewind of its transcript it captures that transcript again from its start. After
  `thread close`, the rest of the closing turn is not captured.
- A session's name (`thread open|new|reopen <id> --as NAME`) is not in the entry headers: it is an
  event, `joined as NAME`, written when the name is new for that session in that thread, and looked
  up by the 8-character session id when entries are printed. A name holds for the session's entries
  of that thread from its event on (a backfill is written after the event, so it is named too); a
  bind of another thread without `--as` is unnamed there. There is no command to drop a name in a
  thread, only to take another. A raw read of `log.txt` shows the name only in that event. Two
  sessions whose ids share the first 8 characters are one writer to `--by`.
- A writer with no session id (Gemini CLI, Codex) cannot bind and is not captured. It writes with
  `thread note|checkpoint|close -t <id> --as NAME`; its entries carry `@NAME` in the header in the
  place of the session id, print `by NAME`, and are read with `--by NAME` or `--by @NAME`. A session
  that has a session id is refused `--as` on those three commands. `thread writers [-t <id>]` lists
  a log's writers.
- A name another writer holds or ever held in that thread (a session's `joined as`, or `@NAME`) is
  refused before anything changes, with a line that lists the writers:
  `thread: the name NAME is taken in <id> by <writers>; choose another, or pass --takeover to
  continue under it. Writers: ...` (without the `--takeover` hint for a writer with no session id,
  which cannot take one over). `thread open|reopen --as NAME --takeover` continues under a held
  name, for an adviser that restarted; afterwards both sessions print `by NAME`, `--by NAME` reads
  both, and a session id prefix with `--by` separates them. A name that is a writer's session id
  as the headers hold it is refused too (`the name NAME is the session id of a writer of <id>
  ...`). A name is checked before anything is printed and again under the thread's lock, so two
  writers cannot take one name at once.
- A backfill is captured under the session's lock, which another process takes over after 5 s (a
  dead holder). A backfill of a very long transcript that takes longer can be captured a second time
  by a hook that runs meanwhile.
- Claude Code can rewrite a transcript (seen after a resume that followed a compaction). The
  session's state keeps the marks (uuid, or without one the time stamp) of the last 10 captured
  lines; each capture first checks that they are still where they were. When they are not, capture
  goes on after the latest captured line still in the file, placed by the longest run of the stored
  marks in order (a time stamp several lines share, or a line written twice, is not taken from the
  end of the file). Only when none of them is in the file is it captured again from its start
  (duplicate entries when lines of the old file are in it again). A file whose first line is
  another (a new file at the same path, of any length) is captured from its start, unless a stored
  uuid is found in it; the first line's length and checksum are kept with the offset for this. A
  rewrite that changes only lines before the last 10 captured ones goes unseen: those changes are
  missed.
- Commands and hooks of one session capture one at a time, through a lock file. A lock older than
  5 seconds is taken to be left by a process that died and is removed, so a command waits at most
  that long. A lock dated more than 5 seconds in the future (the clock was set back, or the folder
  came from a machine whose clock is ahead) is removed the same way. No wait for a lock is longer than 8 seconds, and a lock file that cannot be made (a read-only folder) ends the wait at once: a command prints `thread: cannot write <folder>: ...`, a hook writes `errors.log` and returns. `thread checkpoint` and `thread close` of one thread also run one at a time, through
  a lock file of the thread with the same 5 seconds: of two closes at the same moment one wins and
  the other fails with "thread <id> is closed; ...". `thread reopen` takes it for the name check and
  the status change; `thread note` only with `--as`, for the name check and the entry. `thread
  close` recovers other sessions' uncaptured work before it takes the lock.
- A background subagent's finishing notice and a message from another agent are logged with the
  entry type `subagent`. A subagent's report is captured in whichever form Claude Code delivers it:
  as the `tool_result` of its Agent call, or as a separate message turn (entry type `subagent`;
  recognised by how the message starts: `<agent-message`, `<cross-session-message` or `Another
  Claude session sent a message`). A report in a form that starts differently is logged as a
  `user` entry, or left out if Claude Code marks it as injected. A background shell's notice is
  `notification`; Claude Code's own summary at a compaction is
  `compaction`. Slash commands you type and their local output are `user` entries.
- A message that arrives while a turn is running (your own words, a notice, a report) can appear in
  the transcript twice, once queued and once as a user line. Both are logged: the tool never drops
  an entry because its text was seen before.
- When Claude Code writes the same transcript line twice, one copy is kept within one capture
  run, and across runs when its uuid is one of the last 10 captured.
- Thinking is stored only when the transcript holds its text. Current Claude Code leaves most
  thinking blocks empty.
- `thread grep` and `thread open` clip what they print (400 and 600 characters per line or entry)
  and end the clipped text with `[clipped; thread show N]`, or `[clipped; thread show -t <id> N]`
  when that thread is not (for `open`: will not be) the caller's active thread. `thread show <line>` prints the whole
  entry that contains that log line, however long it is. When `thread open` has more than about
  6000 characters of notes and messages to print, it leaves out whole entries, the oldest message
  first and notes last, under a line `[N left out, oldest messages first]`; the count by entry type
  still covers all of them.
- Recall costs tokens and does not always help: in the paper, on a task where summaries were
  enough, grep used 2.3 times the tokens for no significant gain.
- Matches are listed newest first (the paper lists oldest first). If new matching entries are
  captured between two pages, some matches can appear twice; none is skipped.
- Claude Code writes the transcript asynchronously, so a capture can miss the newest lines. The next
  capture takes them.
- A transcript line the tool cannot read is skipped and recorded as an `event` entry.
- Claude Code itself stores a very large tool output in the transcript as a short preview plus a
  file path. The log gets what the transcript holds, so it has only the preview, and Claude Code
  deletes the file it points to after 30 days by default.
- `thread grep` calls and their output are stored but never searched, because the output only
  repeats the log. This applies to any Bash or PowerShell command that runs `thread grep`, alone or
  chained (`cd x && thread grep y`, a loop), so other output of that command cannot be found by a
  search either.
- The text of `thread note`, `checkpoint` or `close` (its argument or heredoc body) is never
  searched in the call, because the note or checkpoint entry holds it. When the command runs
  nothing but `thread` commands the whole call is left out; otherwise the rest of the call stays
  searchable (`git log --grep x && thread note <<'EOF' ...`: `git log --grep x` is found, the note's
  text only in the note).
- The output of `thread open`, `show` or `export` (it repeats the log) is not searched, but only
  when the command runs nothing but `thread` commands: every part between `;`, `&&`, `||`, `|`, `&`
  and line breaks is a `thread` call (behind `env`, `rtk`, `time`, `sudo`, `xargs`, `VAR=value`, a
  Python launcher) or `cd` to a path without spaces; a redirection such as `2>&1` is allowed.
  `pytest -q && thread open a`, `X=1; thread open a`, `thread open a | head` and a loop stay
  searchable.
- What only mentions a `thread` command inside quotes, a heredoc or a `#` comment (a commit
  message, a file being written) is not taken for a call. A `#` inside quotes starts no comment,
  and a heredoc ends only at its delimiter alone on its line (tabs before it only after `<<-`). The
  rule recognises the usual ways of running a command (after `;`, `&&`, `|`, `(`, behind `env`,
  `rtk`, `time`, `xargs`, `do`, a Python launcher); an unusual wrapper is not recognised, and that
  call is then searched like any other.
- Everything a command prints in a bound session is captured into its active thread, including
  text of other threads: the output of `thread grep --all` or `thread export <other>`, files read
  under `~/.threads`, a script that summarises all threads. `thread grep`, `thread open`, `thread show`
  and `thread export` output is skipped at search time (the last three only from a command that runs
  nothing but `thread`); the output of every other command is searched
  like anything else, so another thread's text can come back as a match in this one.
- That includes secrets: the output of `env`, a token in a config file that was read, a key in a
  command line. So do not print secrets while a thread is active. The owner can remove one by
  editing `log.txt` by hand.
- Obvious secrets are masked when text is stored in `log.txt` and `summary.md`: the value becomes
  `[redacted]`, the name and the line stay. This covers obvious patterns only and is not a guarantee:
  - `NAME=value`, `NAME: value`, `NAME: type = value` (an annotation: `api_key: Optional[str] =
    'x'`, `password: str | None = 'x'`), `"NAME": "value"` (also after `export`) with one of the keywords TOKEN, SECRET,
    PASSWORD, PASSWD, API_KEY, APIKEY, API-KEY, ACCESS_KEY, PRIVATE_KEY, CREDENTIAL, `_KEY` or
    `_AUTH` in the name, in any case; `_KEY` and `_AUTH` count only at its end. The case of the name
    decides the rest.
  - A name in ALL_CAPS (an environment variable) counts with the keyword anywhere (`DB_PASSWORD_PROD`,
    `API_TOKENS`). Every value is masked except an empty one, `null`, `none`, `true`, `false`, an
    unquoted number of fewer than 6 digits when the name holds neither SECRET nor PASS (`MAX_TOKENS=512`,
    `VITE_E2E_AUTH=1`; `OTP_TOKEN=847291`, `PASSWORD=12345` and `API_KEY="12345"` are masked), and an unquoted value
    that is code (below) with a space before or after the `=`, as Python writes it
    (`HF_TOKEN = os.getenv('HF_TOKEN')`, `MAX_NEW_TOKENS = args.max_new_tokens`). Without those
    spaces it is a shell or `.env` line and is masked: `HF_TOKEN=os.getenv('HF_TOKEN')` is stored as
    `HF_TOKEN=[redacted]`.
  - A name in lower or mixed case (code) counts when SECRET, PASSWORD or PASSWD is anywhere in it
    (`secretAccessKey`, `my_secret_value`, `passwordHash`, `db_password_prod`), or when it ends in
    TOKEN, `_KEY`, `_AUTH`, or API_KEY, ACCESS_KEY, PRIVATE_KEY or CREDENTIAL (these four also with a
    plural `S` and `_PASS` or `_PASSPHRASE` after them): `api_token` and `x_auth` count,
    `max_tokens` and `token_dtype` do not. A quoted value of 12 or more characters also counts after
    a name with TOKEN, API_KEY, ACCESS_KEY, PRIVATE_KEY or CREDENTIAL anywhere in it
    (`api_key_prod = "live_…"`, `private_key_pem = "MII…"`). Not masked, besides an empty value and
    `null`/`none`/`true`/`false`: an unquoted number after a name ending in TOKEN (`eos_token =
    151643`, a vocabulary id; so `otp_token = 847291` stays too); after a name ending in TOKEN or KEY
    (plural too) that holds neither SECRET nor PASS, an unquoted number of fewer than 6 digits
    (`api_key: 5`) and an unquoted word of at most 16 characters, either all lower case and `_` or
    one capitalised word (`token: Pool`, `api_key: abc`; `api_key: supersecretapikeyvalue` is
    masked); an unquoted value that is code; a string prefix of one or two characters before a quote
    (`password: f"{x}"`). A quoted value is never taken for code, a word or a number: `token:
    "Pool"`, `otp_token = "847291"` and `eos_token = "<|endoftext|>"` are masked.
  - Code is a dotted name (`config.secret`, `mx.int32`), a Python type (`int`, `str`, `bytes`,
    `float`, `bool`, `dict`, `list`, `tuple`, `object`, `Any`), or a call or index with balanced
    brackets, at most two levels deep, on a name path (`get_token()`, `get_token(user, scope)`,
    `os.environ["PW"]`, `Token(kind, text)`). It is not code when its name path holds a digit
    (`Pass.word123`, `hunter2[0]`, `Tok3n(a)`), when a call's name parts are neither lower case nor
    capitalised words (`P(ass)`), when it starts with `eyJ` (a JWT), or when it follows an `=` with
    no space on either side: that is a shell or `.env` line (`password=MyPass[word]`,
    `password=correct.horse.battery` are masked).
  - The value is masked whole or not at all. A bare value ends at the first space or quote, except
    that once it opens a bracket it runs on, spaces and quotes too, to a closing bracket followed by
    a space, a quote, `,`, `;`, `}` or a backtick, or else to the end of the line
    (`DB_PASSWORD=Pass(word)123!` is stored as `DB_PASSWORD=[redacted]`, `token = Tok3n(kind, text)`
    as `token = [redacted]`). Closing marks after a bare value without brackets stay:
    `` `DB_PASSWORD=hunter2` `` is stored as `` `DB_PASSWORD=[redacted]` `` and `api_key: abc123x}`
    as `api_key: [redacted]}`.
  - `Bearer <16 or more characters>`.
  - Token shapes anywhere: `sk-…` (20 or more characters), `ghp_…` and the other `gh?_` prefixes,
    `github_pat_…`, `xox[baprs]-…`, `AKIA` plus 16 characters, Google `AIza` plus 35 or more
    (masked whole however long), `hf_…`, `glpat-…`, `npm_…`.
  - The password in a URL (`https://user:[redacted]@host`, also with no user), up to the last `@`
    before the host, so a password with `@` in it is masked whole (`postgres://user:p4ss@w0rd@host/db`
    is stored as `postgres://user:[redacted]@host/db`); it holds none of `/ ? # " ' < > , ) ] }`,
    so `http://localhost:8080?mail=a@b.c` is left as it is.
  - The body lines of a PEM private key block, and of a PGP one (`-----BEGIN PGP PRIVATE KEY
    BLOCK-----`), at most 200 lines; the BEGIN and END lines stay. An END line also counts behind
    `#`, `//`, a quote or `- `; key text before an END on the same line is masked. A key on one line
    with its line breaks written as `\n` or `\\n` (inside a JSON string, once or twice escaped),
    header lines (`Proc-Type:`, `Version:`) included, is masked between its BEGIN and END.
  It cannot be turned off and has these effects:
  - A secret in any other form is stored as it is: a password as a command argument
    (`--password x`, `-p x`), a lower-case name with TOKEN or KEY not at its end
    and a short or unquoted value (`token_value: x`), a lower-case value that looks like a call (`password: get(x)`), a value on
    the line after its name.
  - A quoted value with an escaped quote is masked only up to it: `TOKEN='a\'b'` is stored as
    `TOKEN='[redacted]'b'`, so the tail stays.
  - Ordinary text of the same form is masked too, when it is not plainly code: `password: string` in
    source code is stored as `password: [redacted]`, and a quoted value always counts
    (`token = 'get_token()'`).
  - `thread grep` for a masked value finds nothing; search for the name.
  - The session transcript under `~/.claude/projects` is not masked, and neither is the thread
    title, log text stored before this version, or anything on the screen.
  - If the masking step itself fails, the text is stored unmasked: a write is never lost to it.
- A summary records facts about a repository (branch head, commit ids) as they were at the
  checkpoint. The repository can change outside the thread, so verify them (`git log`) on resume.
- The session-start line lists an open thread when the session's folder and the folder the thread
  was created in are the same or one is inside the other, at most 8, most recent log activity
  first. Where the file system ignores letter case and Unicode form (macOS, Windows), another
  spelling of a folder is the same folder; a folder that exists is also matched by what it is on
  disk. A thread whose folder was moved or is on another machine is not matched.
  A session started in a root folder, and a thread created in one, get no line. A session
  started in a high folder (the home folder) is told about every thread below it.
- Files edited by hand: when `summary.md` is gone, `thread open`, `thread export` and the text after a
  compaction print the last checkpoint entry of the log instead, under a line that says so; bytes in it
  that are not UTF-8 are shown as `�`. The folder name is the thread id: a folder renamed by hand keeps
  working, and the next `close` or `reopen` corrects the `id` in its `meta.json`. A `closes` that is
  not a number counts as 0, and `thread close` says so.
- `thread list` shows the date and time (to the minute) of the last log activity in UTC, as the
  log and `meta.json` do; they can differ from the local date and time.
- `thread grep` stops a search after 3 s: a pattern with a repeat inside a repeat can otherwise
  run without end. The 3 s cover the whole search, so several hundred MB of logs (`--all`) reach
  them with a plain pattern too. The message names the cause: `stuck on the pattern: simplify it
  ...` when the search made no progress through the log lines in the last 1.5 s, else `still
  reading through very large logs: narrow it with `-t <id>` (not `--all`) or `--type <types>`
  ...`. Progress is counted every 4096 lines, so a pattern that is slow on every line, or one log
  file that takes more than 1.5 s to read, can get the other message. A second small Python
  process watches the time (the regex engine cannot be interrupted from inside the process on
  Windows), so each `thread grep` starts one. On a machine where it cannot be started, the search
  has no time bound.
- Text on stdin (`note`, `checkpoint`, `close`) is read as UTF-8 or, by its byte-order mark or NUL
  bytes, as UTF-16; NUL characters are never stored. Bytes of another encoding (cp1252) that are not
  valid UTF-8 become `�` (U+FFFD). UTF-16 without a mark is taken as little-endian or big-endian by
  where most of its NUL bytes are, which is right for text that is mostly Latin letters.
- Output is written when a command is done. A reader that closes the pipe early (`| head`) does not
  stop the command's work and gets no error; the exit status is then 0.
- In `thread show`, only a line in the first column is an entry header; body lines are indented by
  two spaces (empty lines stay empty). `thread open` indents the later lines of each entry the same
  way, and `thread grep` prints body lines under their line number. The summary is printed as written.
- Inside an entry, unusual line separators (form feed, U+2028, CR) are stored as newlines, and a
  body line that starts with `=== ` gains a leading space.
- A resumed session keeps its id and its binding. A forked session (`--fork-session`, `/branch`)
  gets a new id and starts with no active thread. Its transcript begins with a copy of the parent's
  history; the session-start hook records the transcript's length at the fork, and `thread new`, `open`
  or `reopen` there captures from that line on: only what the fork itself did. When nothing of the
  fork's transcript is on disk yet at its SessionStart, lines stamped before that second, or with no
  time stamp, are taken for the parent's and left out. Without the hooks installed, `thread new` in a fork captures the copied
  history too.
- Lines in a transcript that carry another session's id are not captured.
  A hook's `transcript_path` is used only when the file is named `<session id>.jsonl` or holds a line
  of that session; otherwise the session's own file is looked up as when no path is given.
  A subagent's own transcript (a file in a `subagents` folder, or any file not named `<session
  id>.jsonl` given by a hook that carries an `agent_id`) is never used: its lines carry the
  session's id, but its length is not the session's offset.
- When one session closes or removes a thread, another session bound to it is detached at its next
  capture. Its next `thread` command that uses the active thread fails once with `thread <id> was
  closed or removed by another session, ...`, also when a hook ran in between; after that the
  session has no active thread. Until then, each session start of it (resume and compaction too)
  prints `Thread <id> was closed or removed by another session, ...`. `thread close` first captures what that session did up to the close
  if its transcript file is on disk; what it did after the close, or before a removal and after its
  last capture, is not stored. This holds even if the thread is reopened or recreated in between;
  run `thread open` to bind again.
- A session that gets a new session id (for example after `/clear`) is not bound; run `thread open`
  again.
- Search is lexical. If you cannot guess a word that was used, you will not find the entry.

## Not in v1

Each of these was considered and left out. Add one when its trigger shows up.

| Left out | Why | Add it when |
|---|---|---|
| Full secret redaction (entropy scan, rewriting old log text, masking the transcript) | Scanning is unreliable; only obvious patterns are masked (see Limits). | Logs must leave the machine, or policy requires it. |
| Truncation of long tool outputs | The point of the pattern is a log that keeps what the transcript holds. | Disk use becomes a problem. |
| Compressing or archiving closed threads | Plain files are simpler to search and inspect. | `~/.threads` grows past a few GB. |
| Plugin packaging | Work may block plugin marketplaces; a few manual steps are enough. | Several people install it. |
| An install command | Code that edits `settings.json` is a risk for little gain. | The manual steps cause errors. |
| More statuses (paused, blocked) | Open and closed cover the lifecycle; the summary says the rest. | `thread list` cannot answer "what is waiting". |
| Per-kind templates | Kind is only a label. | Bug and project summaries clearly need different headings. |
| Parent/child links | Threads are flat; name the related id in a note. | Related threads become hard to find with `grep --all`. |
| Capture of subagents' internal steps | Logs would grow many times over. | A subagent's internal steps are needed for recall. |
| Locking or merging between sessions | Each session has its own lock for capture; a thread has one for checkpoint and close only. Appends from different sessions are one write each (atomic on POSIX, and on Windows through `FILE_APPEND_DATA`). Several sessions on one thread interleave by design (a lead and its advisers, told apart with `--as` and `--by`); the summary is the last checkpoint written, with every version in the log, and the skill's rule (advisers note, the lead checkpoints) keeps it whole. | Two sessions on one thread lose entries, or the rule does not keep the summary whole. |
| `thread delete` | `rm -rf ~/.threads/<id>` does it. | A retention rule needs an audited command. |
| `thread rename` | Ids are rarely typed in full; a prefix works. | A title turns out badly wrong often. |
