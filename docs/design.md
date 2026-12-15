# memloft design

This is the design memloft is built to. Issues and pull requests can point at its sections; a change to the design
changes this file in the same pull request.

## What memloft is

memloft does three things with the memories Claude Code keeps:

1. **Backs them up**, so losing a machine doesn't lose what Claude Code learned on it.
2. **Syncs them across the user's machines** through a private git repo that belongs to the user.
3. **Consolidates them:** the same project's memories drift apart on different machines, and memloft brings them back
   together.

## Claude Code first

memloft starts with Claude Code. Other agents can come later, but nothing is built for them now.

Claude Code's auto memory is plain files in `~/.claude/projects/<folder>/memory/`:

- one Markdown note per fact, with frontmatter: `name`, `description` and `type` (Claude Code 2.1.3xx asks for `type`
  under `metadata:`, so memloft has to accept it in either place);
- `MEMORY.md`, an index with one line per note, which loads into every session.

Much of this isn't documented. [How Claude Code behaves](#how-claude-code-behaves) records what was checked and how.

## What is synced

Only files that belong to the user. Files committed in a project are never synced: git already carries those.

| Where | Files |
|---|---|
| Each checkout | `CLAUDE.local.md`, `.claude/settings.local.json` |
| Home folder | `~/.claude/CLAUDE.md`, `~/.claude/settings.json`, each project's auto memory (`~/.claude/projects/<folder>/memory/`) |

Transcripts are never synced.

## An allowlist

`~/.claude` also holds credentials, so memloft works from an allowlist: only the paths listed above ever leave it.
Anything not on the list stays on the machine, including files Claude Code adds in later versions.

## One memory per project, not per folder

Claude Code names each memory folder after the checkout's path. The same project on another machine, or in another
clone on the same machine, gets a different folder and starts from nothing.

memloft matches folders by the checkout's git remote instead, so every checkout of a project shares one memory.
Worktrees need nothing extra: Claude Code already gives them the main checkout's memory.

## Two layers of consolidation

1. **A mechanical merge on every sync.** No model is involved. A note changed on only one machine takes that change.
   A note both machines changed is flagged for the user, never overwritten.
2. **A semantic pass now and then,** run by Claude Code itself: it merges duplicate notes, fixes stale facts and
   settles contradictions. Its changes land as a pull request in the user's repo, and the user reviews them before
   they reach any machine.

## `MEMORY.md` is rebuilt, never merged

`MEMORY.md` is derived from the notes: one line per note. memloft rebuilds it from the merged notes on every sync
instead of merging the copies from each machine, so it can't conflict or drift from the notes it lists.

## One private repo per user

Each user syncs through a git repo of their own. It is never shared with other users, and memloft refuses to sync to
a public repo.

## It syncs from Claude Code's hooks

memloft runs from Claude Code's hooks. There is no daemon or background service to install or keep running.

## How Claude Code behaves

memloft depends on details of Claude Code that aren't documented. These were checked by experiment, not taken from
docs, so check them again when Claude Code changes in a way that touches memory.

| Question | Windows | macOS | Linux |
|---|---|---|---|
| 1. Is memory loaded before the `SessionStart` hook? | Yes (2.1.325) | not checked | Yes in 2.1.325, no in 2.1.347 |
| 2. Is `MEMORY.md` loaded again after compaction? | Yes, read from disk again (2.1.341, 2.1.345) | not checked | Yes, read from disk again (2.1.347) |
| 3. What if another program changes a note Claude is editing? | Edit and Write refuse until Claude reads it again (2.1.345) | not checked | Write refuses; Edit applies if its text still matches (2.1.325, 2.1.347) |
| 4. How is a path turned into a folder name? | See below (2.1.325) | not checked | See below (2.1.347) |
| 5. Do worktrees share the main checkout's memory? | Yes, reads and writes (2.1.325, 2.1.345) | not checked | Yes, reads and writes (2.1.347) |
| 6. Are unknown frontmatter fields kept? | Yes, but their shape can change (2.1.345) | not checked | Yes, but their shape can change (2.1.347) |

**Where it was checked:** with the Claude Code versions in the table.

- Windows 11: 2.1.325 (the `claude` command, in print mode, `claude -p`) and 2.1.341 to 2.1.345 (the Claude desktop
  app).
- Linux: Ubuntu 24.04 under WSL 2, with 2.1.347 (the native build) in print mode, and 2.1.325 for questions 1 and 3.
- macOS: not available yet.

**How:** every session writes a transcript to `~/.claude/projects/<folder>/<session id>.jsonl`. It records the cwd,
the system prompt, and each file loaded into context with a timestamp: `MEMORY.md` shows up as an `instructions`
attachment of type `AutoMem`. Claude Code writes these even when the session then fails to sign in, so questions 1,
4 and 5 were answered from the transcripts of short `claude -p` runs in scratch folders. On Windows, question 2 was
answered from transcripts of real sessions on the same machine; on Linux, from a scripted session fed several prompts
through `--input-format stream-json`. Questions 3 and 6 were answered by running the tools and asking Claude.

### 1. Hook order

It depends on the version, not the platform.

