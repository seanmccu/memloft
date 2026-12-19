# memloft's command-line interface

This is the interface memloft is built to: its commands, options, output, exit codes and settings. An installed
version may not have all of it yet; `memloft --help` lists what it has. A change to the interface changes this file
in the same pull request. Why memloft works the way it does is in [design.md](design.md).

From 0.1.0 on, renaming or removing anything here, or changing what it means, is a breaking change. Adding a command,
an option, a setting or a JSON field isn't.

Support for another agent isn't one either. memloft leaves an agent's files alone until the user turns that agent on.
From then on, the commands that work on Claude Code's files work on that agent's files too.

## Commands

| Command | What it does | What it changes |
|---|---|---|
| [`memloft init <repo-url>`](#init) | sets up the first machine and the memory repo | this machine, the memory repo |
| [`memloft join <repo-url>`](#join) | adds this machine to an existing memory repo | this machine, the memory repo |
| [`memloft sync`](#sync) | pulls, merges and pushes everything now | this machine, the memory repo |
| [`memloft status`](#status) | shows what is synced, waiting or in conflict | nothing |
| [`memloft diff`](#diff) | shows what a sync would change | nothing |
| [`memloft consolidate`](#consolidate) | has Claude Code consolidate the memories | opens a pull request in the memory repo |
| [`memloft config`](#config) | shows the settings and where each came from | nothing |
| [`memloft hooks install`](#hooks-install) | turns automatic sync on | `~/.claude/settings.json` |
| [`memloft hooks remove`](#hooks-remove) | turns automatic sync off | `~/.claude/settings.json` |
| [`memloft hooks status`](#hooks-status) | says whether automatic sync is on | nothing |
| [`memloft hooks run`](#hooks-run) | what the installed hooks call; not for use by hand | this machine, the memory repo |

`memloft` with no command prints the help, and so does `memloft hooks`.

## Options on every command

| Option | What it does |
|---|---|
| `--config FILE` | reads this settings file instead of `~/.memloft/config.toml` |
| `--quiet` | prints only problems: errors, warnings and conflicts |
| `--version` | prints `memloft <version>` and exits |
| `--help` | prints the help, for memloft or for one command, and exits |

They work before or after the command: `memloft --quiet sync` and `memloft sync --quiet` are the same.

`--config` changes which settings are read, not where memloft keeps its working copy and its record of the last sync:
those stay in `~/.memloft`. If the settings name a different memory repo than the working copy came from, memloft
stops with an error.

## What never happens

No option turns these off:

- **A push to a public repo.** memloft checks before every push, and also refuses when it can't tell whether the repo
  is private.
- **Overwriting a change that isn't synced yet,** on this machine or in the memory repo. A sync replaces a local file
  only if it is unchanged since the last sync, or once its version is saved under another name next to it.
- **Merging a consolidation pull request.** Only the user merges it.
- **Sending anything from `~/.claude` that isn't on the [allowlist](design.md#an-allowlist).** The one other thing
  memloft reads there is the folders recorded in session transcripts, to find each project's checkout. They stay on the
  machine.
- **Sending any other file from a checkout** than `CLAUDE.local.md`, or that one where the project has it committed.
- **Sending a [secret in `settings.json`](design.md#secrets-in-settingsjson),** or printing one. Those values stay on
  the machine.

memloft never stops to ask a question, so it can't hang in a hook or a script. Where it would need an answer, it
changes nothing, says what to do, and exits with 1.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | done |
| 1 | an error: memloft couldn't do what was asked |
| 2 | the command line is wrong: an unknown command or option, or a missing argument |
| 3 | done, but conflicts wait for consolidation |

- `init`, `join`, `sync` and `status` exit with 3 while any conflict waits, including one from an earlier sync.
- `diff` exits with 3 if a sync run now would.
- `consolidate` exits with 0 once its pull request is open, though the conflicts it proposes changes for stay until the
  user merges it and syncs.
- `hooks run` always exits with 0: see [below](#hooks-run).

## Output

Results go to standard output; errors and warnings go to standard error. The text is for people and can change in any
version. Scripts use `--json` or the exit code.

In a terminal, `init`, `join`, `sync`, `status`, `diff` and `consolidate` show what they are doing once they have run for
about a second, such as `memloft: fetching the memory repo... 2s`. It is one line that changes, and it is gone when the
command is done. It goes to standard error, and only when that is a terminal. `--quiet` and `--json` turn it off, and the
hooks never show it.

`--json` is on `status`, `config` and `hooks status`. It prints one JSON object, in UTF-8, and nothing else on standard
output, and `--quiet` doesn't hide it. The exit code is the same as without it. On an error, standard output is empty.

In the JSON, every field listed here is always there, `null` or an empty list when there is nothing to say. A script
should ignore fields it doesn't know. Times are in UTC, such as `2026-12-14T18:30:00Z`.

## The commands

### init

```
memloft init <repo-url> [--no-hooks]
```

Sets up the first machine. The repo has to exist already and be private; it can be empty. memloft:

1. clones it into `~/.memloft`;
2. adds memloft's layout, this machine's memories and the user's `~/.claude/CLAUDE.md` to the repo, and pushes;
3. writes `repo.url` to `~/.memloft/config.toml`, or to the file `--config` names, which can be a new one;
4. runs a first [`sync`](#sync), which sends `settings.json`, the user's rules and skills, and each checkout's
   `CLAUDE.local.md` too, and records what later syncs compare with;
5. installs the hooks, as [`hooks install`](#hooks-install) does, unless given `--no-hooks`. If it can't, the machine
   is still set up: it says what to fix and exits with 1.

This uploads memories, rules, skills and settings, without the [secrets](design.md#secrets-in-settingsjson) in the
settings. To see first which projects memloft finds on this machine, run `memloft status`, which works before `init`.

`<repo-url>` is an HTTPS or SSH URL git can already clone and push to; memloft uses git's own sign-in. It refuses a
URL with a password or token in it, since the URL is saved in the settings and shown by `memloft config`. That includes
an HTTPS URL with only a user name, which can be a token.

When two checkouts of one project hold different versions of a note, the note is a conflict, and the first sync keeps
both versions. A file memloft [doesn't sync](design.md#how-a-sync-compares), such as a link, stays on this machine, with
a warning.

It stops, changing nothing, if this machine is already set up, if the settings name another memory repo, or if the repo
already holds memloft's layout (use `join`). If `init` fails partway, such as when the network drops, running it
again finishes the job. If only the first sync fails, the machine is set up, and `memloft sync` finishes it.

### join

```
memloft join <repo-url> [--no-hooks]
```

Adds another machine. It takes the same steps as `init`, but the repo has to hold memloft's layout already (if not, use
`init`), so it skips the second step. The first [`sync`](#sync) brings the repo's memories to this machine and sends this
machine's to the repo. A note that exists on both sides with different text is a conflict, since there is no earlier
sync to say which is newer.

### sync

```
memloft sync
```

Pulls from the memory repo, merges, writes the result to this machine, and pushes. Each file is compared with how it
was at the last sync:

| Since the last sync | What happens |
|---|---|
| one side changed, added or deleted it | the other side gets the same change |
| both sides made the same change | nothing to do |
| both sides changed it differently | a conflict: both versions are kept, this machine's as `<name>.conflict-<hash>.md` |
| one side deleted it, the other changed it | a conflict: the changed version is kept, until consolidation settles it or it is changed or deleted again |

A note that is [true on one machine only](design.md#notes-that-are-true-on-one-machine) syncs like any other, so its
description has to say which machine it is about.

`~/.claude/CLAUDE.md` syncs the same way, unless `sync.instructions` is `false`. In a conflict, Claude Code follows the
repo's version, since it only loads `CLAUDE.md`: move what is still needed from `CLAUDE.conflict-<hash>.md` into it,
then delete that file.

The user's rules, the `.md` files in `~/.claude/rules` and the folders in it, sync the same way too, with the same
setting. In a conflict, Claude Code loads both versions until one is deleted. A rule that
[is a link or is in one](design.md#rules) stays as it is on both sides, with a warning.

The user's skills sync the same way too, with the same setting: the `SKILL.md` of each folder in
`~/.claude/skills`. A skill that [has other files or is a link](design.md#skills) stays as it is on both sides, with a
warning that names its folder.

Each checkout's `CLAUDE.local.md` syncs the same way too, with the project's other checkouts, except that deleting it
doesn't count: it comes back, since `git clean` or a new clone can take it away. Empty it instead. A file memloft creates
in a checkout is added to its `.git/info/exclude`, so that git doesn't offer to commit it.

`~/.claude/settings.json` merges key by key, and lists in it item by item. A key both sides changed isn't a
conflict: each machine keeps its own value, and `status` lists the key. To take the memory repo's value instead, delete
the key and sync. Values held back as secrets aren't merged: `status` lists their keys too. A checkout's
`.claude/settings.local.json` [isn't synced](design.md#what-is-synced).

A project whose notes Claude Code keeps [in the user's Claude account](design.md#notes-in-the-users-claude-account) is
left alone on both sides, with a warning, until its notes are local again. Its `CLAUDE.local.md` still syncs. `status` and
`diff` give the same warning. It doesn't change the exit code.

It prints each file it moved and in which direction, and names every conflict that waits. Each project's `MEMORY.md` is
[rebuilt from its notes](design.md#memorymd-is-rebuilt-never-merged).

If the memory repo can't be reached, it exits with 1 and the changes wait for the next sync. If another memloft is
syncing on this machine, it waits for that one to finish first. If another machine pushes at the same moment, it merges
with that too and tries again.

### status

```
memloft status [--json]
```

Shows the memory repo, the last sync, each project on this machine, what waits to sync, the conflicts, and the files
memloft [doesn't sync](design.md#how-a-sync-compares), each with the reason. It doesn't use the network: what waits in
the repo is as of the last time memloft fetched it. `memloft diff` looks now.

It works before `init` or `join` too. It then lists the projects it finds, and `repo` is `null`.

```json
{
  "repo": {"url": "git@github.com:you/memories.git", "last_sync": "2026-12-14T18:30:00Z"},
  "machine": "laptop-7",
  "projects": [
    {"key": "github.com/you/app", "folders": ["C--Users-you-git-app"]}
  ],
  "skipped": [
    {"folder": "C--Users-you-old", "reason": "checkout-gone"}
  ],
  "waiting": [
    {"project": "github.com/you/app", "file": "memory/build-steps.md", "change": "changed", "from": "machine"}
  ],
  "conflicts": [
    {"project": "github.com/you/app", "file": "memory/test-setup.md"}
  ],
  "own_values": [
    {"project": null, "file": "~/.claude/settings.json", "key": "permissions.defaultMode"}
  ],
  "held_back": [
    {"project": null, "file": "~/.claude/settings.json", "key": "env"}
  ],
  "left_out": [
    {"project": "github.com/you/app", "file": "memory/shared.md", "reason": "not a regular file"}
  ]
}
```

| Field | What it holds |
|---|---|
| `repo` | the memory repo's `url`, and `last_sync`, the last sync that finished (`null` if none has) |
| `machine` | this machine's name, from `machine.name` |
| `projects` | each project on this machine: its `key` (the git remote's host, owner and name, in lowercase) and its `folders` under `~/.claude/projects`, including one that doesn't exist yet, for a checkout found through `checkouts.folders` |
| `skipped` | each folder there that isn't synced, and the `reason`: `checkout-gone` (its checkout was deleted or moved), `checkout-unknown` (nothing in it says which checkout it belongs to, and the search of `checkouts.folders` didn't find it), `no-remote` (the checkout has no git remote, or only one that means nothing on another machine, such as a local path; it syncs once it has one), `subfolder` (it is inside a checkout, and uses that checkout's memory), `worktree` (it uses the main checkout's memory) or `cloud-memory` (Claude Code keeps its notes in the user's Claude account; the project's `CLAUDE.local.md` still syncs) |
| `waiting` | each file the next sync would move: the `change` (`added`, `changed` or `deleted`) and which side it comes `from` (`machine` or `repo`). A file both sides changed is listed once for each |
| `conflicts` | each file with two versions waiting for consolidation, or kept though one side deleted it, as of the last sync |
| `own_values` | each settings `key` where this machine keeps its own value because both sides changed it; never the value, which could be private |
| `held_back` | each settings `key` whose value stays on this machine because it is or could be a secret: `env` for the whole `env` block, the list's key for an item in a list, such as `permissions.allow`, or the whole setting a secret is in, such as `statusLine`; never the value |
| `left_out` | each file memloft doesn't sync, on this machine or in the memory repo, and the `reason`, in words for people that can change |

In the last five, `project` is the project's key, or `null` for a file in the home folder. `file` is always written with
`/`:

- **In a project,** it is the path inside it: `memory/<note>.md` or `CLAUDE.local.md`.
- **In the home folder,** it is the full place, starting with `~/`: `~/.claude/CLAUDE.md`, `~/.claude/settings.json`,
  `~/.claude/rules/<name>.md` or `~/.claude/skills/<name>/SKILL.md`. In `left_out`, a skill is its folder,
  `~/.claude/skills/<name>`, and `~/.claude/rules` or `~/.claude/skills` is all of them, when that folder is a link.

### diff

```
memloft diff
```

Fetches from the memory repo and shows, line by line, what a sync run now would change on this machine and in the repo,
and which conflicts it would leave. That includes each `MEMORY.md` a sync would rebuild. It changes no memories on
either side. If another memloft is syncing on this machine, it waits for that one to finish first. Like `status`, it
names settings keys but doesn't print their values.

### consolidate

```
memloft consolidate
```

Runs Claude Code on the projects with conflicts or [likely duplicates](design.md#the-semantic-pass). It merges duplicate
notes, fixes stale facts, settles the conflicts, and proposes moving notes that are filed under the wrong project and
rules that apply everywhere into `~/.claude/CLAUDE.md`. If `sync.instructions` is `false`, it leaves `CLAUDE.md` and the
user's rules and skills alone. The result is a pull request in the memory repo, with the reason for each change. Nothing
reaches any machine until the user merges it and the machine syncs.

- It uses model time on the user's Claude account, so it only runs when the user runs it, never from a hook.
- It needs the `claude` command, signed in. Without it, it exits with 1 and says so.
- It opens the pull request with GitHub's `gh` command, signed in. Without that, or if the memory repo is on another
  host, it pushes the branch `memloft/consolidate-<date>-<time>`, names it, and exits with 1.
- It works from what is in the memory repo, so run `memloft sync` first.
- It also asks about a note that this machine flagged because one side deleted it and the other changed it. If Claude
  leaves such a note as it is, it stays and isn't a conflict any more, with or without a pull request, and `consolidate`
  says so. If Claude proposes a change to the note or gives no usable answer, the conflict stays.
- If Claude Code gives no usable answer for one project, that is a warning, and the pull request has the rest. If it
  gives none for any, it exits with 1.
- If Claude Code has no changes to propose, it says so and exits with 0.
- With nothing to consolidate, it says so and exits with 0.
- If an earlier consolidation pull request is still open, it prints the link and exits with 1, without opening another.
  Where it can't see pull requests, a branch of an earlier consolidation that isn't merged stops it the same way.

### config

```
memloft config [--json]
```

Shows every [setting](#settings), its value, and where the value came from. It doesn't change them: edit
`~/.memloft/config.toml`.

```json
{
  "file": "/home/you/.memloft/config.toml",
  "settings": [
    {"key": "repo.url", "value": "git@github.com:you/memories.git", "source": "file"},
    {"key": "sync.instructions", "value": true, "source": "default"}
  ]
}
```

| Field | What it holds |
|---|---|
| `file` | the settings file that was read, or `null` if there is none |
| `settings` | every setting: its `key`, its `value` (`null` if it has none), and its `source`: `default`, `file` or `environment` |

### hooks install

```
memloft hooks install
```

Turns automatic sync on for this machine: adds memloft's hooks to `~/.claude/settings.json` and leaves everything else
in the file alone. Running it again changes nothing. If the file isn't valid JSON, memloft stops and leaves it as it is.

The hooks run `memloft` by name, so it has to be on the PATH. If it isn't, memloft adds them and warns.

memloft's own hooks are never synced, though the rest of `settings.json` is. So turning automatic sync on or off on one
machine doesn't change the others.

### hooks remove

```
memloft hooks remove
```

Turns automatic sync off for this machine: takes memloft's hooks out of `~/.claude/settings.json` and leaves everything
else alone. If there are none, it does nothing and exits with 0. The machine stays joined to the memory repo, and
`memloft sync` still works.

### hooks status

```
memloft hooks status [--json]
```

Says whether memloft's hooks are installed on this machine. It exits with 0 either way.

```json
{
  "agents": [
    {
      "agent": "claude-code",
      "file": "/home/you/.claude/settings.json",
      "installed": false,
      "hooks": [
        {"event": "SessionStart", "installed": true},
        {"event": "Stop", "installed": false}
      ]
    }
  ]
}
```

| Field | What it holds |
|---|---|
| `agents` | one entry for each agent memloft knows. For now that is only Claude Code |
| `agent` | the agent's name: `claude-code` |
| `file` | the agent's settings file that was read |
| `installed` | `true` only if every hook is there; if some are missing, `memloft hooks install` adds them |
| `hooks` | each `event` of the agent that memloft uses, and whether its hook is there |

### hooks run

```
memloft hooks run
```

The command the installed hooks call. Claude Code runs it and passes the event on standard input; it isn't for use by
hand. It is part of the interface because it is written into users' `settings.json`: a new version of memloft has to
keep working with the hooks an older one installed. So without an agent's name, it always means Claude Code, also once
memloft has hooks for other agents.

| Event | When | What it does |
|---|---|---|
| `SessionStart` | a session starts, resumes or was compacted | pulls, and tells Claude what that brought in |
| `Stop` | Claude finishes a turn | pushes, if a synced file in `~/.claude` changed |

A pull and a push are each a whole [`sync`](#sync), so a push also brings in what the repo has. Any other event does
nothing.

- **It always exits with 0,** whatever goes wrong, even when given arguments it doesn't know. Claude Code takes exit
  code 2 from some hooks as an order to block: after `Stop`, it would keep Claude from ending its turn.
- **It answers in Claude Code's JSON format for hooks.** At `SessionStart`, it tells Claude which of the project's
  notes, or of the files in `~/.claude`, its own pull added, changed or deleted. It doesn't name what another session or
  `memloft sync` brought in before. Errors and new conflicts are shown to the user, and the session carries on. A push
  that keeps failing for the same reason is tried after every turn but shown once. At every `SessionStart`, it also
  warns the user of projects whose notes are [in their Claude account](design.md#notes-in-the-users-claude-account).
- **Claude Code stops waiting** for it after 60 seconds. The next sync finishes what was cut off. Running
  `hooks install` again keeps a `timeout` the user changed.
- **It reads the settings file the hooks were installed with.** When `hooks install`, `init` or `join` is given
  `--config FILE`, the installed hooks carry the file's full path.

## Settings

memloft reads settings from three places. A later one wins:

1. the defaults that ship with memloft;
2. `~/.memloft/config.toml`, or the file `--config` names;
3. environment variables.

| Key | Environment variable | Default | What it is |
|---|---|---|---|
| `repo.url` | `MEMLOFT_REPO_URL` | none | the memory repo; `init` and `join` write it |
| `machine.name` | `MEMLOFT_MACHINE_NAME` | the computer's host name | what this machine is called in `status` and in the memory repo's history |
| `checkouts.folders` | `MEMLOFT_CHECKOUTS_FOLDERS` | empty | folders to search for checkouts Claude Code hasn't opened on this machine yet, up to four levels down, so their memories are there when it does |
| `sync.agents` | `MEMLOFT_SYNC_AGENTS` | `claude-code` | the coding agents whose files are synced; `claude-code` is the only one memloft knows. One that isn't in the list is [left alone](#turning-an-agent-off) |
| `sync.instructions` | `MEMLOFT_SYNC_INSTRUCTIONS` | `true` | whether the instructions the user writes for every project are synced: `~/.claude/CLAUDE.md`, the rules in `~/.claude/rules` and the skills in `~/.claude/skills`; `false` if something else, such as a dotfiles tool, already manages them |
| `settings.never_sync` | `MEMLOFT_SETTINGS_NEVER_SYNC` | empty | keys in `~/.claude/settings.json` that stay on this machine, such as `permissions.defaultMode`; a key covers everything under it |

```toml
[repo]
url = "git@github.com:you/memories.git"

[checkouts]
folders = ["~/git", "~/work"]
```

- **Environment variables** are named `MEMLOFT_<TABLE>_<KEY>`. Table names are one word, so each variable names exactly
  one setting. A list is separated the way `PATH` is: `;` on Windows, `:` elsewhere. `true` and `false` are written
  that way. An empty variable counts as not set.
- **Paths** can start with `~`.
- **A key memloft doesn't know,** an agent it doesn't know in `sync.agents`, or a folder in `checkouts.folders` that
  doesn't exist, is a warning, and memloft carries on. A value of the wrong type is an error.
- **The settings file is this machine's own.** It is never synced.

### Turning an agent off

An agent that isn't in `sync.agents` is off on this machine. `agents = []` under `[sync]` in the settings file turns
every one off. The other machines have a setting of their own.

- **Its files stay as they are,** on this machine and in the memory repo. Nothing counts as deleted. `status`, `diff` and
  `consolidate` leave them out too, and with Claude Code off, `status` lists no projects.
- **Once it is on again,** the next sync goes on from the last one. What either side changed or deleted in between
  arrives then, or is a conflict.
- **`hooks install`,** also as a part of `init` and `join`, adds hooks only for agents that are on. For one that is off,
  it says so in a warning.
- **Hooks that are installed already** do nothing while the agent is off. `hooks status` still lists them: in its JSON,
  `installed` only says whether the hooks are there. `hooks remove` takes them out.

## Leaving

There is no command to leave a memory repo. Run `memloft sync` so nothing is left waiting, then `memloft hooks remove`,
then delete `~/.memloft`. Claude Code's own files stay where they are.
