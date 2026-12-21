# Using several coding agents

memloft syncs the files of more than one coding agent: Claude Code, and GitHub Copilot CLI if you turn it on. This page
says how they fit together. In short: **each agent syncs with itself.** Your Claude Code files are the same on every
machine, and so are your Copilot CLI files. Between agents, memloft copies only your skills, and only if you [turn that
on](#sharing-skills).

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

- **The memory repo.** There is one for all agents, with a [folder for each](design.md#layout), and a `shared/` folder
  for `~/.agents/skills` and for which machines share their skills.
- **`~/.agents/skills`.** It belongs to no single agent, and other tools read it too. memloft syncs it when Copilot CLI
  is on, or when you share your skills.
- **The sync.** One sync does every agent that is on, whichever agent's hook started it.
- **Consolidation.** One agent settles the conflicts of all of them. [More below](#which-agent-consolidates).

## Sharing skills

Nearly every coding agent reads your skills from `~/.agents/skills`. Claude Code reads only `~/.claude/skills`. memloft can
keep the two the same, so that you write a skill once.

If you sync Claude Code and Copilot CLI, `memloft init` and `memloft join` ask whether to share your skills. `join` also
asks if another of your machines shares them already. For another
agent, such as Codex or Cursor, add `--across-agents skills` to the command. On a machine that is set up already, change
`across_agents` under `[sync]` in `~/.memloft/config.toml`, then run `memloft sync`. `init` and `join` wrote that line;
on a machine set up with memloft 0.1.0, add it:

```toml
[sync]
across_agents = ["skills"]
```

**Do it on each of your machines.** You change nothing in the agents' own settings. From then on:

- **Both folders have the same skills, on every machine that shares.** Add, change or delete a skill in either one, and
  the next sync does the same in the other.
- **Nothing is overwritten at the start.** The skills in both folders are put together. If two have the same name and
  differ, that is a [conflict](syncing.md#conflicts), and both versions stay until you settle it.
- **Only skills that are nothing but a `SKILL.md`** are shared, as with syncing.
- **Agents that memloft doesn't sync see them too,** such as Codex, Cursor and Gemini CLI, since they read
  `~/.agents/skills`. Some, such as Cursor and opencode, read `~/.claude/skills` as well, and find each skill twice.
- **A skill can do more in Claude Code.** It can run commands while it loads, and use tools without asking if it has
  `allowed-tools`. Look through the skills you have from others in `~/.agents/skills` before you turn this on.

**What is shared.** `skills` is `~/.agents/skills` and `~/.claude/skills`, and stays that, also once memloft syncs more
agents. A later agent with a skills folder of its own would get a value of its own, which you turn on.

**Skills for one agent.** What is in `~/.copilot/skills` stays Copilot CLI's own. To share such a skill, move it to
`~/.agents/skills`. There is no such place for Claude Code: all that is in `~/.claude/skills` is shared.

**Turn it on everywhere at about the same time.** A machine that doesn't share goes on with the skills as they were, and
`memloft status` warns you there. Once it shares too, its skills are added to the others: one that you deleted elsewhere
in the meantime comes back, and one that you changed is a conflict. Update memloft on every machine first: an older one
doesn't know the setting. The same happens if you turn sharing off again.

**Nothing else is shared.** Your `CLAUDE.md`, `copilot-instructions.md`, rules and memories stay with their agent.
[Why](#why-they-arent-merged).

## What is in a project

Copilot CLI reads some of Claude Code's files in a project by itself, such as `CLAUDE.md`, `.claude/rules` and
`.claude/skills`, and both can use what is committed there. memloft has no part in that: git brings those files to every
clone. To share instructions or skills between agents in one project, commit them.

## Choosing the agents

`memloft init` and `memloft join` ask about Copilot CLI if the machine has it. A yes adds it to Claude Code, or, on a
machine without a `~/.claude` folder, syncs Copilot CLI alone. To sync only Copilot CLI on a machine that has both, name
it yourself:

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

To choose one yourself, set `consolidate.agent`. memloft then never asks another. It doesn't have to be one that
memloft syncs.

**So one agent can read the other's files.** If Claude Code and Copilot CLI are both on, the one that consolidates can
be shown your Claude Code notes and your Copilot CLI instructions, and they go to the company whose model it uses. It
still settles each agent's files on their own, and doesn't merge them. Skills that you share are settled once.

## Why they aren't merged

Instructions often name one agent's tools or habits, and would mislead the other. Rules have a format of their own in
each agent. Claude Code's notes would go to the company behind the other agent's model, and Copilot's memories can't be
read from the machine at all. So memloft keeps these files as they are, and leaves it to you what both should know. The
rest of the reasons are in [design.md](design.md#sharing-skills-between-agents).
