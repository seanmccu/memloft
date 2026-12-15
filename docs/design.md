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

- one Markdown note per fact, with frontmatter: `name`, `description` and `type`;
- `MEMORY.md`, an index with one line per note, which loads into every session.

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
