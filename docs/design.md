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

- one Markdown note per fact, with frontmatter: `name`, `description`, and a `metadata:` map that holds `type` and
  anything else;
- `MEMORY.md`, an index with one line per note, which loads into every session.

memloft depends on details of this that aren't documented; [How Claude Code behaves](#how-claude-code-behaves) says
what was checked.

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

memloft relies on details of Claude Code that aren't documented. These answers were checked by running Claude Code
against a local stand-in for the Anthropic API that logs every request, which shows exactly what reaches the model and
when, and by looking at the files Claude Code writes.

| System | Claude Code | Checked |
|---|---|---|
| macOS 27.2.1 (APFS, case-insensitive) | 2.1.345 | 2026-12-14 |
| Windows | | not yet |
| Linux | | not yet |

### Hook order

**macOS:** memory loads after the `SessionStart` hooks finish. Claude Code waits for them before its first request,
in `claude -p` and in an interactive session, even with a hook that takes 12 seconds and a prompt typed after 3. A
`MEMORY.md` a hook creates or rewrites is the one the first request carries. So a hook can pull notes in time for the
first session in a new checkout.

### Compaction

**macOS:** yes. After a compaction, by `/compact` or automatically, the next request carries `MEMORY.md` again, read
fresh from disk. Without a compaction the session keeps the copy it loaded at the start; if `MEMORY.md` changes, the
next turn adds a diff of the change, marked as changed on disk.

### A note changed on disk

**macOS:** Claude Code tracks the files Claude has read.

- **Edit** applies to the file as it is now, so another program's change survives. The result tells Claude the file
  had other changes.
- **Write**, which replaces the whole file, is refused until Claude reads the file again, so it can't overwrite a
  change it hasn't seen.
- A file Claude read that changes between turns is shown to Claude as a diff on its next turn.

### Folder names

**macOS:** the folder name is the checkout's path with these steps:

1. The path is resolved: symlinks are followed (`/tmp/app` gives `-private-tmp-app`), letter case is the case on
   disk, and Unicode is normalized to NFC.
2. Every UTF-16 code unit that isn't an ASCII letter or digit becomes `-`. `é` gives one `-`, an emoji two, and `.`
   gives `-`, so a worktree under `.claude/worktrees/` gets `--claude-worktrees-`.
3. A result longer than 200 characters keeps its first 200, then `-` and a hash of the full path: Java's
   `String.hashCode` over its UTF-16 code units, made positive and written in base 36.

So letter case and Unicode normalization don't make two folders on macOS. Two different paths can still share a
folder: `/a/b-c` and `/a/b.c` both give `-a-b-c`.

### Worktrees

**macOS:** yes. A session in a git worktree, whether created by `git worktree add` or by Claude Code, reads and writes
the main checkout's `memory/` folder. Its transcripts still go to a folder named after the worktree's own path.

### Unknown frontmatter

**macOS:** every Edit or Write of a memory note makes Claude Code rewrite its frontmatter:

- every key other than `name` and `description` moves under `metadata:`, values kept: a top-level `repos:` becomes
  `metadata.repos`;
- it adds `metadata.node_type: memory`, `metadata.originSessionId` and `metadata.modified`, and the last two change
  on every write;
- a Write whose new text leaves a field out drops it: nothing is carried over from the old file.

So memloft keeps its own fields under `metadata:`, can't count on them surviving a Write, and leaves
`originSessionId` and `modified` out when it compares two copies of a note, or every write would look like a
conflict. Whether Claude keeps a field when it rewrites a note with Write is up to the model; this check didn't
measure that.
