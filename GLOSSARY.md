# Threads

Long-lived units of work for a coding agent, kept as a searchable record across many sessions.

## Language

**Thread**:
A long-lived unit of work (a project, a feature, an idea, a bug) with exactly one log and one summary. Threads are flat: none contains another.
_Avoid_: Task, ticket, conversation, project (a project is only a kind)

**Session**:
One Claude Code conversation. A session may work on several threads in turn, and several sessions may work on one thread.
_Avoid_: Chat, run, thread

**Active thread**:
The thread a session is bound to at this moment; a session has at most one.
_Avoid_: Current thread, open thread ("open" is a status)

**Bind**:
To make a thread the active thread of a session.
_Avoid_: Attach, join, select

**Detach**:
To leave a session with no active thread, so that nothing more of it is captured.
_Avoid_: Unbind, pause

**Log**:
The append-only record of a thread. The tool never edits, shortens or removes anything in it.
_Avoid_: History, transcript (the transcript belongs to a session)

**Entry**:
One record in the log.
_Avoid_: Line, message

**Entry type**:
What an entry records. The types are: a user message (`user`), an assistant message (`assistant`), thinking (`thinking`), a tool call (`tool_use`), a tool result (`tool_result`), a notice or message from another agent (`subagent`), a notice from a background command (`notification`), a summary Claude Code wrote at a compaction (`compaction`), a note (`note`), a checkpoint (`checkpoint`), and an event: the thread was created, closed or reopened, a session joined it under a name, or capture skipped something (`event`).
_Avoid_: Kind (a kind belongs to a thread), role

**Capture**:
The entries taken from a session's transcript without the agent's involvement. Text is taken as the transcript holds it; images are recorded only as a marker, and lines that Claude Code injects are left out.
_Avoid_: Recording, sync

**Fork**:
A session that Claude Code starts as a copy of another session. It has its own id and no active thread.

**Compaction**:
Claude Code's replacement of a session's earlier context by a summary. The summary is logged; the thread's own summary is put back into context afterwards.

**Call id**:
The identifier that a tool call and its result share, shown in both entry headers.

**Backfill**:
Capture of the part of a session that happened before it was bound to its first thread (in a fork: from the fork on). Creating, opening or reopening a thread backfills; a session bound before is captured from the new binding on.

**Writer**:
A session, or a harness without a session id, that writes entries into a thread; told apart from the others by its session id or its name. Listed by `thread writers`.
_Avoid_: Author, agent, participant

**Name**:
A word a writer goes by in one thread. A session takes it when it binds (`thread open|new|reopen --as`); it is recorded in that thread's log as a `joined as` event and names the session's entries of that thread from the event on, so they can be told apart and selected (`--by`). A name another writer holds or ever held in the thread is refused, except by a takeover.

**`@NAME` writer**:
A writer without a session id (Gemini CLI, Codex) that writes with `thread note|checkpoint|close -t <id> --as NAME`. Its entries carry `@NAME` in the header in place of a session id; it is never bound and never captured.

**Takeover**:
Continuing under a name another session holds (`--takeover` with `--as` on `open` or `reopen`), for an adviser that restarted. Afterwards both sessions read `by NAME`; a session id prefix with `--by` separates them.
_Avoid_: Alias, handle, label (a label is a kind)

**Lead** and **adviser**:
Roles by convention, not stored: the lead is the session that owns the work and checkpoints; an adviser is a named writer (a session, or an `@NAME` writer) that writes notes freely into the same thread and checkpoints only when the lead or the user asks (it answers `: checkpoint now` and the compaction notice with a note).
_Avoid_: Main, helper, reviewer

**Note**:
An entry written on purpose by the agent or the owner.
_Avoid_: Comment, memo

**Summary**:
The current statement of where a thread stands; the only part read in full on resume.
_Avoid_: State, digest

**Checkpoint**:
The act of replacing the summary, and the entry that act leaves in the log. Every replaced summary remains there.
_Avoid_: Save, snapshot

**Kind**:
A free-text label on a thread (project, feature, idea, bug). It carries no behaviour.
_Avoid_: Category, tag, entry type

**Status**:
Whether a thread is open or closed; there are no other statuses. A closed thread has a final summary, by convention with the outcome on its first line; it stays searchable and can be reopened.
_Avoid_: State, done, archived, resolved
