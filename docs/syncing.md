# Syncing

What memloft syncs, when, and what it does when two machines changed the same file. Setting it up is in the
[README](../README.md#getting-started), and every command and option in [cli.md](cli.md).

## When it syncs

With automatic sync on, memloft runs from the hooks of each agent it syncs: Claude Code, and Copilot CLI if it is on. You don't have to start it when you log in, and
nothing keeps running in the background. Each time, it syncs and exits:

- **When a session starts, resumes or was compacted,** it syncs, and tells Claude which notes are new.
- **After every turn,** it syncs if a note, your `CLAUDE.md`, a rule or a skill changed.

So some changes take a while to arrive:

- **A session that stays open** learns of another machine's notes when it is compacted or resumed. Sending a message
  never waits for memloft.
- **A change to a `CLAUDE.local.md`** goes with the next sync, but doesn't start one.
- **Opening the Claude app** doesn't sync: starting or resuming a session does.
- **A file you edit yourself** with no session open goes with the next session, or when you run `memloft sync`.

If the memory repo can't be reached, or doesn't answer within 20 seconds, the sync stops. Nothing is lost: what this
machine changed waits, and the next sync finishes the work.

`memloft hooks remove` turns this off on one machine, `memloft hooks install` turns it on, and `memloft hooks status`
says which it is. They change only memloft's own hooks: in `~/.claude/settings.json`, and in `~/.copilot/hooks/memloft.json` for
[Copilot CLI](#github-copilot-cli). `install` adds them for each agent that is on and used on this machine, and
`remove` takes them out for every agent. The hooks run `memloft`, so it has to be on your PATH.

## Syncing by hand

```sh
memloft status     # what is synced, waiting or in conflict; changes nothing
memloft diff       # what a sync would change, line by line; changes no memories
memloft sync       # pull, merge and push everything now
```

- **`status`** lists each project and its folders, and the folders and files that aren't synced and why. It doesn't use
  the network, so it knows the memory repo as of the last `sync` or `diff`.
- **`diff`** looks at the memory repo as it is now.
- **`sync`** gives each side what changed on the other since the last sync.

In a script, use the [exit codes](cli.md#exit-codes): 0 when all is well, 1 on an error, 3 while a conflict waits.

## Projects

Claude Code keeps a project's notes in a folder named after the checkout's path, so every clone has notes of its own.
memloft matches the folders by the checkout's git remote instead. All clones of a project share one set of notes, on one
machine or on several, whether they use HTTPS or SSH. Worktrees share their main checkout's notes already.

`memloft status` lists the folders it leaves out, under "Not synced". The reasons, and what to do about each, are in
[troubleshooting.md](troubleshooting.md#a-project-isnt-synced).

## Notes

**Only notes are synced and backed up:** the `.md` files in a project's `memory` folder, also in folders inside it, at
any depth. These stay on their machine, and `status` names them:

- files of another kind than `.md`, in a folder inside it too;
- links, and names Windows can't have;
- text that is only in `MEMORY.md`, and not in a note;
- a `memory` folder that is a link.

`MEMORY.md` lists the notes directly in the folder, and Claude Code loads it into every session. memloft writes that
list again from each note's own name and description, so what Claude wrote only in such a line is lost. A note in a
folder inside the memory folder gets no line.

### A note that is true on one machine only

Such a note, for example which drive the build runs from, still syncs to every machine. To have Claude say which machine
it means, add this line to your `~/.claude/CLAUDE.md`, which syncs too:

```
When a memory is true on one machine only, start its description with "Only on <hostname>:".
```

## Your instructions

- **`~/.claude/CLAUDE.md`,** your instructions for every project, syncs as one file. If it is a link, as some dotfiles
  tools make it, memloft leaves it alone.
- **Rules** are the `.md` files in `~/.claude/rules` and the folders in it. A rule that is a link, or is in a folder
  that is one, stays as it is.
- **Skills** are the folders in `~/.claude/skills`. Only a skill that is nothing but a `SKILL.md` syncs. One with
  scripts or other files stays on its machine, because its steps could need them, and so does one that is a link.
- **`CLAUDE.local.md`,** your own instructions for one project, syncs between the project's clones. memloft leaves it
  alone where the project has it committed. Where it creates the file, it adds it to the clone's `.git/info/exclude`, so
  that you don't commit it by accident. Deleting the file doesn't last, because `git clean` or a new clone can take it
  away too: it comes back, unless a second version of it from a [conflict](#conflicts) is still there. To be rid of it,
  empty it.

The setting [`sync.instructions`](cli.md#settings) turns the first three off together.

A session that is open in Claude Code sees a skill that arrives, with one exception: if the machine had no `~/.claude/skills` folder
when the session started, restart it.

### If `~/.claude` is deleted

Deleting one note, or your `CLAUDE.md`, deletes it on every machine. Deleting all of `~/.claude` doesn't: the next sync
brings the files back, also if Claude Code has made the folder again and saved new notes by then. A project's notes come
back once memloft knows the project again: start a session in it, or add the folder your clones are in to
[`checkouts.folders`](cli.md#settings).
`~/.claude/settings.json` isn't synced, and memloft's hooks were in it, so run `memloft hooks install` and
`memloft sync`.

To tell the two apart, memloft leaves a file called `.memloft-synced` in `~/.claude`. Leave it there: without it, the
next sync takes the folder for a new one, and files you had deleted since the last sync come back.

## GitHub Copilot CLI

memloft can sync Copilot CLI's files too. If a machine has a `~/.copilot` folder, `memloft init` and `memloft join` ask
you about it, or take the answer from `--agents`. In a script or with `--quiet` they don't ask. Look
for secrets in the files before you say yes, as for [Claude Code's](../README.md#the-first-machine).

To turn it on later, such as on a machine you set up before, change `agents` under `[sync]` in
`~/.memloft/config.toml`. `init` and `join` wrote that line; on a machine set up with memloft 0.1.0, add it:

```toml
[sync]
agents = ["claude-code", "copilot-cli"]
```

Then run `memloft sync`, and `memloft hooks install` so that Copilot CLI's own hooks start memloft too. To turn it off,
take its name out. Each machine has its own setting.

With Copilot CLI on, memloft syncs:

- **`~/.copilot/copilot-instructions.md`,** your instructions for every project;
- **`~/.copilot/instructions`,** the files whose names end in `.instructions.md`, and those in folders in it;
- **`~/.copilot/skills` and `~/.agents/skills`,** by the same rules as your [skills](#your-instructions) for Claude Code.
  Other agents read the second one too.

**Copilot's memories aren't synced.** GitHub keeps them with a repository or in your GitHub account, not on your machine,
and has no way to export them, so memloft can't back them up either.

- **A session of Copilot CLI** syncs when it starts or resumes, and after each turn if a synced file changed. Copilot CLI
  reads its files before that, so memloft tells it which ones the sync changed. It can't show you what memloft has to
  say, such as a new conflict, so memloft asks it to tell you when a session starts. It asks again at
  every start, until you run `memloft sync` or Claude Code has shown it.
- **Each agent has its own files.** Your `CLAUDE.md` isn't copied to Copilot CLI, or the other way round. Only your
  skills can be [shared between agents](multiple-agents.md#sharing-skills), if you turn that on.
- **Only where you use it.** If a machine has no `~/.copilot`, nothing is synced there, and memloft doesn't create it.
- **`sync.instructions = false`** turns all of this off too.
- **memloft leaves a file called `.memloft-synced`** in `~/.copilot` and `~/.agents`, as in
  [`~/.claude`](#if-claude-is-deleted).

## Conflicts

A conflict is a file that changed on two machines since they last synced. It loses nothing, and everything else still
syncs. Claude Code shows each new one once, when a session starts or after a turn. `memloft sync` and `memloft status`
name every one that waits.

**Both machines changed the file.** The version that reached the repo first keeps the name. The other one is next to it,
as `<name>.conflict-<hash>.md`, on every machine. To settle it:

1. Put what you want to keep in the file with the normal name.
2. Delete the `.conflict-` file.
3. Run `memloft sync`, or let the next turn do it. A turn doesn't notice a change to `CLAUDE.local.md`, so run it for that
   one.

**One machine deleted the file and the other changed it.** The changed version is kept. The machine that noticed reports
it as a conflict until you change the file or delete it again.

Or have Claude Code or Copilot CLI settle all of them at once, with [`memloft consolidate`](consolidating.md).

Until it is settled, each agent works with what it finds:

| File | While the conflict waits |
|---|---|
| a note | both versions are next to each other in its folder, and in the project's `MEMORY.md` if it is directly in the memory folder |
| a rule | Claude Code loads both versions, since it loads every `.md` file in the folder |
| `CLAUDE.md`, `CLAUDE.local.md`, a skill | Claude Code uses only the one with the normal name |
| any of Copilot CLI's files | Copilot CLI uses only the one with the normal name |
