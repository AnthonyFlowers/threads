# threads

A CLI and Claude Code skill that give a coding agent **threads**: long-lived units of work (a project,
a feature, an idea, a bug) that survive across sessions.

The design follows GrepMem, ["Forget Freely, Grep Later"](https://arxiv.org/abs/2611.25123): keep an
append-only plain-text log of the session, keep one summary in context, and recall details with
case-insensitive regex search. No index, no embeddings, no database. The grep limits (10 matches per
page, at most 30; 1 context line, at most 3; about 6,000 characters per page) are the paper's, and
so is the listing of matches grouped under their entry with merged context. The main differences:
the paper's agent writes its summary at every compaction and may grep only after the first one,
while here the summary is a checkpoint the agent writes by hand and grep is always available;
matches are listed newest first (the paper: oldest first); and entry headers and tool-call inputs
are searched as well as the text. The paper tested one 9B model, before and after RL training, on
single-episode benchmarks, not coding agents or work across sessions. `docs/LOG.md` has a
mechanism-by-mechanism comparison and a recall test on real transcripts.

- One Python 3 file, standard library only, no network access.
- All data in `~/.threads/` (directories mode 0700, files 0600), never in a repository.
- Terms are defined in [GLOSSARY.md](GLOSSARY.md); decisions in [docs/adr/](docs/adr/).
- Obvious secrets are masked before they are stored; `thread show` prints any log entry whole; work
  that an interrupted session left uncaptured is recovered when the thread is next opened or closed.
- **Mostly developed by AI agents**, under the owner's direction and review: the code, the tests and
  most of this documentation. It was then used and corrected in a field test with real agent
  sessions that were stopped and restarted on purpose: [docs/FIELD-TEST.md](docs/FIELD-TEST.md).
- Status: a personal tool, used on macOS. Linux should work the same way; Windows is tested only
  outside Claude Code (see Install). The transcript format it reads is undocumented and can change.

## How it works

- `thread new` or `thread open` binds the current Claude Code session to a thread.
- Hooks append the session transcript to that thread's `log.txt`: user and assistant messages,
  thinking, tool calls and tool results, as the transcript holds them and with nothing cut by this
  tool. Reports handed back by subagents and Claude Code's own compaction summaries are logged
  under their own entry types. Images are logged as `[image]`. Lines that Claude Code injects
  (system lines, attachments, skill instructions, reminders) are not captured. See
  [docs/LIMITS.md](docs/LIMITS.md) for the exceptions.
- The agent writes notes and, at milestones, a checkpoint that replaces `summary.md`.
- A later session runs `thread open`, reads the summary, and uses `thread grep` for the details.
- After Claude Code compacts the context, a hook re-injects the summary, says how many entries are
  newer than it, and reminds the agent to grep, also in earlier threads when the work is a series of threads.
- When a session starts with no active thread in a folder where open threads were started (that
  folder or one below it), a hook prints one line naming them and tells the agent to load the
  `thread` skill before it runs a `thread` command. The agent opens one only if you ask
  to continue that work. When a session with an active thread starts or resumes, the hook prints
  one line naming it. When another session closed or removed the session's thread, every session
  start (resume and compaction too) prints one line that says so, until a `thread` command has said it.

## Install

Needs Python 3.9+ and Claude Code 2.1.132 or later (older versions do not tell the tool which
session it is in, so nothing is captured). Nothing is downloaded.

### macOS and Linux

1. Put `thread.py` on your `PATH` as `thread`:

   From this folder:

   ```sh
   mkdir -p ~/.local/bin
   ln -s "$PWD/thread.py" ~/.local/bin/thread
   ```

   `~/.local/bin` must be on your `PATH`; `thread --help` must work in a new terminal.

2. Copy the skill:

   ```sh
   mkdir -p ~/.claude/skills && cp -r skill/thread ~/.claude/skills/
   ```

   The result must be `~/.claude/skills/thread/SKILL.md`, with `reference.md` beside it (the skill
   reads it when it needs the details).

3. Merge the `hooks` block of [hooks.json](hooks.json) into `~/.claude/settings.json`. If you already
   have hooks for an event, append the whole `{ ... }` group from `hooks.json` to that event's list.

4. Optional: allow the command, so each call does not ask for permission. Add `"Bash(thread:*)"` to
   `permissions.allow` in `~/.claude/settings.json`.

Without step 3, capture happens only when a `thread` command runs, nothing is re-injected after
compaction, there is no reminder in a session without a thread, and `thread new` in a forked session
also captures the history copied from its parent.

`thread` must be on the `PATH` that Claude Code itself was started with, because hooks inherit it.
Settings changes are normally picked up by a running session; if the hooks do not fire, start a new
one. `/hooks` must list the five entries. Hooks do not run until you have accepted the trust dialog
for the folder, and never in `claude --bare` runs.

### Windows

Tested on Windows 11 with Python 3.10, Windows PowerShell 5.1 and Git Bash, outside Claude Code.
Not tested: real Claude Code sessions on Windows, and PowerShell 7.

1. Copy `thread.py` to a folder of its own, for example `%USERPROFILE%\bin`, and put that folder on
   your `PATH`. Python is `python` or `py` there, not `python3`.

2. In the same folder, create **two** wrappers. Claude Code runs hooks in Git Bash when Git for
   Windows is installed and in PowerShell otherwise, and the agent's own commands can use either.

   `thread.cmd` (for cmd and PowerShell):

   ```bat
   @python "%~dp0thread.py" %* || exit /b 1
   ```

   `thread` with no extension (for Git Bash, which does not find `thread.cmd`):

   ```sh
   #!/bin/sh
   MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*' python "$(dirname "$0")/thread.py" "$@" || exit 1
   ```

   If only `py` works on your machine, write `py` instead of `python` in both wrappers.

   The `|| exit` parts matter. If Python cannot be started or the path is wrong, the exit code is
   2, and Claude Code reads exit code 2 from a hook as "block the compaction" (and, in some cases,
   the turn). The `MSYS` variables stop Git Bash from rewriting text that starts with `/`.

3. Copy the `skill\thread` folder (`SKILL.md` and `reference.md`) to `%USERPROFILE%\.claude\skills\thread\`.

4. Merge [hooks.json](hooks.json) into `%USERPROFILE%\.claude\settings.json` as in step 3 above.

5. Optional: add both `"Bash(thread:*)"` and `"PowerShell(thread *)"` to `permissions.allow`.

Things to know on Windows:

- **In PowerShell, pass text on stdin, never as arguments.** PowerShell hands `thread.cmd` an
  unquoted argument when it contains no space, so cmd treats `|`, `<` and `>` in it as operators and
  **runs whatever follows `&` as a command**. Pipe a here-string: a line `@'`, the text, then a
  line `'@ | thread note`. For a regex with `|`, `&`, `<` or `>`, call Python directly:
  `python "$env:USERPROFILE\bin\thread.py" grep 'timeout|timed out'`.
- Windows PowerShell 5.1 drops double quotes inside an argument, and in your own terminal it turns
  non-ASCII characters in piped text into `?` (set `$OutputEncoding` to UTF-8 to avoid it). Inside
  Claude Code, piped text is sent as UTF-8.
- Text on stdin is read as UTF-8, with or without a byte-order mark. UTF-16 (a file written by
  Windows PowerShell 5.1 `>`, sent with cmd `<`) is recognised by its mark or by its NUL bytes and
  stored as normal text. Bytes of any other encoding (cp1252 and other code pages) that are not
  valid UTF-8 are stored as `�` (U+FFFD): the rest of the text stays searchable, that character
  does not. CRLF line ends are stored as newlines.
- File modes do nothing on Windows; the data folder has the permissions of your user profile.
- A managed policy can stop user hooks (`allowManagedHooksOnly`), personal skills
  (`strictPluginOnlyCustomization`) or your allow rules (`allowManagedPermissionRulesOnly`).
  `/hooks` and `/status` show what is in force. The tool still works without hooks (see above).
- The SessionEnd hook has a 10-second limit in `hooks.json`. A hook took about 0.1 s on the test
  machine; raise the limit if antivirus scanning makes Python slow to start.

### Check the install

The check must be made from outside the session, because a `thread` command run by the agent
captures by itself and would hide a missing hook.

1. In a new Claude Code session, ask for `thread new install check`.
2. In a separate terminal, run `thread grep --count . -t install-check` and note the number.
3. In the session, send one ordinary message (for example "say hello") and wait for the reply. Do
   not ask for any `thread` command.
4. Run the command from step 2 again. The number must be higher. If it is not, the Stop hook did
   not run: check that `thread` is on the `PATH` Claude Code was started with and that hooks are
   allowed (`/hooks`).
5. `~/.threads/errors.log` must not exist. If it does, it holds the hook's traceback.
6. The hook must exit with 0 when run by hand. Git Bash, macOS, Linux:
   `echo '{}' | thread hook; echo $?`. PowerShell: `'{}' | thread hook; $LASTEXITCODE`.
7. Remove the test thread: `rm -rf ~/.threads/install-check`, or in PowerShell
   `Remove-Item -Recurse -Force "$env:USERPROFILE\.threads\install-check"`.

## Daily use

- **Every new session, every `/clear` and every fork starts with no active thread.** Until you say
  "open the X thread" or "continue the X work" (or start a new one), that session is not captured.
  With the hooks installed, the agent is told in one line when open threads exist for the folder
  (the session's folder is the thread's, above it or below it); it will not open one unasked. To
  check, ask the agent for `thread list`: `*` marks the active thread. A `thread list` in your own
  terminal never shows `*`, because the terminal is not a Claude Code session.
- `thread list` shows open threads; `thread list --all` includes closed ones. To find a thread by
  what was said in it: `thread grep --all --count '<word>'`.
- A subagent runs `thread` commands with the main session's id. If it runs `thread new` or
  `thread open`, it moves the main session's capture to that thread.
- `thread note` from your own terminal needs `-t <id>`.
- **Advisers:** another session can join a thread under a name (`thread open <id> --as reviewer`)
  and write notes beside the lead session. A harness without a Claude Code session id (Gemini CLI,
  Codex) is not captured; it writes `thread note -t <id> --as gemini`. `thread writers` lists who
  wrote.
- **Upgrade:** replace `thread.py` and the skill folder with the new copies. Merge `hooks.json`
  again only when the release notes in `docs/LOG.md` say it changed.
- **Move to another machine:** copy `~/.threads` without its `.sessions` folder.
- **Clean up:** `.sessions` gains one small file per session that was ever bound or forked; delete the folder
  when no Claude Code session is running. `log.txt` is plain text and nothing indexes it, so you
  can edit it by hand, for example to remove a secret that was printed (line numbers cited in
  summaries then shift). If the editor leaves the file without a final newline, the next entry
  still starts on a line of its own.

## Troubleshooting

| Sign | Likely cause |
|---|---|
| A command says the thread "was closed or removed by another session" | Another session closed, reopened or removed it; this session stopped being captured at that point. The message comes once; after it the session has no active thread. Open it again. |
| `thread list` (run by the agent) shows no `*` | New session, `/clear` or fork; or another session closed or removed the thread. Say "open the X thread" or "continue the X work". |
| `no Claude Code session id: nothing bound` | Claude Code older than 2.1.132, or the command was run outside Claude Code. |
| The count in "Check the install" does not rise | `thread` not on the `PATH` Claude Code was started with; hooks blocked by policy (`/hooks`); folder not trusted. |
| `thread list` prints "hook errors are recorded in ..." | Read `errors.log`; it holds the traceback. Delete it when solved. |
| The same lines appear twice in a log | A message arrived while a turn was running and Claude Code recorded it twice (both are kept by design), or Claude Code replaced a transcript file (see docs/LIMITS.md). |

## Commands

| Command | Does |
|---|---|
| `thread new <title> [--kind K] [--as NAME]` | Create a thread and bind this session (`--as`: under a name, as for `open`). A session with no earlier thread is captured from its start (the command says how many lines). The title becomes the id (lower case, at most 50 characters), so keep it to a few words. The kind is a free label, stored in lower case (`--kind Bug` is `bug`). Two `thread new` with one title at the same moment get two ids. |
| `thread list [--all] [--kind K]` | List open threads, newest activity first. Each row: mark (`*` for the active thread), id, kind, status, date and time of the last log activity (`2026-11-23 13:29`), title. They are UTC, as in the log; a last line says so. `--kind` ignores case. |
| `thread open <id> [--as NAME [--takeover]]` | Print the summary and what came after the last checkpoint (how many entries, by entry type, then the notes and latest user, assistant and subagent messages, or a line that says there are 0; above about 6000 characters whole entries are left out, the oldest message first and notes last, under a `[N left out, oldest messages first]` line; an entry above 600 characters ends with `[clipped; thread show N]`, the later lines of an entry are indented by two spaces, and an entry of a named writer starts `[time type by NAME]`); before the count, `-- other sessions wrote here since the last checkpoint: adviser-1 12, 4f2a91c0 3 entries; ...` when other sessions did. Then it binds this session, capturing from now on; a session that had no thread before is captured from its start, and a last line says `(N earlier transcript lines of this session were captured into <id>)`. `--as NAME` (a letter, then up to 23 letters, digits, `_` or `-`) binds under a name for this thread: it is recorded in its log as an event `joined as NAME` when new for the session there, and names the session's entries of this thread from the event on (a bind of another thread without `--as` is unnamed); `grep` and `show` print it after an entry's header (`  by NAME`) and select a writer with `--by`. A name another writer holds or ever held in the thread is refused before anything changes, with a line that lists the writers (`thread: the name NAME is taken in <id> by <writers>; choose another, or pass --takeover to continue under it. Writers: ...`), and so is a name that is a writer's session id there; `--takeover` continues under it (an adviser that restarted), and afterwards both sessions print `by NAME` and a session id prefix with `--by` tells them apart. Without a session id, `--as` binds nothing and the line says it goes on `thread note`, `thread checkpoint` and `thread close`. When the session is already bound to the thread, it is captured first, so the count is true. A session never bound whose transcript is not in reach gets `(this session's transcript is not in reach yet: its earlier lines are captured into <id> at the end of this turn)`. First it captures what earlier sessions bound to the thread left uncaptured (an interrupted, archived session) if their transcript files still exist, and says so: `recovered N transcript lines from session <name or id> that ended without a capture (or is still running); they are log lines A-B, after later entries: see them with `thread show --from A K``, where K is the number of entries that were recovered (one line per recovered session; 10 or fewer entries, under about 6000 characters, are printed after the line instead of the command, as `thread open` prints entries; the line numbers stay true when more is logged after them). A session whose transcript was written in the last 2 minutes, with no line starting `[Request interrupted` in the last entry of its uncaptured part, may still be running (a lead in mid-turn): it is left to its own hooks, not captured, and `session NAME may still be running (its transcript was written S s ago): its latest lines are not in the log yet; if it has stopped, run `thread open <id>` again in R s to recover them` is printed (`thread close`: `... its latest lines are not in the log, and the close ends their capture`). When `summary.md` is gone, the last checkpoint entry of the log is printed in its place, under a line that says so. A closed thread is shown read-only. A unique id prefix is enough, here and wherever an id is given (`reopen`, `export`, `-t`); an empty id is an error, an ambiguous prefix lists the matching ids, and an all-digit prefix (`thread open 20` for `2024-plan`) works but prints a line that points to `thread show N`. |
| `thread note [-t <id>] [--as NAME] <text>` | Append a note (text as arguments or on stdin). `--as NAME` is for a writer with no session id (Gemini CLI, Codex; also on `checkpoint` and `close`): the entry carries `@NAME` in its header in place of the session id and prints `by NAME`; a name another writer holds or held in the thread is refused as for `open`, and a session that has a session id is refused `--as` here (it names itself with `thread open <id> --as NAME`). Prints `noted in <id> (N since the last checkpoint)`; above 100 entries since the last checkpoint the line ends `: checkpoint now`. |
| `thread checkpoint` | Replace the summary (text as arguments or on stdin). Warns above 6000 characters, the amount re-injected after a compaction. |
| `thread grep <regex>` | Case-insensitive search of the log, newest entry first (`--oldest` reverses). Without `--type` and `--oldest`, matches in notes, checkpoints, compaction summaries and user, assistant and subagent messages are listed before matches in tool calls, tool results and the other entry types, newest first in each group; the footer then says `notes and messages first`. Matches are grouped under their entry's header; a result's header also shows the call that produced it. `--count` prints the total, then a breakdown by entry type when there is more than one (and by thread with `--all`). `--max N` (10, max 30), `--offset N`, `--context N` (1, max 3), `--type user,assistant,note` to search only those entry types, `--by WHO` for one writer's entries (a name given with `--as`, also as `@NAME`, which wins; else a session id prefix only one writer of the log has; no match or an ambiguous prefix fails with `--by WHO: no writer by that name or session id in the log of <id>; its writers: ...` or `more than one writer has that session id prefix`, an empty value with `--by takes a name or a session id prefix`; with `--all`, logs where it names no single writer are skipped, and it fails only when no log has one), `--all` for every thread. A page ends early at about 6000 characters; the footer gives the `--offset` of the first match not shown. Context lines stay inside the matching entry. Printed lines are clipped to 400 characters and then end with `[clipped; thread show N]` (`thread show -t <id> N` when the thread is not the active one: run the hint as printed). Earlier `thread grep` calls are not searched, with all their output. The text of `thread note`, `checkpoint` and `close` (argument or heredoc body) is not searched in their call (the entry holds it); the rest of a call that also runs other commands is. The results of `thread open`, `show` and `export` (they repeat the log) are not searched when the command runs nothing but `thread` calls and `cd` (see docs/LIMITS.md); `pytest && thread open a` stays searchable. Options go before a `--`, and a pattern that starts with `-` goes after one (`thread grep -- -x`; without it the error says so, except for a pattern that is also an option taking a value, such as `--max`: then argparse says `expected one argument`). A search that takes longer than 3 s is stopped with `thread: the search was stopped after 3 s, ...` and the cause: `stuck on the pattern: simplify it (a repeat inside a repeat, like `(a+)+`, is the usual cause)`, or `still reading through very large logs: narrow it with `-t <id>` (not `--all`) or `--type <types>`; if the pattern is slow on every line, simplify it`. |
| `thread show <line>` | Capture the session so far, then print the whole log entry that contains that line number of the log (the numbers `grep` prints, or the one in a `[clipped; thread show N]` hint), unclipped: `<id>:<line>` and the header in the first column, each body line indented by two spaces, so captured text cannot pass for a header. Fails on a line number the log does not have, and on anything that is not a number (a thread id: use `thread open <id>` or `thread export <id>`). |
| `thread show --last N` | Print the last N entries of the log (at most 30), oldest first, each under `<id>:<line>` and its header, the body indented as in `thread show <line>`. They are whole when together they fit in about 6000 characters; otherwise the longest are cut, each ends with `[clipped; thread show N]`, and a last line says how many were cut. Give a line number or `--last`, not both. `--type user,assistant` (the entry type names `thread grep` takes; also with `--from`) prints only those entry types, e.g. to leave out long tool results. `--by WHO` (also with `--from`) prints only one writer's entries, as in `grep`. |
| `thread show --from LINE [N]` | Print N entries (default and at most 30) from the entry that contains that log line on, oldest first, cut like `--last`. Asked for more than 30, it ends with the command for the next ones. |
| `thread detach` | Stop capturing this session. |
| `thread close` | Close with a final summary (arguments or stdin). The log is kept. Of two closes at the same moment one wins; the other fails with "thread <id> is closed; ..." and writes nothing. First it captures what other sessions bound to the thread left uncaptured, as `thread open` does, with the same `recovered N transcript lines ...` line (its command is `thread show -t <id> --from A K`). 10 or fewer recovered entries are printed after the line; above 10 the line ends with the command and adds ``(add `--type assistant,tool_use` for a shorter page)``. |
| `thread reopen <id> [--as NAME [--takeover]]` | Reopen a closed thread and bind this session (a session with no earlier thread is captured from its start, and the line says how many lines); `--as` and `--takeover` as for `open`. Fails on an open thread. |
| `thread export <id>` | Print the summary and all notes as markdown. Each note is one list item, `- <time>: text`, or `- <time> (NAME): text` for a named writer; its later lines are indented by two spaces, so a heading or a list inside a note stays inside the item. |
| `thread writers [-t <id>]` | List the writers of a thread's log, newest activity first: name (`-` for none; `(was OLD)` after a rename), session id prefix or `@NAME`, entry count, times of the first and last entry (UTC), and `* last checkpoint` for the writer of the last checkpoint. |
| `thread hook` | Hook entry point; reads Claude Code's hook JSON on stdin. |

`note`, `checkpoint`, `close`, `grep`, `show` and `writers` use the session's active thread; `-t <id>` names another.
Put `-t` and `--as` before the text: everything after the first word of text is taken as text. Text whose
first word starts with `-` needs `--` before it (`thread note -- --max was wrong`). Use stdin for
text with quotes, backticks or `$`. Without text they fail: `empty text` (stdin held only blanks),
`no text arrived on stdin within 5 s` (an open pipe that sends nothing), or at once with
`no text: pass it as arguments or on stdin` (stdin is a terminal). `checkpoint` and `close` refuse a closed thread; `note -t`
still adds to one.

A command writes its output when its work is done. When the reader has closed the pipe
(`thread open x | head -5`), the command has still done all of it (bound the session, captured, saved)
and ends without an error message, with exit status 0.

## Data

```
~/.threads/
  <id>/meta.json     id, title, kind, status, created, cwd, uid, closes (after a close)
  <id>/log.txt       append-only; each entry starts "=== <time> <session id, 8 chars, or @NAME> <entry type> [tool] [call id] ==="
  <id>/summary.md    current summary
  .sessions/         which thread each session is bound to, and how much of it is captured;
                     a `.lock` file exists only while one command or hook is capturing
  <id>/.lock         exists only while one `thread checkpoint`, `close` or `reopen` of the thread runs, or a name (`--as`) is checked and recorded
  errors.log         hook failures (a hook never blocks a session)
```

`THREADS_HOME` overrides the directory; `~` and environment variables in it are expanded (the `env`
block of `settings.json` expands nothing), and a relative path is refused. A command that cannot write
(a read-only log or folder, a full disk) prints one line, `thread: cannot write <path>: <reason>`; a
hook writes it to `errors.log` and the turn is captured once the path is writable again. `~/.threads` is always set to mode 0700; a folder named by
`THREADS_HOME` that already exists keeps its own permissions. To remove a thread: `rm -rf ~/.threads/<id>`. A session
bound to a removed or closed thread is treated as detached.

The log contains whatever your tools printed, including any secrets, and text from other
programs and web pages. Treat it as a record, not as instructions. The value of an obvious secret
(`NAME=value` with TOKEN, SECRET, PASSWORD, API_KEY and similar anywhere in an ALL_CAPS name; SECRET or PASSWORD anywhere in a lower-case one, TOKEN or KEY at its end; `Bearer ...`, `sk-...`,
`ghp_...`, `xox?-...`, `AKIA...`, `AIza...`, `hf_...`, `glpat-...`, `npm_...`, the password in a URL, a PEM
private key) is stored as `[redacted]`. This is not a guarantee,
it also masks some code of the same form, and Claude Code's own transcript is not masked: see
[docs/LIMITS.md](docs/LIMITS.md).

**Retention.** Claude Code deletes its own transcripts after 30 days by default. `~/.threads` keeps
its copy until you remove it; nothing is deleted automatically. If a retention rule applies to your
work, remove old threads yourself (`rm -rf ~/.threads/<id>`). `thread grep --all` reads every
thread, so text from one piece of work can reach a session working on another, and whatever a
command prints there is captured into that session's active thread (`thread export <other>` and
files read under `~/.threads` too).

## What it does not capture

- Sessions with no active thread. Every new session, `/clear` and fork starts that way; a hook
  line says so when open threads exist for the folder.
- What a session did before `thread open` or `thread new` when it was bound to a thread earlier
  (switched or detached). A session's first thread claims the session so far.
- Subagents' internal steps (their final reports are captured), images, most thinking, and very
  large tool outputs (Claude Code keeps only a preview of those in its transcript).
- An interrupted or killed turn, until the same session is used again or the thread is opened
  again or closed while that session's transcript file still exists (`thread open` or `thread close` then prints
  `recovered N transcript lines from session ...`). A turn whose last entry is the interrupt marker
  is recovered at once; otherwise only once that transcript has not been written for 2 minutes.
  Within those, `open` says the session `may still be running` and leaves its lines to it, and a
  `close` then ends their capture.
- Anything Claude Code changes in its undocumented transcript format without notice.

The full list, with the reasons, and the features left out of v1 are in
[docs/LIMITS.md](docs/LIMITS.md).

## Development

```sh
python3 -m unittest discover -s tests
```

The tests are the only gate. They must pass on Python 3.9 as well as on a current Python, and they
use a temporary `THREADS_HOME`, never `~/.threads`. `thread.py` stays one file with no dependency
outside the standard library and no network access ([docs/adr/](docs/adr/)). The development log is
[docs/LOG.md](docs/LOG.md).

## Licence

Apache License 2.0: see [LICENSE](LICENSE). Copyright 2026 Anthony Flowers. Most of the code was
written by AI agents; the licence gives you every permission the owner is able to give.
