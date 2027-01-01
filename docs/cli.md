# memloft's command-line interface

This is memloft's interface: its commands, options, output, exit codes and settings. A change to it changes this file in
the same pull request. Why memloft works the way it does is in [design.md](design.md).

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
| [`memloft consolidate`](#consolidate) | has Claude Code or Copilot CLI consolidate the memories | opens a pull request in the memory repo |
| [`memloft config`](#config) | shows the settings and where each came from | nothing |
| [`memloft hooks install`](#hooks-install) | turns automatic sync on | each agent's hooks: `~/.claude/settings.json`, `~/.copilot/hooks/memloft.json` |
| [`memloft hooks remove`](#hooks-remove) | turns automatic sync off | each agent's hooks: `~/.claude/settings.json`, `~/.copilot/hooks/memloft.json` |
| [`memloft hooks status`](#hooks-status) | says whether automatic sync is on | nothing |
| [`memloft hooks run`](#hooks-run) | what the installed hooks call; not for use by hand | this machine, the memory repo |

`memloft` with no command prints the help, and so does `memloft hooks`.

## Options on every command

| Option | What it does |
|---|---|
| `--config FILE` | reads this settings file instead of `~/.memloft/config.toml` |
| `--quiet` | prints only problems: errors, warnings and conflicts |
| `--verbose` | shows what memloft does as it happens: the lines of [its log](#the-log), on standard error |
| `--version` | prints `memloft <version>` and exits |
| `--help` | prints the help, for memloft or for one command, and exits |

They work before or after the command: `memloft --quiet sync` and `memloft sync --quiet` are the same. An option can't be
shortened: `--quie` is an error.

`--config` changes which settings are read, not where memloft keeps its working copy, its record of the last sync and
its logs: those stay in `~/.memloft`. If the settings name a different memory repo than the working copy came from, memloft
stops with an error.

memloft looks for Claude Code's files only in `~/.claude`. If the environment variable `CLAUDE_CONFIG_DIR` names another
folder, every command but `hooks run` warns that it isn't looked at. The same goes for Copilot CLI, `~/.copilot` and
`COPILOT_HOME`, if Copilot CLI is on.

## What never happens

No option turns these off:

- **A push to a public repo.** memloft checks before every push, and also refuses when it can't tell whether the repo
  is private.
- **Overwriting a change that isn't synced yet,** on this machine or in the memory repo. A sync replaces a local file
  only if it is unchanged since the last sync, or once its version is saved under another name next to it.
- **Merging a consolidation pull request.** Only the user merges it.
- **Sending anything from `~/.claude` that isn't on the [allowlist](design.md#an-allowlist).** memloft reads three other
  things there, which stay on the machine: the folders recorded in session transcripts, to find each project's checkout,
  Claude Code's records of notes it moved to the user's account, and `settings.json`, for memloft's own hooks.
- **Sending any other file from a checkout** than `CLAUDE.local.md`, or that one where the project has it committed.
- **Sending anything from `~/.copilot` or `~/.agents` that isn't on their [allowlists](design.md#copilot-cli).**
- **Sending Claude Code's settings,** [wherever they are](design.md#settings-files): `settings.json` or
  `settings.local.json`.

memloft never stops to ask a question in a hook or a script, so it can't hang there. Only `init` and `join` ask, about
[the agents](#which-agents), and only when somebody is at a terminal, without `--quiet`, and when the options don't
answer it already. Every question has an option that answers it either way. Anywhere else that it would need an
answer, it changes nothing, says what to do, and exits with 1.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | done |
| 1 | an error: memloft couldn't do what was asked |
| 2 | the command line is wrong: an unknown command or option, a value an option doesn't take, or a missing argument |
| 3 | done, but conflicts wait for consolidation |
| 130 | stopped with Ctrl-C. Nothing is lost: the next sync finishes what this one began |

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
command is done. It goes to standard error, and only when that is a terminal. `--quiet`, `--json` and `--verbose` turn it
off, and the hooks never show it.

`--json` is on `status`, `config` and `hooks status`. It prints one JSON object, in UTF-8, and nothing else on standard
output, and `--quiet` doesn't hide it. The exit code is the same as without it. On an error, standard output is empty.

In the JSON, every field listed here is always there, `null` or an empty list when there is nothing to say. A script
should ignore fields it doesn't know. Times are in UTC, such as `2026-12-14T18:30:00Z`.

### The log

Every command, and every run of a hook, writes a log to `~/.memloft/logs/<date>-<time>-<command>-<process ID>.log`, such
as `20261214-183000-sync-4242.log`. A hook's is named `hooks-run`. A command that exits with 1 ends with where its log is,
on standard error: `memloft: the log is ...`. If the log can't be written, a command warns and carries on.

- **What is in it:** the command and memloft's version, each program memloft ran, with its arguments, its exit code and how
  long it took, the web request that asks whether the memory repo is private, each file a sync changed, what was printed,
  and where an error nobody expected came from. So it names folders, projects and notes, and the memory repo.
- **What never is:** the text of a note or of any other file memloft syncs, a password or token, and what a program was
  given, in its environment too, or printed. What `diff` and `config` print isn't in it, and neither are an agent's own
  words when `consolidate` fails. The error of a git or gh command that failed is.
- **How many are kept:** the newest 10 of each command, and 2000 of the hooks, which run after every turn. The times are
  the computer's.

`--verbose` shows the log's lines on standard error as they happen. The environment variable `MEMLOFT_DEBUG=1` does the
same where no option can be given, as in a hook. The format of the log can change in any version.

## The commands

### init

```
memloft init <repo-url> [--agents NAMES] [--across-agents WHAT] [--no-hooks]
```

Sets up the first machine. The repo has to exist already and be private; it can be empty. memloft:

1. clones it into `~/.memloft`;
2. adds memloft's layout to the repo and pushes, with this machine's memories and the user's `~/.claude/CLAUDE.md` if
   Claude Code is on (`CLAUDE.md` only while `sync.instructions` is `true`);
3. writes `repo.url`, `sync.agents` and `sync.across_agents` to `~/.memloft/config.toml`, or to the file `--config`
   names, which can be a new one. The last two are [what you choose about agents](#which-agents), or else the
   defaults, so that a later version with other defaults doesn't change what this machine syncs. A setting the file
   or an environment variable has already stays where it is;
4. installs the hooks, as [`hooks install`](#hooks-install) does, unless given `--no-hooks`. If it can't, it carries on
   with the last step, then says what to fix and exits with 1;
5. runs a first [`sync`](#sync), which also sends the user's rules and skills, each checkout's `CLAUDE.local.md`, and
   the files of any other agent that is on, and records what later syncs compare with.

This uploads memories, instructions, rules and skills as they are. To see first which projects memloft finds on this machine, run
`memloft status`, which works before `init`.

`<repo-url>` is an HTTPS or SSH URL git can already clone and push to; memloft uses git's own sign-in. It refuses a
URL with a password or token in it, since the URL is saved in the settings and shown by `memloft config`. That includes
an HTTPS URL with only a user name, which can be a token. An SSH server on a port of its own needs the long form,
`ssh://<user>@<host>:<port>/<path>`: memloft doesn't take git's `[<user>@<host>:<port>]:<path>`.

When two checkouts of one project hold different versions of a note, the note is a conflict, and the first sync keeps
both versions. A file memloft [doesn't sync](design.md#how-a-sync-compares), such as a link, stays on this machine, with
a warning.

It stops, changing nothing, if this machine is already set up, if the settings name another memory repo, or if the repo
already holds memloft's layout (use `join`). If `init` fails partway, such as when the network drops, running it
again finishes the job. If only the first sync fails, the machine is set up, and `memloft sync` finishes it.

#### Which agents

Before `init` or `join` changes anything, it asks about each agent memloft knows that is on this machine and isn't in
[`sync.agents`](#settings), such as Copilot CLI if there is a `~/.copilot` folder. Only `y` or `yes` turns it on. The
answer is saved in `sync.agents`, also if it is no. Without a `~/.claude` folder, a yes turns on only that agent, since
Claude Code is only on by default and isn't used on this machine.

- **`--agents NAMES`** answers without a question. It takes the names with commas in between, such as
  `--agents claude-code,copilot-cli`, and syncs only those.
- **It doesn't ask** if `sync.agents` is set already, if `sync.instructions` is `false`, with `--quiet`, or if nobody is at
  a terminal, as in a script. Without an answer, the setting stays as it is: by default, only `claude-code`.
- **If `sync.agents` is set to something else** than `--agents` says, it stops before any question and changes nothing.

If Claude Code and another agent are then on and used on this machine, it also asks whether to [share the user's
skills](multiple-agents.md#sharing-skills) between them, and saves the answer in `sync.across_agents`. The same rules hold:
only `y` or `yes` turns it on, and it doesn't ask if the setting is there already. **`--across-agents WHAT`** answers
without a question: `skills` shares them, also with only Claude Code on, for users of an agent that memloft doesn't
sync, and `none` doesn't. If `sync.across_agents` says otherwise, it stops before any question and changes nothing.

`join` asks this also with Claude Code alone, if the memory repo records that another machine shares its skills: without
sharing, this machine wouldn't get them. It asks once it has cloned the repo, before it changes anything here.

### join

```
memloft join <repo-url> [--agents NAMES] [--across-agents WHAT] [--no-hooks]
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

With `copilot-cli` in [`sync.agents`](#settings), the instructions and skills of [Copilot CLI](syncing.md#github-copilot-cli)
sync the same way too, with the same setting, on a machine that has a `~/.copilot` folder.

With `skills` in [`sync.across_agents`](#settings), `~/.claude/skills` and `~/.agents/skills` sync with one folder in the
memory repo, so a change in either [reaches both](multiple-agents.md#sharing-skills). A conflict in a shared skill is
listed once, under `~/.agents/skills`.

Each checkout's `CLAUDE.local.md` syncs the same way too, with the project's other checkouts, except that deleting it
doesn't count: it comes back, since `git clean` or a new clone can take it away. Empty it instead. Only while a second
version of it from a conflict is still in the checkout does deleting it count, as for a note. A file memloft creates
in a checkout is added to its `.git/info/exclude`, so that git doesn't offer to commit it.

A project whose notes Claude Code keeps [in the user's Claude account](design.md#notes-in-the-users-claude-account) is
left alone on both sides, with a warning, until its notes are local again. Its `CLAUDE.local.md` still syncs. `status` and
`diff` give the same warning. It doesn't change the exit code.

It prints each file it moved and in which direction, and names every conflict that waits. Each project's `MEMORY.md` is
[rebuilt from its notes](design.md#memorymd-is-rebuilt-never-merged).

If the memory repo was [started over](design.md#how-a-sync-compares) since the last sync, it compares as on a first one,
which deletes nothing, and says so. If the repo is empty again, it exits with 1 and says how to set it up.

It leaves a file called `.memloft-synced` in `~/.claude`, `~/.copilot` and `~/.agents`, where it syncs files in them. If
that file is gone, the folder was [deleted and made again](syncing.md#if-claude-is-deleted), and its files come back.

If the memory repo can't be reached, it exits with 1 and the changes wait for the next sync. A fetch or a push that gets
no answer within 20 seconds counts as not reached, and isn't tried again. If another memloft is
syncing on this machine, it waits for that one to finish first. If another machine pushes at the same moment, it merges
with that too and tries again.

### status

```
memloft status [--json]
```

Shows the memory repo, the last sync, each project on this machine, what waits to sync, the conflicts, and the files
memloft [doesn't sync](design.md#how-a-sync-compares), each with the reason. It doesn't use the network: what waits in
the repo is as of the last time memloft fetched it. `memloft diff` looks now.

It says which agents are off, if they are used on this machine, and which are on but aren't used here. If another
machine [shares its skills](multiple-agents.md#sharing-skills) between agents and this one doesn't, it warns that
`~/.claude/skills` no longer matches, and says how to share here too.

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
| `skipped` | each folder there that isn't synced, and the `reason`: `checkout-gone` (its checkout was deleted or moved), `checkout-unknown` (nothing in it says which checkout it belongs to, and the search of `checkouts.folders` didn't find it), `shared` (two projects' checkouts share it, such as one for `my-app` and one for `my_app`), `no-remote` (the checkout has no git remote, or only one that means nothing on another machine, such as a local path; it syncs once it has one), `invalid-name` (a part of the remote's path, such as `aux` or `con`, can't be a folder on Windows), `subfolder` (it is inside a checkout, and uses that checkout's memory), `worktree` (it uses the main checkout's memory) or `cloud-memory` (Claude Code keeps its notes in the user's Claude account; the project's `CLAUDE.local.md` still syncs) |
| `waiting` | each file the next sync would move: the `change` (`added`, `changed` or `deleted`) and which side it comes `from` (`machine` or `repo`). A file both sides changed is listed once for each |
| `conflicts` | each file with two versions waiting for consolidation, or kept though one side deleted it, as of the last sync |
| `left_out` | each file memloft doesn't sync, on this machine or in the memory repo, and the `reason`, in words for people that can change |

In the last three, `project` is the project's key, or `null` for a file in the home folder. `file` is always written with
`/`:

- **In a project,** it is the path inside it: `memory/<note>.md` or `CLAUDE.local.md`. In `left_out`, it can also be a
  folder, with a `/` at the end: `memory/<folder>/`, or `memory/` when that is a link. `memory/MEMORY.md` is there if
  it has text that is in no note.
- **Outside a project,** it is the full place, such as `~/.claude/CLAUDE.md`, `~/.claude/rules/<name>.md` or
  `~/.claude/skills/<name>/SKILL.md`. In `left_out`, a skill is its folder, `~/.claude/skills/<name>`, and
  `~/.claude/rules` or `~/.claude/skills` is all of them, when that folder is a link. Don't count on the `~/`: an agent
  that memloft supports later may keep its files outside the home folder.

### diff

```
memloft diff
```

Fetches from the memory repo and shows, line by line, what a sync run now would change on this machine and in the repo,
and which conflicts it would leave. That includes each `MEMORY.md` a sync would rebuild. It changes no memories on
either side. If another memloft is syncing on this machine, it waits for that one to finish first.

### consolidate

```
memloft consolidate
```

Asks Claude Code, or [Copilot CLI](#the-agent-that-consolidates), about the projects with conflicts or [likely duplicates](design.md#the-semantic-pass). It merges duplicate
notes, fixes stale facts, settles the conflicts, and proposes moving notes that are filed under the wrong project and
rules that apply everywhere into `~/.claude/CLAUDE.md`. With Copilot CLI on, it settles the
conflicts in its files too, also if Claude Code is off in `sync.agents`. If `sync.instructions` is `false`, it leaves
`CLAUDE.md`, the user's rules and skills, and Copilot CLI's files alone. The result is a pull request in the memory repo, with the reason for each change. Nothing
reaches any machine until the user merges it and the machine syncs.

- It uses model time on the user's account with that agent, so it only runs when the user runs it, never from a hook.
- It needs the agent's command, `claude` or `copilot`, signed in. Without it, it exits with 1 and says so. It never
  turns to another agent than the one `consolidate.agent` names, or to one that is off and isn't named there.
- It opens the pull request with GitHub's `gh` command, signed in. Without that, or if the memory repo is on another
  host, it pushes the branch `memloft/consolidate-<date>-<time>`, names it, and exits with 1.
- It works from what is in the memory repo, so run `memloft sync` first.
- It also asks about a note that this machine flagged because one side deleted it and the other changed it. If the
  agent leaves such a note as it is, it stays and isn't a conflict any more, with or without a pull request, and `consolidate`
  says so. If it proposes a change to the note or gives no usable answer, the conflict stays.
- If the agent gives no usable answer for one project, that is a warning, and the pull request has the rest. If it
  gives none for any, or the rest have no changes, it exits with 1.
- If the agent has no changes to propose, it says so and exits with 0.
- With nothing to consolidate, it says so and exits with 0.
- If an earlier consolidation pull request is still open, it prints the link and exits with 1, without opening another.
  Where it can't see pull requests, a branch of an earlier consolidation that isn't merged stops it the same way.

#### The agent that consolidates

| `sync.agents` | `consolidate.agent` | Which one is asked |
|---|---|---|
| only one agent | not set | that one |
| `claude-code` and `copilot-cli` | not set | Claude Code, or Copilot CLI if the `claude` command isn't installed |
| anything | `claude-code` or `copilot-cli` | the one it names, also if its files aren't synced |

Whichever it is, it settles everything there is to settle, so it sees the files of every agent that is on.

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
| `settings` | every setting: its `key`, its `value` (`null` for one that isn't set, `[]` for an empty list), and its `source`: `default`, `file` or `environment` |

### hooks install

```
memloft hooks install
```

Turns automatic sync on for this machine: adds memloft's hooks for each agent in [`sync.agents`](#settings). For Claude
Code they go in `~/.claude/settings.json`, and everything else in that file stays as it is. For Copilot CLI, memloft
writes `~/.copilot/hooks/memloft.json`, a file only for its own hooks. It doesn't create `~/.copilot`: without that
folder, it warns and adds none there.

Running it again changes nothing. If a file isn't valid JSON, memloft stops and leaves it as it is.

The hooks run `memloft` by name, so it has to be on the PATH. If it isn't, memloft adds them and warns.

These files aren't synced, so turning automatic sync on or off on one machine doesn't change the others.

### hooks remove

```
memloft hooks remove
```

Turns automatic sync off for this machine: takes memloft's hooks out of `~/.claude/settings.json` and
`~/.copilot/hooks/memloft.json`, also for an agent that is off, and leaves everything else alone. The second file is
deleted if nothing else is in it. If there are none, it does nothing and exits with 0. The machine stays joined to the memory repo, and
`memloft sync` still works.

### hooks status

```
memloft hooks status [--json]
```

Says whether memloft's hooks are installed on this machine. It exits with 0 whether they are or not, and with 1 if a
hooks file can't be read.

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
    },
    {
      "agent": "copilot-cli",
      "file": "/home/you/.copilot/hooks/memloft.json",
      "installed": false,
      "hooks": [
        {"event": "SessionStart", "installed": false},
        {"event": "Stop", "installed": false}
      ]
    }
  ]
}
```

| Field | What it holds |
|---|---|
| `agents` | one entry for each agent memloft knows, also one that is off. Without `--json`, it lists Claude Code, and Copilot CLI if it is on and `~/.copilot` is there, or if its hooks are installed |
| `agent` | the agent's name: `claude-code` or `copilot-cli` |
| `file` | the file that was read, where memloft's hooks for the agent go |
| `installed` | `true` only if every hook is there; if some are missing, `memloft hooks install` adds them |
| `hooks` | each `event` of the agent that memloft uses, and whether its hook is there |

### hooks run

```
memloft hooks run [--agent NAME]
```

The command the installed hooks call. The agent runs it and passes the event on standard input; it isn't for use by
hand. It is part of the interface because it is written into users' `settings.json`: a new version of memloft has to
keep working with the hooks an older one installed. So without `--agent`, it always means Claude Code. Copilot CLI's
hooks call it with `--agent copilot-cli`. For an agent it doesn't know, it does nothing.

| Event | When | What it does |
|---|---|---|
| `SessionStart` | a session starts, resumes or was compacted | pulls, and tells the agent what that brought in |
| `Stop` | the agent finishes a turn | pushes, if a synced file in `~/.claude`, `~/.copilot` or `~/.agents` changed |

A pull and a push are each a whole [`sync`](#sync), so a push also brings in what the repo has. Any other event does
nothing.

- **It always exits with 0,** whatever goes wrong, even when given arguments it doesn't know. Claude Code takes exit
  code 2 from some hooks as an order to block: after `Stop`, it would keep Claude from ending its turn.
- **It answers in Claude Code's JSON format for hooks.** At `SessionStart`, it tells Claude which of the project's
  notes, its `CLAUDE.local.md`, or the files in `~/.claude` its own pull added, changed or deleted. Skills are left
  out, since Claude Code picks up a changed skill itself. It doesn't name what another session or
  `memloft sync` brought in before. Errors and new conflicts are shown to the user, and the session carries on. A push
  that keeps failing for the same reason is tried after every turn but shown once. At every `SessionStart`, it also
  warns the user of projects whose notes are [in their Claude account](design.md#notes-in-the-users-claude-account).
- **Claude Code stops waiting** for it after 60 seconds. The next sync finishes what was cut off. Running
  `hooks install` again keeps a `timeout` the user changed. The same goes for Copilot CLI and its `timeoutSec`.
- **It leaves [a log](#the-log),** also of a sync that failed and that the user isn't told of again. The last line is
  `exit 0`, unless the agent stopped it before it was done. An event that does nothing leaves none. With `MEMLOFT_DEBUG=1`
  in the agent's environment, it also writes the log's lines to standard error.
- **For Copilot CLI,** both events do the same, and the answer is in its own format. It names only files in `~/.copilot`
  and `~/.agents`, and skills too, since Copilot CLI has read them by then. Copilot CLI shows the user nothing a hook
  says, so at `SessionStart` memloft asks the model to pass on errors and new conflicts. After `Stop`, it answers
  nothing. Since the model can leave it out, memloft says a conflict again at every start, until Claude Code or
  `memloft sync` has shown it, and an error for as long as the sync fails. Copilot CLI has no event for
  a session that was compacted.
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
| `sync.agents` | `MEMLOFT_SYNC_AGENTS` | `claude-code` | the coding agents whose files are synced; memloft knows `claude-code` and [`copilot-cli`](syncing.md#github-copilot-cli). One that isn't in the list is [left alone](#turning-an-agent-off) |
| `sync.instructions` | `MEMLOFT_SYNC_INSTRUCTIONS` | `true` | whether the instructions the user writes for every project are synced: `~/.claude/CLAUDE.md`, the rules in `~/.claude/rules` and the skills in `~/.claude/skills`, and everything memloft syncs of Copilot CLI; `false` if something else, such as a dotfiles tool, already manages them |
| `sync.across_agents` | `MEMLOFT_SYNC_ACROSS_AGENTS` | empty | what agents share with each other on this machine. memloft knows `skills`: it [keeps `~/.claude/skills` and `~/.agents/skills` the same](multiple-agents.md#sharing-skills). Set it on all of the user's machines. It does nothing while `sync.instructions` is `false` |
| `consolidate.agent` | `MEMLOFT_CONSOLIDATE_AGENT` | none | the agent [`memloft consolidate` asks](#the-agent-that-consolidates): `claude-code` or `copilot-cli`. Not set, it is the first agent in `sync.agents` whose command is installed, with Claude Code before Copilot CLI |

```toml
[repo]
url = "git@github.com:you/memories.git"

[checkouts]
folders = ["~/git", "~/work"]
```

- **Environment variables** are named `MEMLOFT_<TABLE>_<KEY>`. Table names are one word, so each variable names exactly
  one setting. A list is separated the way `PATH` is: `;` on Windows, `:` elsewhere. `true` and `false` are written
  that way. An empty variable counts as not set.
- **`MEMLOFT_DEBUG`** isn't a setting: any value but `0`, `false`, `no` and `off`, in upper or lower case, shows
  [the log](#the-log) as it happens.
- **Paths** are full paths, or start with `~`. Any other path in `checkouts.folders` is an error.
- **A key memloft doesn't know,** an agent it doesn't know in `sync.agents` or `consolidate.agent`, something it can't share in
  `sync.across_agents`, or a folder in `checkouts.folders` that
  doesn't exist, is a warning, and memloft carries on, but `consolidate` stops if it can't tell which agent to ask. A value of the wrong type is an error.
- **The settings file is this machine's own.** It is never synced.

### Turning an agent off

An agent that isn't in `sync.agents` is off on this machine. `agents = []` under `[sync]` in the settings file turns
every one off. The other machines have a setting of their own.

- **Its files stay as they are,** on this machine and in the memory repo. Nothing counts as deleted. `status`, `diff` and
  `consolidate` leave them out too, and with Claude Code off, `status` lists no projects.
- **Once it is on again,** the next sync goes on from the last one. What either side changed or deleted in between
  arrives then, or is a conflict.
- **`hooks install`,** also as a part of `init` and `join`, adds hooks only for agents that are on. If none is on, it
  adds nothing and warns.
- **Hooks that are installed already** do nothing while the agent is off. `hooks status` still lists them: in its JSON,
  `installed` only says whether the hooks are there. `hooks remove` takes them out.

## Leaving

There is no command to leave a memory repo. If this machine shares its skills, set `across_agents = []` under `[sync]`
and run `memloft sync`, so the other machines stop counting it. Run `memloft sync` so nothing is left waiting, then
`memloft hooks remove`,
then delete `~/.memloft`. Claude Code's own files stay where they are, and so do Copilot CLI's. The file
`.memloft-synced` in `~/.claude`, `~/.copilot` and `~/.agents` can go too.
