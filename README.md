# memloft

**Keep what Claude Code remembers: backed up, the same on all your computers, and tidied up when they disagree.**

Claude Code writes notes about you and your projects as you work, such as a correction you gave it or how a project is
built. They are files on one computer. On your laptop, or in a second clone of the same project, Claude starts from
nothing and you correct it again. If the disk dies, the notes are gone.

memloft syncs them through a private git repo of your own:

- **Claude knows the same everywhere.** Every clone of a project, on every machine, shares one set of notes. memloft
  matches clones by their git remote, so it doesn't matter where they are.
- **It runs by itself.** Claude Code's own hooks start it when a session starts and after each turn. Nothing keeps
  running in the background.
- **A conflict loses nothing.** When two machines changed the same note, both versions are kept until you settle it.
- **Claude Code tidies up, and you decide.** `memloft consolidate` has it settle conflicts and merge duplicates, as a
  pull request. Nothing changes on your machines until you merge it.
- **It is also a backup,** with the full history of every note, in a repo only you can read. memloft refuses a public
  one.
- **Windows, macOS and Linux.**

**What it's not for:** sharing notes with other people, Claude Code's settings or past conversations, and coding agents
other than Claude Code. If you need one of those, look at the [other tools](#other-tools).

**Status:** being built, not released yet. The first release will be 0.1.0.

[Getting started](#getting-started) · [What is synced](#what-is-synced) · [How it works](#how-it-works) ·
[Commands](#commands) · [Settings](#settings) · [Security](#security) · [Other tools](#other-tools) ·
[All the docs](#docs)

## Getting started

**You need,** on every machine:

- **Claude Code,** with its files in `~/.claude`, where they are unless you moved them. (`~` is your home folder, also
  on Windows: `C:\Users\<you>`.) If you had it keep its memory [in your Claude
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

   **Until 0.1.0 is released,** PyPI only holds the name. Install it from this repo instead:
   `uv tool install git+https://github.com/seanmccu/memloft`

   If the `memloft` command isn't found afterwards, run `uv tool update-shell` and open a new terminal.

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
     `~/.claude/rules` and `~/.claude/skills`. To keep all three on this machine instead, create the file
     `~/.memloft/config.toml` now, with these two lines:

     ```toml
     [sync]
     instructions = false
     ```

   Take out any secret you find. The full list of what is uploaded is under [What is synced](#what-is-synced).

5. **Set the machine up:**

   ```sh
   memloft init <repo-url>
   ```

   This uploads the files, turns automatic sync on, and runs a first sync.

### Every other machine

1. **Install memloft,** check that git can reach the repo, and look for secrets, as in steps 1, 3 and 4 above. This
   machine's files are uploaded too.
2. **Add the machine:**

   ```sh
   memloft join <repo-url>
   ```

   It brings your notes to this machine, sends this machine's notes to the repo, and turns automatic sync on. If a file
   is different on the two machines, both versions are kept, and `join` prints its name as a conflict.
   [How to settle one](https://github.com/seanmccu/memloft/blob/main/docs/syncing.md#conflicts).
3. **Say where your projects are, if this machine is new.** memloft only knows the projects you have used Claude Code in
   on this machine. To get the notes of the others before your first session there, add the folders your clones are in
   to `~/.memloft/config.toml`, below what `join` wrote, and run `memloft sync`:

   ```toml
   [checkouts]
   folders = ["~/git", "~/work"]
   ```

### Check it's working

1. `memloft hooks status` says that automatic sync is on.
2. On one machine, start a new Claude Code session in a project and ask Claude to remember something. Once it has
   answered, `memloft status` shows a new time (in UTC) at "Last sync", and "none" under what is waiting.
3. On the other, start a new session in the same project and ask Claude about it.

If something doesn't work, see [troubleshooting.md](https://github.com/seanmccu/memloft/blob/main/docs/troubleshooting.md).

### Turning it off, updating and leaving

- **Turn automatic sync off** on a machine with `memloft hooks remove`, and on again with `memloft hooks install`. With
  it off, `memloft sync` still syncs when you run it. To never turn it on, give `init` or `join` the option
  `--no-hooks`.
- **Update** with `uv tool upgrade memloft`, on every machine.
- **Stop using memloft on a machine:** run `memloft sync`, then `memloft hooks remove`, then delete the folder
  `~/.memloft` and run `uv tool uninstall memloft`. Claude Code's own files stay on the machine, and your private repo
  stays on its host.

## What is synced

| Synced | Where it is |
|---|---|
| each project's notes, which Claude Code writes | `~/.claude/projects/<folder>/memory/*.md` |
| your instructions for one project, unless they are committed there | `CLAUDE.local.md` in each checkout |
| your instructions for every project | `~/.claude/CLAUDE.md` |
| your rules | the `.md` files in `~/.claude/rules` |
| your skills that are only a `SKILL.md` | `~/.claude/skills/<name>/SKILL.md` |

| Never synced | Why |
|---|---|
| Claude Code's settings: `settings.json`, `settings.local.json` | they can hold secrets, and hooks that would run on every machine |
| sign-ins and credentials | they are secrets |
| transcripts of your conversations | they aren't memories |
| what is committed in a project | git brings it to every clone already |
| skills with scripts or other files | scripts would reach every machine without anybody looking at them |
| anything else in `~/.claude` | memloft only takes what is on its list, so a file a later Claude Code adds stays where it is |

`memloft status` names the projects and files it leaves out, and why. The details are in
[syncing.md](https://github.com/seanmccu/memloft/blob/main/docs/syncing.md).

## How it works

1. **Claude Code's hooks run it,** commands that Claude Code starts at certain moments. When a session starts, is
   resumed or was compacted, memloft syncs, and tells Claude which notes are new. After each turn, it syncs if one of
   your files changed. Then it exits. Sending a message never waits for memloft, and a sync that fails never stops a
   session: you see why, and the next one tries again.
2. **It compares each file three ways:** this machine's, the repo's, and how both were at the last sync. If one side
   changed, the other gets the change. If both did, it keeps both versions and tells you. No model is involved.
3. **It checks before every push that the repo is private,** by asking for it as a stranger would.
4. **It rebuilds each project's `MEMORY.md`,** the index Claude Code loads, from the notes, so the index
   never conflicts.
5. **Now and then, you run `memloft consolidate`.** Claude Code reads the conflicts and the notes that look alike, and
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
memloft consolidate         # have Claude Code settle conflicts and duplicates, as a pull request
memloft config              # the settings, and where each one came from
memloft hooks install       # turn automatic sync on; also: remove, status
```

Every command and option, exit codes and `--json`: [cli.md](https://github.com/seanmccu/memloft/blob/main/docs/cli.md).

## Settings

`init` and `join` write the one setting memloft needs, the repo's URL. Yours go in the same file,
`~/.memloft/config.toml`, which each machine has for itself:

```toml
[checkouts]
folders = ["~/git", "~/work"]    # where to look for projects you haven't used Claude Code in here yet

[sync]
instructions = false             # leave CLAUDE.md, rules and skills alone, if a dotfiles tool manages them
```

Every setting: [cli.md](https://github.com/seanmccu/memloft/blob/main/docs/cli.md#settings).

## Security

- **Don't keep secrets in your notes.** memloft uploads notes, `CLAUDE.md`, rules, skills and `CLAUDE.local.md` without
  checking them for secrets and without encrypting them. Your git host can read them. If a secret got in, change it, and
  [start the repo over](https://github.com/seanmccu/memloft/blob/main/docs/troubleshooting.md#starting-the-memory-repo-over).
- **Give nobody else access to the repo.** Who can read it can read your notes. Who can write to it can change the
  notes, rules and skills Claude follows on all your machines.
- **Keep apps out of it.** An app installed on all of your repos, such as a CI service or a coding agent, can read this
  one too. On GitHub, open Settings, Applications, then Configure next to each app, choose "Only select repositories",
  and leave this repo out.
- **memloft refuses a public repo,** and one it can't tell is private. It only checks that a stranger can't read it, so
  it would accept a repo that everyone in your company can read.
- **Consolidating sends your notes to Claude,** through your own Claude Code, as using Claude Code does.

What memloft never does: [cli.md](https://github.com/seanmccu/memloft/blob/main/docs/cli.md#what-never-happens).
To report a vulnerability: [SECURITY.md](https://github.com/seanmccu/memloft/blob/main/SECURITY.md).

## Other tools

Other tools sync Claude Code's files too, and one of them may suit you better. This is from their docs in December 2026.
We haven't tried them.

| Tool | Choose it if you want | How it differs from memloft |
|---|---|---|
| A dotfiles tool, such as [chezmoi](https://www.chezmoi.io) | one tool for all your settings files | made for files you edit yourself; it doesn't match a project's notes between machines. Works next to memloft: [turn off](#settings) what it manages |
| [claude-brain](https://github.com/toroleapinc/claude-brain) | settings, subagents and MCP servers synced too, or encryption | Claude merges notes and `CLAUDE.md` during the sync, without a pull request. On Windows, only in WSL |
| [claude-code-sync](https://github.com/Cha1000000/claude-code-sync) | to continue a conversation on another machine | syncs transcripts, settings and MCP servers too, and encrypts the secret files you name. You say where each project is on each machine |
| [claude-memsync](https://github.com/MarimerLLC/claude-utils) | only project notes, synced within seconds by a background service | matches projects by git remote too. Doesn't sync `CLAUDE.md`, rules or skills |
| [claude-sync](https://github.com/baptisterajaut/claude-sync) | to sync through your own server over SSH, without git | syncs `CLAUDE.md`, settings, skills and subagents, and not project notes. Claude helps you settle conflicts |

## Docs

| Page | What's in it |
|---|---|
| [syncing.md](https://github.com/seanmccu/memloft/blob/main/docs/syncing.md) | what is synced in detail, conflicts, when it syncs, notes that are true on one machine only |
| [consolidating.md](https://github.com/seanmccu/memloft/blob/main/docs/consolidating.md) | when to run `memloft consolidate`, and how to review its pull request |
| [troubleshooting.md](https://github.com/seanmccu/memloft/blob/main/docs/troubleshooting.md) | nothing syncs, conflicts, a machine that was away a long time, a lost note, starting over |
| [cli.md](https://github.com/seanmccu/memloft/blob/main/docs/cli.md) | every command, option and setting, exit codes, `--json` |
| [design.md](https://github.com/seanmccu/memloft/blob/main/docs/design.md) | why it works this way, and how Claude Code behaves |
| [CONTRIBUTING.md](https://github.com/seanmccu/memloft/blob/main/CONTRIBUTING.md) | questions, bug reports, and work on memloft |

memloft is under the [MIT license](https://github.com/seanmccu/memloft/blob/main/LICENSE). It isn't made by Anthropic.
