# thread: reference

Details behind `SKILL.md`, one section per subject.

## Error messages

Each message names its fix.

- `no Claude Code session id: nothing bound`: capture is off. Tell the user, and pass `-t <id>` on
  every command.
- `note`, `checkpoint` and `close` need text; pass it on stdin (arguments also work for plain
  words). Without text they fail: `empty text` when stdin held only blanks, `no text arrived on
  stdin within 5 s` when stdin is an open pipe that sends nothing, and at once with `no text: pass
  it as arguments or on stdin` when stdin is a terminal.
- If a command says the thread "was closed or removed by another session", this session is no
  longer captured. It says so once; after that, commands say `no active thread`. Until a command
  has said it, each session start (resume, compaction) prints the same fact as `Thread <id> was
  closed or removed by another session, ...`. Tell the user, and open the thread again only if
  they ask.
- A closed thread accepts `note -t` only; any other command on it fails and names
  `thread reopen`.
- A pattern that starts with `-` without `--` before it: the command fails (see Grep options).
- `--as` and `--by` errors: see Several writers.

## PowerShell

Pipe a here-string instead of a heredoc: a line `@'`, the text, then a line `'@ | thread note`.
There, never pass text or a regex containing `|`, `&`, `<` or `>` as an argument to `thread`: the
wrapper would run part of it as a command. For such a regex, ask the user for the path of
`thread.py` and run `python <path>\thread.py grep '<regex>'`.

## Ids and `thread list`

- An id may be shortened to a unique prefix; an empty id is an error. A number is taken as an id
  prefix too (`thread open 20` opens `2024-plan` and says so): read a log line with
  `thread show N`.
- The kind is stored in lower case; `--kind` filters ignore case.
- Each `thread list` row is mark, id, kind, status, last log activity (`2026-11-23 13:29`, UTC,
  like the log), title. `*` marks this session's active thread.
- A new session, a session after `/clear` and a forked session have no active thread until one is
  opened. A resumed session keeps its thread.

## Capture of other threads

Everything a command prints is captured into the active thread, text of other threads too:
`thread grep --all`, `thread export <other>`, files read under `~/.threads`, a script that
summarises all threads. Do that only when needed, narrowly (`--count` first, `-t <id>`).

Later searches leave out what only repeats the log or an entry:

- `thread grep`: its call and its output, and anything else the same shell command prints.
- `thread open`, `thread show`, `thread export`: their output, when the shell command runs nothing
  but `thread` commands (each part a `thread` call, or `cd` to a path without spaces). Mixed with
  other commands, the output is searched like any entry.
- `thread note`, `thread checkpoint`, `thread close`: the text (argument or heredoc body), always;
  it is in the note or checkpoint entry itself. The rest of the call stays searchable when the
  same shell command runs other commands (`git log --grep x && thread note ...`).

Files read under `~/.threads` and scripts that print other threads' text are captured and
searchable like any entry.

## Secrets and redaction

Capture includes secrets: the output of `env`, a token in a config file you read, a key in a
command line. Obvious patterns are stored as `[redacted]`: an assignment to a secret name
(`TOKEN=...`, `password: ...`), `Bearer ...`, a PEM key, key shapes such as `ghp_...`, `sk-...`,
`AIza...`, `hf_...`, `glpat-...`, `npm_...`, and the password in `scheme://user:password@host`.
That is no guarantee. A name in ALL_CAPS (environment-variable form) with a secret keyword in it
is masked except for an empty value, `null`/`none`/`true`/`false`, an unquoted number of fewer
than 6 digits when the name holds neither SECRET nor PASS (`MAX_TOKENS=512`; `PASSWORD=12345` is
masked), and
unquoted code with a space beside the `=` (`HF_TOKEN = os.getenv('HF_TOKEN')`; written
`HF_TOKEN=os.getenv(...)`, as in a shell, it is masked whole). A lower or mixed case name counts
with SECRET or PASSWORD anywhere in it, and with TOKEN or a KEY keyword only at its end (anywhere
for a quoted value of 12 or more characters); plainly code stays (`token = get_token()`,
`token: Pool`), but a quoted value is masked: `eos_token = "<|endoftext|>"` is stored as
`eos_token = "[redacted]"`. A value is masked whole or not at all. Only the user can edit the
log.

## Backfill on `thread new`, `open` and `reopen`

If the session had no thread before, everything said so far in the session is captured too (the
command says how many lines; `thread open` says it last, after the view, which the backfilled
entries do not fill). A session that had a thread before (switched, or detached) is captured from
that point on only. That includes anything the session read from OTHER threads before
(`thread show -t <id> <line>`, `thread grep -t <id> <regex>` or `--all`): the new log then holds
copies of the older threads' text. Those are stored but not matched by `thread grep` (see Capture
of other threads); text read straight from files under `~/.threads`, or quoted in messages, is
matched. Secrets printed before the bind are captured too. In a fork, backfill starts at the
fork (the copied history of the parent is left out). If the command prints `(this session's
transcript is not in reach yet: its earlier lines are captured into <id> at the end of this
turn)`, the backfill happens at the end of the turn. Tell the user about the backfill.

