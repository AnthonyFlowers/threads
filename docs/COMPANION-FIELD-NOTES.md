# Companion skills: field notes

Run 2026-11-23 (UTC) on the real `~/.threads` of the Mac: 12 threads, 2 open, all created the same
day. Thread `companion-field-notes`. Scripts from branch `companion-skill` at the commit now named
b1447fb (the branch was rebased after the run), run the
way each SKILL.md says. The thread `harden-thread-doctor` was left out of every run: its log holds a
secret. The text of other threads is paraphrased here, not quoted (ADR 0001: thread data stays out
of repositories).

How the runs were made:

- `doctor.py --repo .` with this session bound (its output holds no other thread's text), twice.
- `thread detach`, then `digest.py <every id but harden-thread-doctor>` and `catchup.py` on four
  threads, outputs to `/tmp/companion-field/`, then `thread open companion-field-notes`. This is
  what both SKILLs ask: run unbound, so the other threads' text is not copied into a log.

## thread-doctor

Printed 17 `OK`, exit 0: PATH (`~/.local/bin/thread` links to the main checkout's `thread.py`),
`--help` and `hook` exit 0, five hooks in the workshop's `.claude/settings.json`, skill copy equal to
the repo's, `Bash(thread:*)`, data folder mode 0700, no `errors.log`, the session id, the active
thread with its log line count, and `thread.py: same as thread.py`.

- Useful: `project:` named the launch folder (`~/Documents/workshop`), not the worktree the shell
  was in; without that the hook and skill checks would have looked in the wrong folder.
- Wrong: `--repo .` printed `same as thread.py` and `same as skill/thread/SKILL.md`, which does not
  say which checkout was compared. **Fixed**: `--repo` is resolved to an absolute path.
- Capture proof could not be made: this was one long unattended turn. The count rose from 31 to 366
  lines between the two runs, but only because `thread note` and `thread open` capture the turn so
  far. The SKILL's rule (last command of a turn, then first of the next) is right; a rise inside one
  turn proves nothing about the Stop hook.
- New since piece 1: a `WARN thread show` line when the installed `thread` has no `show` command.
  It did not fire here (the install is current).

## thread-review (digest.py)

One header line, then one block per thread; no flags fired.

- Useful: the closed blocks put the `Outcome:` line first, and long ones now end with
  `[clipped; thread show -t <id> N]`, which printed the whole closing summary. The open block of
  `personal-identity-guide` showed its next steps without opening it.
- Wrong: with id prefixes the header said `2 open, 9 closed` and nothing about the thread left out.
  A reader who left one out on purpose cannot see that it worked; one who did it by accident cannot
  see it either. **Fixed**: the header adds `N left out by the prefixes`.
- Noisy: a closed block still prints `since checkpoint: 0 entries, 0 notes, 0 sessions`. Left as is:
  `companion-skill-third` had `1 entries, 1 notes` there, a note written with `note -t` after the
  close, and that is the only place it shows.
- Not a digest defect: outcome lines quote commit ids that the rebase of `companion-skill` made
  stale (`c52989c`, `57cd042`, ...). The digest cannot know; the thread skill already says to
  verify repository facts.
- Not tested by this data: `STALE`, `IDLE`, `OLD`, `OVER-LIMIT`, `FOLDER-GONE`, `UNREADABLE` (every
  thread is less than a day old, every folder exists). The unit tests cover them.

## thread-catchup (catchup.py)

Ran on `personal-identity-guide` (open, another session at work), `companion-skill-third` (closed,
one note after the close), `harden-thread-review --back 2` (56 entries), `harden-thread-catchup
--back 0` (30 entries), and the prefix `harden` (ambiguous: exit 1 with the three ids).

- Useful: per session, the notes, commits and the commands with their descriptions gave what each
  session did in 10 to 25 lines. The `[clipped; thread show -t <id> N]` hints on notes and heredoc
  commands led to the whole entry. The header line `checkpoint <time> (log line N)` matched.
- Wrong: `harden-thread-catchup` listed a commit `fix: a`. No such commit was made: it was one of
  the sample commands in a `python3 - <<'EOF'` script that tried the commit regex (log line 428).
  **Fixed**: heredoc bodies are removed before the commit match; that script now shows under
  `commands` with its description.
- Wrong: a heredoc line like `area: summary` or `DECISION: ...` was read as a new `key:` field of
  the call, which cut the command short (a multi-line command could lose its clip hint, and a
  `git commit` after such a line was missed). **Fixed**: only the input keys of the tools catchup
  reads start a field (shortcut: a heredoc line `description: x` still splits).
- Noisy: `thread note <<'EOF'` and `thread checkpoint <<'EOF'` were listed under `commands`, though
  the note or checkpoint is already shown. **Fixed**: `thread grep|show|note|checkpoint|close` calls
  are left out (`thread show` only repeats the log, as `grep` does).
- Noisy, left as is: a long `cd /Users/.../threads-wt-companion && ...` prefix takes most of the
  200 characters of a command; the description after `#` still says what it was for.
  `(N earlier not shown)` hides the first commands of a long session; `--back` does not help there,
  `thread grep -t <id> 'command:'` does.
- Known gap, as documented: files changed by a script (`python3 - <<'EOF'` that writes files)
  appear only under `commands`, never under `files changed`.

## Fixes made

| Skill | Defect | Fix | Test |
|---|---|---|---|
| catchup | commit found inside a heredoc body | `outside_heredocs()` before the commit match | `test_heredoc_bodies_and_own_calls` |
| catchup | `word: text` heredoc line taken as a new field | `KEYS`: only known input keys start a field | same |
| catchup | `thread note/checkpoint/show` repeated under commands | `OWN` pattern, left out | same |
| digest | prefixes hide threads silently | header `N left out by the prefixes` | `test_flags_sections_and_read_only` |
| doctor | `--repo .` prints relative paths | `--repo` resolved | `test_repo_paths_are_absolute` |
