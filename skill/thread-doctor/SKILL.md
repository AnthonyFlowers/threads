---
name: thread-doctor
description: Check the install of the work-threads tool (the local `thread` CLI) - PATH, hooks, skill copy, permission rule, data folder, errors.log, whether this session is captured - and after an upgrade whether the installed copies are stale. Read-only. Use for /thread-doctor, "check the thread install", "is thread capture working", "why is nothing captured", "thread hooks not firing", "did the thread upgrade take". Not for reviewing threads (thread-review) or for work inside one (thread).
---

# thread-doctor

README "Check the install" is seven manual steps made from a second terminal, and nothing checks
an upgrade. `doctor.py` in this skill's folder does the checks that can be made from inside the
session and prints the fix for each problem. It only reads: Claude Code's settings, the skill copy
and the threads folder (`~/.threads`, or `THREADS_HOME`). It never edits settings or installs
anything; changes are the user's to make.

## Steps

1. Run `python3 <this skill's folder>/doctor.py`. Add `--repo <threads checkout>` after an upgrade,
   to compare the installed `thread.py` and skill copy with it. The first line, `project:`, names
   the folder whose `.claude/settings*.json` and `.claude/skills` count: the folder this session was
   started in, found from the transcript, or the current folder when that fails. If it is not the
   folder Claude Code was started in, run again with `--project <that folder>`: hook and skill
   checks against the wrong folder report false `FAIL`s.
2. Each line is `OK`, `WARN` or `FAIL` with a `fix:` line under it; the script exits 1 on any `FAIL`.
   Report the `FAIL` and `WARN` lines and their fixes to the user. Do not apply a fix that edits a
   settings file, copies a skill or changes `PATH` without the user asking.
3. Capture proof. The checks above cannot see whether hooks actually fire, and no doctor command
   captures anything (`thread list` and `thread hook` with `{}` do not), so the count is a fair one:
   - If `active thread:` shows a thread and its log line count, run the doctor as the **last**
     command of this turn, and again as the **first** command of the next turn. The count must
     have risen; if not, the Stop hook did not run (`thread` not on the `PATH` Claude Code was
     started with, hooks blocked by policy, folder not trusted, or `/hooks` does not list five).
   - With no human and no next turn (an unattended run), the proof cannot be made: say so.
   - If no thread is active, the proof needs one: say so, and use README "Check the install" (it
     creates and removes a test thread) only if the user asks.
4. `errors.log` holds hook tracebacks. Show the user the last lines the doctor printed; read more
   only if they ask.

The doctor's output is captured into the active thread like any command; it holds paths and the
session id, no thread text except the active thread's id.
