# memloft

**Keep what Claude Code remembers: backed up, the same on all your computers, and tidied up when they disagree.**

Claude Code writes notes about you and your projects as you work, such as a correction you gave it or how a project is
built. They are files on one computer. On your laptop, or in a second clone of the same project, Claude starts from
nothing and you correct it again. If the disk dies, the notes are gone.

memloft syncs them through a private git repo of your own:

- **Claude knows the same everywhere.** Every clone of a project, on every machine, shares one set of notes. memloft
  matches clones by their git remote, so it doesn't matter where they are.
- **It runs by itself.** Your agent's own hooks start it when a session starts and after each turn. Nothing keeps
  running in the background.
- **A conflict loses nothing.** When two machines changed the same note, both versions are kept until you settle it.
- **Your agent tidies up, and you decide.** `memloft consolidate` has Claude Code or Copilot CLI settle conflicts and merge duplicates, as a
  pull request. Nothing changes on your machines until you merge it.
- **It is also a backup,** with the full history of every note, in a repo only you can read. memloft refuses a public
  one.
- **GitHub Copilot CLI too,** if you say yes when you set memloft up: it [syncs its instructions and skills](https://github.com/seanmccu/memloft/blob/main/docs/syncing.md#github-copilot-cli),
  but not its memories, which GitHub keeps.
- **One set of skills for all your agents,** if you say yes to that too: memloft [keeps your Claude Code skills the
  same](https://github.com/seanmccu/memloft/blob/main/docs/multiple-agents.md#sharing-skills) as those in
  `~/.agents/skills`, which nearly every other agent reads.
- **Windows, macOS and Linux.**

**What it's not for:** sharing notes with other people, Claude Code's settings or past conversations, and coding agents
other than Claude Code and Copilot CLI.

[Getting started](#getting-started) · [What is synced](#what-is-synced) · [How it works](#how-it-works) ·
[Commands](#commands) · [Settings](#settings) · [Security](#security) · [All the docs](#docs) ·
[What changed](https://github.com/seanmccu/memloft/blob/main/CHANGELOG.md)

## Getting started

You make one private git repo for your notes. Then, on each machine, you install memloft and run one command:
`memloft init` on the first machine, and `memloft join` on every other one. From then on, memloft runs by itself.

**You need,** on every machine:

- **Claude Code, GitHub Copilot CLI, or both,** with their files where they keep them unless you moved them:
  `~/.claude` and `~/.copilot`. (`~` is your home folder, also on Windows: `C:\Users\<you>`.) If you had Claude Code
  keep its memory [in your Claude
  account](https://github.com/seanmccu/memloft/blob/main/docs/troubleshooting.md#claude-code-keeps-your-notes-in-your-claude-account),
  turn that off with `/memory`.
- **git 2.23 or newer.**
- **[uv](https://docs.astral.sh/uv/getting-started/installation/),** which installs memloft, and Python for it if you
  have none that fits (3.12 or newer).

A project needs a git remote, the same one on every machine. Without one, nothing says that two folders are the same
project, and memloft leaves it alone.

### The first machine

1. **Install memloft:**

   ```sh
   uv tool install memloft
   ```

   Check it with `memloft --version`. If the command isn't found, run `uv tool update-shell` and open a new terminal.

2. **Create an empty private repo for your notes,** on GitHub or any other host that serves git over HTTPS. On GitHub,
   use the [New repository](https://github.com/new) page and choose Private. Copy its HTTPS or SSH URL, the one you
   would clone: that is `<repo-url>` below.

   Give nobody else access. If you have installed apps on all of your GitHub repos, they can read this one too:
   [leave it out](#security).

3. **Check that git can reach it without asking you anything.** When memloft runs git, you don't see its questions:

   ```sh
   git ls-remote <repo-url>
   ```

   For an empty repo, this prints nothing. If it asks you to sign in, do that and run it again. If it asks the second
   time too, [set up git's sign-in](https://github.com/seanmccu/memloft/blob/main/docs/troubleshooting.md#git-cant-sign-in) first.

4. **Look for secrets before you upload anything,** such as passwords, API keys and tokens. memloft doesn't look for
   them, and doesn't encrypt what it uploads. What is uploaded once stays in the repo's history, also after you delete
   it.

   - **Your projects:** `memloft status` lists them, each with its folder, and changes nothing. Read through the notes
     in `~/.claude/projects/<folder>/memory`, and the project's `CLAUDE.local.md`, if it has one.
   - **Your instructions for every project:** read through `~/.claude/CLAUDE.md`, and your rules and skills in
     `~/.claude/rules` and `~/.claude/skills`. If you want to sync GitHub Copilot CLI too, read its files as well: the
     table under [What is synced](#what-is-synced) has them. To keep all of these on this machine instead, create the
     file `~/.memloft/config.toml` now, with these two lines. memloft then syncs only the notes, and doesn't ask about
     Copilot CLI, since all it syncs of Copilot CLI are instructions and skills:

     ```toml
     [sync]
     instructions = false
     ```

   Take out any secret you find. The full list of what is uploaded is under [What is synced](#what-is-synced).

5. **Set the machine up:**

   ```sh
   memloft init <repo-url>
   ```

   **If you use Copilot CLI on this machine** (memloft looks for `~/.copilot`), it asks first. Only `y` or `yes` is a
   yes:

   - **`Sync Copilot CLI too?`** A yes syncs its instructions and skills as well. Without Claude Code on this machine,
     the question is `Sync Copilot CLI?`, and a yes syncs Copilot CLI alone.
   - **`Share your skills between them?`** It asks this only when both agents are synced. A yes keeps your skills in
     `~/.claude/skills` the same as those in `~/.agents/skills`, which Copilot CLI and nearly every other agent read.
     Give the same answer on all of your machines. [More about sharing
     skills](https://github.com/seanmccu/memloft/blob/main/docs/multiple-agents.md#sharing-skills).

   With only Claude Code, it asks nothing. To answer in the command instead, add `--agents claude-code,copilot-cli`
   and `--across-agents skills` (or `none`).

   It then uploads this machine's files, saves your answers in `~/.memloft/config.toml`, turns automatic sync on, and
   runs a first sync. It prints how many notes it uploaded, and where it put the hooks that sync automatically.

### Every other machine

1. **Install memloft,** check that git can reach the repo, and look for secrets, as in steps 1, 3 and 4 above. This
   machine's files are uploaded too.
2. **Add the machine:**

   ```sh
   memloft join <repo-url>
   ```

   It asks the same questions as `init`. If your other machines share their skills, it also asks `Share your skills on
   this machine too?`, even with only Claude Code here: without it, this machine wouldn't get them. It brings your
   notes to this machine, sends this machine's notes to the repo, and turns automatic sync on. If a file
   is different on the two machines, both versions are kept, and `join` prints its name as a conflict.
   [How to settle one](https://github.com/seanmccu/memloft/blob/main/docs/syncing.md#conflicts).
3. **Say where your projects are, if this machine is new.** memloft only knows the projects you have used Claude Code in
   on this machine. To get the notes of the others before your first session there, add the folders your clones are in
   to the end of `~/.memloft/config.toml`, below what `join` wrote, and run `memloft sync`:

   ```toml
   [checkouts]
   folders = ["~/git", "~/work"]
   ```

### Check it's working

1. `memloft hooks status` says that automatic sync is on, for each agent you sync.
2. On one machine, start a new Claude Code session in a project and ask Claude to remember something. Once it has
   answered, `memloft status` shows a new time (in UTC) at "Last sync", and "none" under what is waiting.
3. On the other, start a new session in the same project and ask Claude about it.

With Copilot CLI alone, add a line to `~/.copilot/copilot-instructions.md` on one machine and run `memloft sync`. On
the other, run `memloft sync` too, and the line is there.

If something doesn't work, see [troubleshooting.md](https://github.com/seanmccu/memloft/blob/main/docs/troubleshooting.md).

### Turning it off, updating and leaving

- **Turn automatic sync off** on a machine with `memloft hooks remove`, and on again with `memloft hooks install`. With
  it off, `memloft sync` still syncs when you run it. To never turn it on, give `init` or `join` the option
  `--no-hooks`.
- **Update** with `uv tool upgrade memloft`, on every machine.
- **Stop using memloft on a machine:** run `memloft sync`, then `memloft hooks remove`, then delete the folder
  `~/.memloft` and run `uv tool uninstall memloft`. The agents' own files stay on the machine, and your private repo
  stays on its host. The file `.memloft-synced` in `~/.claude`, `~/.copilot` and `~/.agents`, if it is there, can go
  too.

## What is synced

| Synced | Where it is |
|---|---|
| each project's notes, which Claude Code writes | the `.md` files in `~/.claude/projects/<folder>/memory/` and in folders inside it, at any depth |
| your instructions for one project, unless they are committed there | `CLAUDE.local.md` in each checkout |
| your instructions for every project | `~/.claude/CLAUDE.md` |
| your rules | the `.md` files in `~/.claude/rules` |
| your skills that are only a `SKILL.md` | `~/.claude/skills/<name>/SKILL.md` |
| **with Copilot CLI turned on:** your instructions for it | `~/.copilot/copilot-instructions.md`, and the `.instructions.md` files in `~/.copilot/instructions` |
| **with Copilot CLI turned on:** its skills that are only a `SKILL.md` | `~/.copilot/skills/<name>/SKILL.md` and `~/.agents/skills/<name>/SKILL.md` |
| **with skills shared between agents:** the same skills in both places | `~/.claude/skills/<name>/SKILL.md` and `~/.agents/skills/<name>/SKILL.md` |

| Never synced | Why |
|---|---|
| Claude Code's settings: `settings.json`, `settings.local.json` | they can hold secrets, and hooks that would run on every machine |
| Copilot's memories | GitHub keeps them, not your machine, and has no way to export them |
| Copilot CLI's settings: `settings.json`, `providers.json` and others | they can hold secrets, such as API keys |
| sign-ins and credentials | they are secrets |
| transcripts of your conversations | they aren't memories |
| what is committed in a project | git brings it to every clone already |
| skills with scripts or other files | scripts would reach every machine without anybody looking at them |
| anything else in `~/.claude`, `~/.copilot` or `~/.agents` | memloft only takes what is on its list, so a file a later version adds stays where it is |

`memloft status` names the projects and files it leaves out, and why. The details are in
[syncing.md](https://github.com/seanmccu/memloft/blob/main/docs/syncing.md).

## How it works

1. **Your agents' hooks run it,** commands that Claude Code and Copilot CLI start at certain moments. When a session
   starts, is resumed or was compacted, memloft syncs, and tells the agent which files are new. After each turn, it
   syncs if one of your files changed. Then it exits. Sending a message never waits for memloft, and a sync that fails
   never stops a session: you see why, and the next one tries again.
2. **It compares each file three ways:** this machine's, the repo's, and how both were at the last sync. If one side
   changed, the other gets the change. If both did, it keeps both versions and tells you. No model is involved.
3. **It checks before every push that the repo is private,** by asking for it as a stranger would.
4. **It rebuilds each project's `MEMORY.md`,** the index Claude Code loads, from the notes, so the index
   never conflicts.
5. **Now and then, you run `memloft consolidate`.** Claude Code or Copilot CLI reads the conflicts and the notes that look alike, and
   memloft opens a pull request with what it proposes and why. You review it like any other. When to run it and what to
   look for: [consolidating.md](https://github.com/seanmccu/memloft/blob/main/docs/consolidating.md).

Why it's built this way: [design.md](https://github.com/seanmccu/memloft/blob/main/docs/design.md).

## Commands

```sh
memloft init <repo-url>     # set up the first machine
memloft join <repo-url>     # add another one
memloft status              # what is synced, waiting or in conflict; changes nothing
memloft diff                # what a sync would change, line by line; changes no memories
memloft sync                # sync now
memloft consolidate         # have your agent settle conflicts and duplicates, as a pull request
memloft config              # the settings, and where each one came from
memloft hooks install       # turn automatic sync on; also: remove, status
```

Add `--verbose` to see what a command does as it happens. Every run also leaves a log in `~/.memloft/logs`, without the
text of your notes, and a command that fails says where its log is.

Every command and option, exit codes and `--json`: [cli.md](https://github.com/seanmccu/memloft/blob/main/docs/cli.md).

## Settings

Each machine has its own settings, in `~/.memloft/config.toml`. They are never synced. `init` and `join` write the
repo's URL there, and your answers about agents, so that a later version of memloft with other defaults doesn't change
what the machine syncs. With only Claude Code, the file looks like this afterwards:

```toml
[repo]
url = "git@github.com:you/memories.git"

[sync]
across_agents = []
agents = ["claude-code"]
```

**To change a setting, edit its line.** Add a line only if the setting isn't in the file yet, under its table, such as
`[sync]`. A table can be in the file only once, and a setting only once in its table: memloft stops with an error
otherwise. `memloft config` shows every setting and where its value came from.

```toml
[checkouts]
folders = ["~/git", "~/work"]    # where to look for projects you haven't used Claude Code in here yet

[sync]
instructions = false             # leave CLAUDE.md, rules and skills alone, if a dotfiles tool manages them
```

- **To turn Copilot CLI on later,** change `agents` to `["claude-code", "copilot-cli"]`, then run `memloft sync` and
  `memloft hooks install`.
- **To [share your skills](https://github.com/seanmccu/memloft/blob/main/docs/multiple-agents.md#sharing-skills)
  between agents later,** change `across_agents` to `["skills"]` and run `memloft sync`. Do it on every machine.
- **On a machine set up with memloft 0.1.0,** neither line is there yet: add them under `[sync]`.

How agents work together: [multiple-agents.md](https://github.com/seanmccu/memloft/blob/main/docs/multiple-agents.md).
Every setting: [cli.md](https://github.com/seanmccu/memloft/blob/main/docs/cli.md#settings).

## Security

- **Don't keep secrets in your notes.** memloft uploads everything under [What is synced](#what-is-synced) without
  checking it for secrets and without encrypting it. Your git host can read it. If a secret got in, change it, and
  [start the repo over](https://github.com/seanmccu/memloft/blob/main/docs/troubleshooting.md#starting-the-memory-repo-over).
- **Give nobody else access to the repo.** Who can read it can read your notes. Who can write to it can change the
  notes, instructions and skills your agents follow on all your machines.
- **Keep apps out of it.** An app installed on all of your repos, such as a CI service or a coding agent, can read this
  one too. On GitHub, open Settings, Applications, then Configure next to each app, choose "Only select repositories",
  and leave this repo out.
- **memloft doesn't upload to a public repo,** or to one it can't tell is private. It only checks that a stranger can't
  read it, so it would accept a repo that everyone in your company can read.
- **Consolidating sends your notes to the model of the agent it asks,** Claude Code or Copilot CLI, through your own
  account, as using that agent does.

What memloft never does: [cli.md](https://github.com/seanmccu/memloft/blob/main/docs/cli.md#what-never-happens).
To report a vulnerability: [SECURITY.md](https://github.com/seanmccu/memloft/blob/main/SECURITY.md).

## Docs

| Page | What's in it |
|---|---|
| [syncing.md](https://github.com/seanmccu/memloft/blob/main/docs/syncing.md) | what is synced in detail, conflicts, when it syncs, notes that are true on one machine only |
| [multiple-agents.md](https://github.com/seanmccu/memloft/blob/main/docs/multiple-agents.md) | using Claude Code and Copilot CLI: what each syncs, what they share, which one consolidates |
| [consolidating.md](https://github.com/seanmccu/memloft/blob/main/docs/consolidating.md) | when to run `memloft consolidate`, and how to review its pull request |
| [troubleshooting.md](https://github.com/seanmccu/memloft/blob/main/docs/troubleshooting.md) | nothing syncs, conflicts, a machine that was away a long time, a lost note, starting over |
| [cli.md](https://github.com/seanmccu/memloft/blob/main/docs/cli.md) | every command, option and setting, exit codes, `--json` |
| [design.md](https://github.com/seanmccu/memloft/blob/main/docs/design.md) | why it works this way, and how Claude Code behaves |
| [CONTRIBUTING.md](https://github.com/seanmccu/memloft/blob/main/CONTRIBUTING.md) | questions, bug reports, and work on memloft |

memloft is under the [MIT license](https://github.com/seanmccu/memloft/blob/main/LICENSE). It isn't made by Anthropic.
