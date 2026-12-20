# Using several coding agents

memloft syncs the files of more than one coding agent: Claude Code, and GitHub Copilot CLI if you turn it on. This page
says how they fit together. In short: **each agent syncs with itself.** Your Claude Code files are the same on every
machine, and so are your Copilot CLI files, but memloft never copies anything from one agent to the other.

## What each agent syncs

| | Claude Code | Copilot CLI |
|---|---|---|
| Name in the settings | `claude-code` | `copilot-cli` |
| On by default | yes | no |
| Your instructions for every project | `~/.claude/CLAUDE.md` | `~/.copilot/copilot-instructions.md` |
| Rules | `~/.claude/rules` | `~/.copilot/instructions` |
| Skills that are only a `SKILL.md` | `~/.claude/skills` | `~/.copilot/skills` and `~/.agents/skills` |
| Memories | each project's notes | not synced: GitHub keeps them, and has no way to export them |
| `CLAUDE.local.md` in a project | yes | no |

The details are in [syncing.md](syncing.md).

## What they share

- **The memory repo.** There is one for all agents, with a [folder for each](design.md#layout).
- **`~/.agents/skills`.** It belongs to no single agent, and other tools read it too. memloft syncs it when Copilot CLI
  is on.
- **The sync.** One sync does every agent that is on, whichever agent's hook started it.
- **Consolidation.** One agent settles the conflicts of all of them. [More below](#which-agent-consolidates).

To have a skill in both agents, put it in both places: Copilot CLI doesn't read `~/.claude/skills`. The two copies then
sync separately, so a change to one doesn't reach the other.

## What is in a project

Copilot CLI reads some of Claude Code's files in a project by itself, such as `CLAUDE.md`, `.claude/rules` and
`.claude/skills`, and both can use what is committed there. memloft has no part in that: git brings those files to every
clone. To share instructions or skills between agents in one project, commit them.

## Choosing the agents

`memloft init` and `memloft join` ask about Copilot CLI if the machine has it. A yes adds it to Claude Code. To sync only
Copilot CLI, name it yourself:

```sh
memloft init <repo-url> --agents copilot-cli
```

On a machine that is set up already, change the list in `~/.memloft/config.toml`, then run `memloft hooks install`:

```toml
[sync]
agents = ["claude-code", "copilot-cli"]
```

- **Each machine has its own list.** One can sync both agents while another syncs only Claude Code.
- **An agent that is off is left alone,** on this machine and in the memory repo. Nothing of it is deleted, and once it
  is on again, its next sync [goes on from the last one](cli.md#turning-an-agent-off).

## When it syncs

Each agent has memloft's hooks in its own settings. A session in either one syncs when it starts, and after a turn if a
synced file changed. They differ in what you are told:

- **Claude Code** shows you errors and new conflicts itself.
- **Copilot CLI** can't show you what a hook says. memloft asks its model to tell you, which it can forget.
  `memloft status` always lists the conflicts.

## Which agent consolidates

[`memloft consolidate`](consolidating.md) asks one agent, about the files of every agent that is on:

| Agents that are on | Which one is asked |
|---|---|
| only one | that one |
| both | Claude Code, or Copilot CLI if the `claude` command isn't installed |

To choose one yourself, set `consolidate.agent`. memloft then never asks another.

**So one agent can read the other's files.** If Claude Code and Copilot CLI are both on, the one that consolidates can
be shown your Claude Code notes and your Copilot CLI instructions, and they go to the company whose model it uses. It
still settles each agent's files on their own, and doesn't merge them.

## Why they aren't merged

Instructions often name one agent's tools or habits, and would mislead the other. Copilot's memories can't be read from
the machine at all. So memloft keeps each agent's files as they are, and leaves it to you what both should know. The
rest of the reasons are in [design.md](design.md#copilot-cli).