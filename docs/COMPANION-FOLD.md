# Decision: keep the companion skills as scripts, or fold them into thread.py

For the owner. Status: open, nothing changed (thread `companion-fold-paper`). Branch
`companion-skill`, after the field run (`docs/COMPANION-FIELD-NOTES.md`).

## The options

- **A. Keep** three skill folders, each a `SKILL.md` and a script run with `python3 <folder>/x.py`.
- **B. Fold all** into thread.py: `thread status` (digest.py), `thread doctor` (doctor.py),
  `thread open --sessions` (catchup.py). The skill texts move into `skill/thread/SKILL.md` or stay
  as script-free skill folders.
- **C. Fold two**: `thread status` and a read-only catchup command; doctor stays a script.

## Size today

| File | Lines | Tests | Test time |
|---|---|---|---|
| thread.py | 908 | 33 (`test_thread.py`, 887 lines) | 1.3 s |
| digest.py | 166 | 3 | 0.04 s |
| catchup.py | 174 | 6 | 0.05 s |
| doctor.py | 251 | 10 | 1.9 s (runs `thread` as a subprocess) |

## Duplicated code

What the scripts repeat from thread.py, and how the copies already differ:

| Piece | In thread.py | Copies | Drift today |
|---|---|---|---|
| `home()` (`THREADS_HOME`) | yes | digest, catchup, doctor | none |
| `printable()` | yes | digest, catchup | digest's set differs: it turns tabs and other whitespace into spaces, thread.py drops control characters only |
| log header `HDR` | yes | digest, catchup | digest does not capture the tool name |
| `entries()` | yes | catchup | catchup numbers lines with `splitlines()`, thread.py by file lines; equal only because the stored log never holds other line separators (LIMITS) |
| since-checkpoint, events left out | `since_checkpoint()` | digest `scan()`, catchup | this was a real bug once: catchup counted the `closed` event as work (fixed 2026-11-23) |
| entry-type breakdown | `by_type()` | catchup | none |
| id prefix resolve | `resolve()` | catchup | catchup does no meta check |
| clip width 400, CAP 6000 | yes | catchup, digest | digest clips summary lines at 300 |
| heredoc regex | `HEREDOC` | catchup | different on purpose (catchup keeps the opening line) |
| `meta.json` checks | `meta()` | digest | digest adds id == folder name |
| lock age 5 s | `LOCK_STALE` | doctor | none |
| hook events | `hooks.json` | doctor `EVENTS` | a test fails on drift |
| tool-input `key: value` format | `tool_input()` | catchup `fields()` | the format is ambiguous for multi-line values; catchup guesses keys (field run defect) |

About 80 lines are copies. The bigger cost is that each copy has to keep up with the log format
on its own. Two of the five field-run defects came from that.

## Test cost

- A: the companion tests write their logs through the real thread.py, so a change to the format
  fails them. That cross-check is the reason they exist, and it works. Running them costs nothing
  (2 s, almost all of it doctor's subprocess runs).
- B or C: the copies go, and so do the tests that guard against drift (`test_events_match_hooks_json`
  stays). The tests themselves stay much the same, either in `test_thread.py` or in their own
  files. Doctor's subprocess tests stay slow wherever they live.

Test cost does not settle the choice either way.

## Install and permission steps

- A: base install (link thread.py, copy `skill/thread`, paste hooks, the `Bash(thread:*)` rule),
  plus one `cp -r skill/<name> ~/.claude/skills/` for each companion. Every run is
  `python3 ~/.claude/skills/<name>/x.py`, which `Bash(thread:*)` does not cover. So each run asks for
  permission, unless the owner adds a `Bash(python3 ...)` rule. On the work machine that rule is
  wide. After an upgrade, companion copies can go stale: doctor checks only `skill/thread`.
- B or C: nothing more to install; `Bash(thread:*)` covers the commands; an upgrade is still one
  file. If the skill texts stay as their own folders, they are text only and can go stale
  harmlessly. If they move into `skill/thread/SKILL.md`, that file (12.4K now) grows by about 6K,
  and that text loads every time the thread skill triggers.

## Risks

- **ADR 0002 (one file, read in full for a security review).** B adds about 450 lines (+50%) to
  thread.py; C adds about 250 (+27%). Under A the reviewer reads the same code, just in four
  files, and each companion can be left uninstalled, so it never needs approval.
- **Doctor inside thread.py cannot diagnose a broken thread.py.** Its first checks are "is `thread`
  on PATH, does `--help` run, does `hook` exit 0". A syntax error, the wrong Python, or a bad link
  stops `thread doctor` before it prints anything. Doctor also parses Claude Code's settings files,
  which thread.py does not read today; folding it in adds that to the file under review.
- **`thread open --sessions` changes what catchup means.** catchup is meant to run before `open`,
  while the session is not bound, so its digest is not copied into the thread's own log. `open`
  binds. Folded this way, every catch-up is captured into the log it summarises. A read-only
  command keeps the current behaviour (`thread catchup <id>`, or `thread show --since -t <id>`).
- **`thread status` prints the text of every thread.** It is captured into the active thread, as
  the digest is today. Folded, it could warn when the session is bound, which a script cannot do
  without calling `thread list`.
- **The command set grows.** CLAUDE.md asks that README and `skill/thread/SKILL.md` change in the
  same commit as a command. Each new command is a new surface for the work-machine review. None of
  the three is on the LIMITS "Not in v1" table, but each is still a change to thread.py, which is
  the owner's call.
- **Evidence is thin.** The field run used one day of data: no `STALE`, `IDLE` or `OLD` flag fired,
  and none of the companions is installed. Nobody has used them in real work yet.

## Recommendation

**C, but not yet. Keep A until the companions have been used for real.**

- Doctor stays a script in every case: it has to run when thread.py does not.
- Fold digest and catchup once either is installed and used, or once the next format change
  breaks a copy. Fold them as `thread status` and a read-only `thread catchup <id>`, never as an
  option of `open`. They share the most code with thread.py, the permission rule then covers them,
  and the drift risk goes away.
- If the work machine's reviewer prefers one file, fold earlier. If they prefer a small core with
  optional extras, A can stay for good.

## Open questions for the owner

1. A, B or C, and when?
2. If C: should the skill texts move into `skill/thread/SKILL.md`, or stay as script-free skill
   folders?
3. Is a `Bash(python3 ...)` permission rule acceptable on the work machine? If not, A means a
   permission prompt on every run.