- **2.1.325** (Windows and Linux) reads `MEMORY.md` before the `SessionStart` hook has finished. On Windows, a hook
  that rewrote `MEMORY.md` finished at 01:49:35.18, and the session's `AutoMem` attachment, logged at 01:49:35.50,
  still held the old index. In a new checkout, where the memory folder starts empty, the first session loaded no
  memory at all. On Linux, with a hook that waits 2 seconds before writing, 2.1.325 also loaded the old index.
- **2.1.347** (Linux) waits for the hook. The same 2-second hook finished at 02:00:47.790, the session loaded the
  index it had just written at 02:00:47.822, and the first session in a new checkout saw the hook's notes.
  Windows wasn't checked on this version.

So with current versions, notes memloft pulls in `SessionStart` reach the session that is starting. memloft can't
rely on that while older versions are in use: with them the notes only reach the next session, unless the hook also
hands them to Claude Code another way, such as in the hook's own output.

Checked in print mode only. An interactive session may order these differently.

### 2. Compaction

Yes. After every compaction, Claude Code attaches `MEMORY.md` again, read from disk at that moment.

- **Windows:** in real sessions where notes were added, the copy attached after each automatic compaction already had
  the new lines.
- **Linux:** a session loaded an index naming codeword A; the index was then changed to B on disk. Without
  compaction, the session kept A to the end and answered A. After `/compact`, the next turn attached the index again
  and Claude answered B. Resuming a session with `--resume` also reads it again.

So `MEMORY.md` is not reloaded when it changes, only at these points. Notes memloft pulls in mid-session reach a long
session at its next compaction.

### 3. A note changed on disk

Claude Code notices a file that changed after Claude last read it. What it does depends on the tool:

- **Write** refuses everywhere it was checked: "File has been modified since read, either by the user or by a
  linter. Read it again before attempting to write it." Claude then reads the file again and works from the new copy.
- **Edit** refused the same way on Windows, in the desktop app. On Linux, in the `claude` command (2.1.325 and
  2.1.347), it applied the edit if the text it replaces was still there, kept the other program's change, and told
  Claude: "the file had been modified on disk since you last read it — the edit applied cleanly, but the file
  contains other changes not in your context." Whether that difference comes from the platform or from the desktop
  app wasn't settled.

Either way, a change memloft makes isn't silently overwritten by these tools. Two gaps remain: the check can't cover a
change made between it and the write itself, and commands Claude runs through its shell tool (`sed -i`, `cat >`)
aren't checked at all. memloft still compares a note against what it last synced before overwriting it.

### 4. Folder names

Every character of the checkout's absolute path that isn't an ASCII letter or digit becomes `-`:

| Path | Folder |
|---|---|
| `C:\Users\you\git\app` | `C--Users-you-git-app` |
| `C:\…\café-ü` | `C--…-caf---` (each non-ASCII letter is one `-`) |
| `C:\…\e😀x` | `C--…-e--x` (a character outside the Basic Multilingual Plane is two `-`, one per UTF-16 unit) |
| `/home/you/git/app` | `-home-you-git-app` |

The rule is the same on Windows and Linux, including for non-ASCII names and long paths.

- **Long paths:** a name over 200 characters is cut to 200 and followed by `-` and a short hash, such as
  `…bbbbbbbb-86bhao` (207 characters). The hash isn't documented, so memloft can't compute these names; it has to find
  them, for example by the 200-character prefix.
- **Letter case:** on Linux, `plain` and `Plain` are different folders, and they get different memory folders.
- **One checkout seen from Windows and WSL** gets two folders: `C:\Users\you\git\app` is `C--Users-you-git-app`
  on Windows and `/mnt/c/Users/you/git/app` is `-mnt-c-Users-you-git-app` in WSL. Matching by git remote joins them.
- **Drive letter case:** a session started in `c:\…` (the cwd recorded in lowercase) used the same `C--…` folder as
  one started in `C:\…`. But this machine also has a `c--Users-…` folder made by an older version in February 2026,
  so memloft has to treat names that differ only in the drive letter's case as the same folder.
- **Names are lossy:** `my-app`, `my_app` and `my app` in the same parent all map to `my-app`. This is one more reason
  memloft matches projects by git remote, not by folder name.

### 5. Worktrees

Yes. A session in a worktree made with `git worktree add`, outside the main checkout, loaded the main checkout's
`MEMORY.md`, and its system prompt pointed it at the main checkout's memory folder for writing. Its transcript still
went to a folder named after the worktree's own path, which got no `memory` folder. The same holds for the desktop
app's worktrees under `.claude/worktrees/`, and on Linux.

So memloft uses the main checkout's path (git's common directory) for memory, and can't use a transcript's folder to
find a session's memory.

### 6. Unknown frontmatter

Claude kept fields it doesn't use. On Windows, in two runs on notes with `repos:` and `machine:` fields, by a fresh
Claude (Opus 5.5) given no hint that the fields mattered:

- Asked to update an out-of-date note, it left the frontmatter exactly as it was.
- Asked to merge two notes, it kept both fields but changed `machine:` from one value to a list of both machines'
  values (`[desktop-2, laptop-7]`).

The same two tasks gave the same results on Linux (2.1.347, Opus 5.5 through `claude -p`): the update left the
frontmatter alone, and the merge turned `machine:` into `[laptop-7, desktop-2]`.

So memloft's fields survive Claude's rewrites, but not always in the shape memloft wrote them. memloft has to read
them loosely (a value or a list) and must not depend on them for anything a lost field would break. This is model
behavior from four samples, not a guarantee.
