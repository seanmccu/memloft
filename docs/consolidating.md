# Consolidating

A sync never decides what a note means. A note two machines changed is kept twice, and notes that say the same thing
pile up. `memloft consolidate` has a coding agent settle those, and opens a pull request in your memory repo with what it
proposes. Nothing reaches a machine until you merge it and that machine syncs.

It proposes to:

- settle conflicts, also in your `CLAUDE.md`, rules and skills, and in [Copilot CLI's
  files](syncing.md#github-copilot-cli) if that is on. A skill that your agents
  [share](multiple-agents.md#sharing-skills) is settled once, for all of them;
- merge notes that say the same thing, and correct facts that are out of date;
- move a note to the project it is about;
- move a rule that is true in every project to your `~/.claude/CLAUDE.md`.

It only looks at a project that has a conflict or notes that look like duplicates. So a fact that is out of date, or a
note in the wrong project, doesn't make it ask about that project: correct or move that one yourself, or ask your
agent to.

## When to run it

It never runs by itself. Run it when:

- memloft reports a conflict that you don't want to settle [by hand](syncing.md#conflicts);
- you have used your agent on several machines for a few weeks, since duplicates cause no warning.

It uses your account with the agent it asks, with one question for each project, and for each group of your own files
such as your skills, that has something to settle. Copilot CLI may be asked a question up to three times. If nothing
has something to settle, it asks nothing.

## Before you run it

- **Run `memloft sync` on the machines you use,** so that it works from their latest notes.
- **The agent's command** has to be installed and signed in: `claude`, or `copilot` if memloft asks [Copilot
  CLI](#which-agent-it-asks).
- **GitHub's `gh` command** has to be installed and signed in to open the pull request. Without it, or with a memory
  repo on another host, memloft pushes a branch, names it, and exits with 1. Open the pull request yourself.

```sh
memloft consolidate
```

It can take several minutes. You can go on working: it uses a copy of its own.

## Which agent it asks

One whose files memloft syncs on this machine, and whose command is installed. If that is both of them, it is Claude
Code. So if you only use Copilot CLI, there is nothing to set. If neither command is installed, it says so
and changes nothing. When it has something to ask, the first line it prints names the agent. To choose one yourself,
put this in `~/.memloft/config.toml`. It doesn't have to be an agent whose files memloft syncs:

```toml
[consolidate]
agent = "copilot-cli"
```

With Copilot CLI:

- **The question stays in its sessions on this machine,** under the name "memloft consolidate", and it holds your notes.
  memloft tells it not to copy that session to your GitHub account. Claude Code keeps no session of it.
- **It uses the model you have set in Copilot CLI,** and the answer depends on it. Copilot CLI can't be made to answer in
  the form memloft needs, so memloft asks up to three times, and changes nothing if no answer can be used.
- **Your own MCP servers start,** as in any session, but the model can't use them.

## Reviewing the pull request

The pull request lists every file it adds, changes or deletes, with the reason. Compare each with the diff:

- **A deleted note:** is everything you need from it in the note it was merged into?
- **A settled conflict:** did it keep what is true now? The agent can't know which machine was right, only what the two
  versions say.
- **A corrected fact:** is the correction true? The agent sees your notes, not your project.
- **A change to `CLAUDE.md`:** does it hold in every project? The whole file is loaded into every session, so keep it
  short.
- **A note about one machine:** does its description still say which one?

Then:

- **To leave out one change,** undo it on the pull request's branch, for example by editing the file on GitHub, and
  merge the rest.
- **To take all of it,** merge the pull request. Each machine gets the result at its next sync.
- **To take none of it,** close the pull request. Conflicts stay as they are, and the next run asks about them again.
  One is settled either way: a note that one machine deleted and another changed, if the agent left it as it is. It stays,
  and `consolidate` said so.

Merge or close it before you run `memloft consolidate` again: it doesn't start a second one while one is open. Without
`gh`, it can't see pull requests, so delete the branch as well.

Do it soon. If you change one of the same files on a machine in the meantime, that can become a conflict of its own.

What the agent is asked, and what it can and can't do, is in [design.md](design.md#the-semantic-pass).