## Recovered transcript lines on `thread open`

A first line `recovered N transcript lines from session <name or id> that ended without a capture ...`
means an earlier session stopped (interrupted, archived) before its last turn was logged, so its
summary and notes may not cover its last actions. There is one line per recovered session,
naming the log lines (`they are log lines A-B ...`). With 10 or fewer entries they are printed
under it, each clipped at 600 characters. Above 10, or when that text would be too long, the line
ends with the command that prints them, `thread show --from A K`, and adds that
`--type assistant,tool_use` gives a shorter page. Read them before you do anything else in the
thread. A clipped entry ends with a `[clipped; thread show N]` hint. No such line does not prove the log is complete (the
transcript may be gone).

`session <name or id> may still be running (its transcript was written S s ago): its latest lines
are not in the log yet; if it has stopped, run \`thread open <id>\` again in R s to recover them`
is another session on the thread whose transcript was written in the last 2 minutes and whose
last uncaptured entry has no interrupt marker (a lead in mid-turn, or one killed moments ago). A
session whose last turn was interrupted is recovered at once. Its lines are left to its own
hooks. If the user says it has stopped (or its work is missing later), run `thread open <id>`
again after R seconds. `thread close` prints `... its latest lines are not in the log, and the close
ends their capture` instead: those lines will not be logged, and `thread reopen` does not bring
them back. Closing ends capture for every session bound to the thread. Ask the user before you
close a thread another session is still working in.

## `thread open` output

It prints the summary, then the count of entries after the last checkpoint, by entry type
(`7 entries ... (3 tool_use, 3 tool_result, 1 note)`), with their notes and latest messages; the
other types are not shown, grep for them. A few are normal (the end of the turn that wrote the
checkpoint); many mean the summary is stale. With none it prints
`0 entries since the last checkpoint: the summary is current.` An entry above 600 characters ends with
`[clipped; thread show N]`: run that for the whole entry. Above about 6000 characters whole
entries are left out, the oldest message first and notes last, under a line
`[N left out, oldest messages first]`. An entry of a named writer starts `[time type by <name>]`.
When other writers wrote since the last checkpoint, a line before the count names them with their
entry counts: `-- other sessions wrote here since the last checkpoint: adviser-1 12, 4f2a91c0 3
entries; ...`. Two sessions under one name (a takeover) are listed with their ids:
`adv (4f2a91c0) 1, adv (9e8d7c6b) 1`.

## Several writers

- `thread open <id> --as <name>`, `thread new <title> --as <name>` or `thread reopen <id> --as <name>`
  binds under a name: a letter, then up to 23 letters, digits, `_` or `-`. It is recorded in that
  thread's log as an event, `joined as <name>`, when it is new for the session there, and names
  the session's entries of that thread from the event on. It holds for that thread only: opening
  another thread without `--as` is unnamed there; `--as` with another name renames from then on.
- A name another writer holds or ever held in that thread is refused before anything changes:
  `thread: the name <name> is taken in <id> by <writers>; choose another, or pass --takeover to
  continue under it. Writers: <name> (<id>), ...`. `--takeover` (on `open` and `reopen`, with
  `--as`) continues under the name, for an adviser that restarted. Both sessions then print
  `by <name>`; a session id prefix with `--by` tells them apart. A name that is a writer's session
  id there (`aaaa1111`) is refused too: `--by` would never reach that writer.
- A harness with no session id (Gemini CLI, Codex) cannot bind. It writes with
  `thread note -t <id> --as <name>` (also `checkpoint` and `close`); its entries carry `@<name>` in
  the header in place of a session id and print `by <name>`. A session with a session id names
  itself only through `open`, `new` or `reopen --as`: `--as` on its `note` fails and says so.
  `open`, `new` or `reopen --as` without a session id binds nothing and says where `--as` goes.
- `--by <who>` on `grep` and on `show --last` / `--from` keeps only entries of one writer: a name
  (also `@<name>`) or a prefix of a session id (the 8 characters in the header) that only one
  writer of the log has. Examples: `thread show --last 30 --by adviser-1 --type note`,
  `thread grep --by adviser-1 '<regex>'`, `thread grep --by 9e8d '<regex>'`. No such writer, or a
  prefix more than one writer has: `--by <who>: no writer by that name or session id in the log of
  <id>; its writers: ...` (or `more than one writer has that session id prefix`). An empty value:
  `--by takes a name or a session id prefix`. With `--all`, a log where `--by` names no single
  writer is skipped, and only when no log has one: `... (prefix of one writer only) in any thread`.
- `thread writers` lists the writers of a log, newest activity first: name (`-` for none, with
  `(was <old name>)` after a rename), the session id as headers hold it (or `@<name>`), entry
  count, the times of the first and last entry, and `* last checkpoint` on the writer of the last
  checkpoint.
