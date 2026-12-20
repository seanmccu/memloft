# Consolidating

A sync never decides what a note means. A note two machines changed is kept twice, and notes that say the same thing
pile up. `memloft consolidate` has Claude Code settle those, and opens a pull request in your memory repo with what it
proposes. Nothing reaches a machine until you merge it and that machine syncs.

It proposes to:

- settle conflicts, also in your `CLAUDE.md`, rules and skills, and in [Copilot CLI's
  files](syncing.md#github-copilot-cli) if that is on;
- merge notes that say the same thing, and correct facts that are out of date;
- move a note to the project it is about;
- move a rule that is true in every project to your `~/.claude/CLAUDE.md`.

## When to run it

It never runs by itself. Run it when:

- memloft reports a conflict that you don't want to settle [by hand](syncing.md#conflicts);
- you have used Claude Code on several machines for a few weeks, since duplicates cause no warning;
- a note keeps turning up in the wrong project.

It uses your Claude account, with one question for each project that has something to settle. If nothing has, it asks
nothing.

## Before you run it

- **Run `memloft sync` on the machines you use,** so that it works from their latest notes.
- **The `claude` command** has to be installed and signed in.
- **GitHub's `gh` command** has to be installed and signed in to open the pull request. Without it, or with a memory
  repo on another host, memloft pushes a branch, names it, and exits with 1. Open the pull request yourself.

```sh
memloft consolidate
```

It can take several minutes. You can go on working: it uses a copy of its own.

## Reviewing the pull request

The pull request lists every file it adds, changes or deletes, with the reason. Compare each with the diff:

- **A deleted note:** is everything you need from it in the note it was merged into?
- **A settled conflict:** did it keep what is true now? Claude can't know which machine was right, only what the two
  versions say.
- **A corrected fact:** is the correction true? Claude sees your notes, not your project.
- **A change to `CLAUDE.md`:** does it hold in every project? The whole file is loaded into every session, so keep it
  short.
- **A note about one machine:** does its description still say which one?

Then:

- **To leave out one change,** undo it on the pull request's branch, for example by editing the file on GitHub, and
  merge the rest.
- **To take all of it,** merge the pull request. Each machine gets the result at its next sync.
- **To take none of it,** close the pull request. Conflicts stay as they are, and the next run asks about them again.

Merge or close it before you run `memloft consolidate` again: it doesn't start a second one while one is open. Without
`gh`, it can't see pull requests, so delete the branch as well.

Do it soon. If you change one of the same files on a machine in the meantime, that can become a conflict of its own.

What Claude Code is asked, and what it can and can't do, is in [design.md](design.md#the-semantic-pass).