- `thread export` prints a named writer's notes as `- <time> (<name>): text`.
- The summary is shared: whoever checkpoints last replaces it for all. An adviser writes notes
  freely and checkpoints only when the lead or the user asks; the lead reads the advisers' notes
  and folds them into its checkpoint.

## Checkpoint tips

- Details belong in the log, not the summary.
- For an idea thread, Progress holds the candidate ideas and how well each is supported.
- Cite `<id>:<line>` (from grep) for a finding you may need to re-check.
- Near the 6000-character limit, cut finished work to one line each.
- What will not survive a reboot or the session's end, to mark as such in Next steps: `/tmp`
  paths, agent ids, "reports by 11:30".
- A closing summary may point to the first checkpoint for standing rules:
  `thread grep -t <id> --type checkpoint --oldest '.'` prints it.

## Grep output

Each match is printed under the header of its entry, as `> N: text`:

```
billing-null:3  === 2026-11-23T13:29:00Z 4f2a91c0 note ===
> 4: the retry timeout was raised to 30 s
[matches 1-1 of 1]
```

`N` (here 4) is the log line number: `thread show 4` prints that entry whole. `billing-null:3` is
the thread and the line of the entry's header.

- Matches of one entry are listed under its header (`thread:line`, time, session, entry type,
  then `  by <name>` for a named writer),
  each line with its line number and `>` on the matching lines. `--` separates entries; an
  indented `--` marks lines left out inside one. The header of a tool result ends with `<- ` and
  the call that produced it. When the match is in the header itself (a call id, a tool name), no
  line carries `>`.
- Printed lines are clipped to 400 characters and then end with `[clipped; thread show N]`, or
  `[clipped; thread show -t <id> N]` for a thread that is not the active one. For the whole entry,
  run `thread show <line>` with any line number of it (`-t <id>` for a thread that is not the
  active one). Do not read `log.txt` with `sed` or `cat` for this.
- Without `--type` and `--oldest`, notes and messages (note, checkpoint, compaction, assistant,
  user, subagent) come first, newest first, then tool output newest first; the footer then ends
  `; notes and messages first`. Otherwise matches come newest entry first (`--oldest`: oldest
  first). 10 per page, fewer when the lines are long; `--max` up to 30. The footer gives the
  `--offset N` for the next page, which follows the same order.
- `--count` prints the total and, when the matches are of more than one entry type, how many are of
  each; page footers show the same. With `--all` it also lists the matches per thread.
- Its call and output are stored but never searched (the output only repeats the log); anything
  else the same shell command prints becomes unsearchable with it (Capture of other threads).

## Grep options

- Put `--` before a pattern that starts with `-`, with any options ahead of it:
  `thread grep --count -- '-x'`. Without it the command fails: for most patterns the error names
  this fix; for a pattern that is also an option taking a value (`--max`, `--offset`,
  `--context`, `--type`, `--by`, `-t`) it says only `argument --max: expected one argument`.
- A search that runs longer than 3 s is stopped, and the message names the cause.
  `thread: the search was stopped after 3 s, stuck on the pattern: simplify it ...`: a repeat
  inside a repeat (`(a+)+`, `(\w+\s*)*x`); write the pattern without it. 
  `... still reading through very large logs: narrow it with ...`: the pattern is fine and the logs are large (mostly with
  `--all`); search one thread (`-t <id>`) or fewer entry types (`--type`). A pattern is matched
  against one log line at a time.
- A tool call is stored as `key: value` lines (`command: ...`, `file_path: ...`), so a command or
  path can be searched as typed. A call and its result carry the same call id in their headers;
  grep that id to see both (with `--context 3` for more of each).
- `--context N` sets the lines shown around each match, inside its entry: 0 to 3, default 1.
- On zero matches with `--type`, re-run without it and with `--count` before you work it out again.
- Entry types for `--type`: `user`, `assistant`, `thinking`, `tool_use`, `tool_result`,
  `subagent`, `notification`, `compaction`, `note`, `checkpoint`, `event`. The user's answers to
  question prompts are `tool_result` entries: for "what did the user answer" search
  `--type tool_result,user`. A subagent's report arrives either as the `tool_result` of its Agent
  call or as a separate message turn, which is a `subagent` entry (as are background-agent notices
  and messages from other agents). Both are captured, so search `--type tool_result,subagent` for a
  report.

## `thread show` output

An entry prints as its header (`<id>:<line>  === time session type ===`, then `  by <name>` for a
named writer) in the first column and
every body line indented by two spaces. Only a line that starts in the first column is a header:
an indented line that looks like one is captured text (the same holds for the indented later lines
of an entry in `thread open`). Take the two spaces off when you copy text. `--type` filters
`--last` and `--from` alike.

## Pipes

The output is already capped. If the reader of a pipe closes it, the command still does all of its
work (`thread open x | head` still binds).
