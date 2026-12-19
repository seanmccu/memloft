# memloft

Claude Code remembers what it learns about you and your projects, in files on one machine. memloft backs those
memories up, syncs them across your machines through a private git repo of your own, and consolidates what each
machine learned, so a correction you give Claude on one computer holds on the others.

It's for people who use Claude Code on more than one computer, or in more than one clone of a project.

The design is in [docs/design.md](docs/design.md), and the commands, options and settings it is built to are in
[docs/cli.md](docs/cli.md).

**Status:** being built, not released yet. So far memloft syncs each project's memory notes, your `~/.claude/CLAUDE.md`,
[rules](#rules) and [skills](#skills), and each checkout's `CLAUDE.local.md`, by itself while you use
Claude Code and when you run `memloft sync`. It has Claude Code consolidate the memories when you run
`memloft consolidate`. The work is tracked in this repo's issues.

## Setting up a machine

Create an empty private git repo for your memories, on GitHub or any host that serves git over HTTPS. Then:

```
memloft init <repo-url>     # on the first machine: sends what it has to the repo
memloft join <repo-url>     # on every other machine
```

`init` uploads, for every project `memloft status` lists, the notes and your own `CLAUDE.local.md`, so look there
first. Unless `sync.instructions` is `false`, it also uploads `~/.claude/CLAUDE.md`, your [rules](#rules) and your
[skills](#skills). Git has to be able to push to the repo already. memloft refuses a public repo, and one it can't tell
is private.

**Give nobody else access to the repo.** Who can read it can read your notes, and who can write to it can change the notes,
rules and skills Claude follows on all your machines. memloft only checks that a stranger can't read it, so it also
accepts a repo that everyone in your company can read.

`join` brings what is in the repo to this machine and sends what is on this machine to the repo.

Both also turn [automatic sync](#automatic-sync) on. Give them `--no-hooks` to leave it off.

### Keep Claude Code's files in `~/.claude`

memloft doesn't look anywhere else. If `CLAUDE_CONFIG_DIR` names another folder, memloft warns you and doesn't sync what is
in there.

### Keep Claude Code's memory local

memloft syncs the notes in Claude Code's local files. Claude Code can keep them in your Claude account instead ("cloud
memory for local sessions"), and then memloft can't see them. It leaves such a project's notes alone, on this machine
and in the memory repo, and warns you at every sync and when a session starts. The rest still syncs.

To sync the notes again, turn cloud memory off with `/memory` in a terminal, or in Settings on claude.ai. Claude Code puts
a project's notes back the next time you use it, and the next sync goes on from there. memloft knows this from records
Claude Code leaves when it moves notes away, so it may not notice a project that had no notes yet.

## Syncing

```
memloft status     # what is synced, waiting or in conflict; changes nothing
memloft diff       # what a sync would change, line by line; changes no memories
memloft sync       # pull, merge and push everything now
```

- **`sync`** gives each side what changed on the other since the last sync, and rebuilds each project's `MEMORY.md`
  from its notes. If the memory repo can't be reached, nothing changes and the next sync finishes the work.
- **`status`** lists each project and its folders, and the folders and files that aren't synced and why. It doesn't use
  the network, so it knows the memory repo as of the last `sync` or `diff`. `--json` prints the same for scripts.
- **`diff`** looks at the memory repo as it is now.

**Only notes are synced and backed up:** the `.md` files directly in a project's `memory` folder. Files in a folder inside
it, files of another kind, and text that is only in `MEMORY.md` stay on their machine, and `status` names them. So does a
`memory` folder that is a link. The lines in `MEMORY.md` that list the notes are made again from each note's own name and
description, so what Claude wrote only in such a line is lost.

**A conflict loses nothing.** When two machines changed the same note, the repo's version keeps the name and this
machine's is kept next to it as `<note>.conflict-<hash>.md`. Put what you want to keep in the first, delete the second,
and sync, or have Claude Code do it with [`memloft consolidate`](#consolidating). If one machine deleted a note that
another changed, the changed note is kept, and waits as a conflict until `memloft consolidate` settles it or you change
or delete it again.

**A note can be true on one machine only,** such as which drive the build runs from, and it still syncs to all of them.
To have Claude say which machine it means, add this line to your `~/.claude/CLAUDE.md`, which syncs too:

```
When a memory is true on one machine only, start its description with "Only on <hostname>:".
```

**Claude Code's settings aren't synced,** neither `~/.claude/settings.json` nor a checkout's
`.claude/settings.local.json`. They can hold secrets, and hooks that would run on every machine.

### Starting the memory repo over

A secret you delete from a note is still in the memory repo's history. To be rid of it:

1. Take it out of the note, and run `memloft sync` on every machine.
2. Delete the memory repo, and create an empty private one at the same URL.
3. On one machine, delete the folder `~/.memloft/repo` and run `memloft init <repo-url>`.

The other machines go on by themselves. Their next sync deletes nothing: a note that only one side has ends up on both.
Change the secret itself too, since somebody could have seen it.

### Rules

memloft syncs your own rules, the `.md` files in `~/.claude/rules` and the folders in it. A rule that is a link, or is
in a folder that is one, stays as it is, and `status` names it.

Claude Code loads every `.md` file there. So while a conflict waits, Claude reads both versions of the rule.

### Skills

memloft syncs your own skills, the ones in `~/.claude/skills`, as long as a skill is only a `SKILL.md`. One with scripts
or other files stays on its machine, because its steps could need them, and so does one that is a link. `status` names
both.

A session that is open sees a skill that arrives, with one exception: if the machine had no `~/.claude/skills` folder
when the session started, restart it.

### Exit codes

All three commands exit with 0 when all is well, 1 on an error, and 3 while a conflict waits (`diff`: if a sync would
leave one). `--quiet` prints only problems. [docs/cli.md](docs/cli.md) has the details.

## Automatic sync

memloft runs by itself whenever you use Claude Code, from Claude Code's own hooks. You don't have to start it when you
log in, and nothing keeps running in the background. Each time, it syncs and exits:

- **After every turn,** it pushes if a note, your `CLAUDE.md`, a rule or a skill changed.
- **When a session starts, resumes or was compacted,** it pulls, and tells Claude which notes are new.

Sending a message never waits for memloft. So a session that stays open learns of another machine's notes when it is
compacted or resumed.

Opening the Claude app doesn't sync yet: starting or resuming a session does. If you edit a synced file yourself with no
session open, the change goes with the next session, or when you run `memloft sync`.

A sync that fails never stops a session: you see why, and the next one tries again.

```
memloft hooks install     # turn it on
memloft hooks remove      # turn it off
memloft hooks status      # is it on?
```

They change only memloft's own hooks in `~/.claude/settings.json`, on this machine only. The hooks run `memloft`, so it
has to be on your PATH.

## Consolidating

```
memloft consolidate
```

A sync never decides what a note means. A note two machines changed is kept twice, and notes that say the same thing
pile up. `memloft consolidate` has Claude Code settle those, and opens a pull request in your memory repo with what it
proposes: conflicts settled, also in your rules and skills, duplicates merged, notes moved to the project they are
about, and rules that apply everywhere moved to your `~/.claude/CLAUDE.md`. Each change comes with a reason. Nothing
reaches a machine until you merge the pull request and that machine syncs.

**Run it when:**

- memloft reports a conflict;
- you have used Claude Code on several machines for a few weeks, since duplicates cause no warning;
- a note keeps turning up in the wrong project.

Sync first on the machines you use, so that it works from their latest notes. It never runs by itself: it uses your
Claude account, with one question for each project that has something to settle. If nothing has, it asks nothing.

It needs the `claude` command, signed in, and GitHub's `gh` command, signed in, to open the pull request. Without `gh`,
or with a memory repo on another host, it pushes a branch and you open the pull request yourself.

## Settings

| Setting | Environment variable | Default | What it is |
|---|---|---|---|
| `repo.url` | `MEMLOFT_REPO_URL` | none | the URL of your memory repo, the private git repo memloft syncs through |
| `machine.name` | `MEMLOFT_MACHINE_NAME` | the computer's host name | what this machine is called in `memloft status` and in the memory repo's history |
| `sync.agents` | `MEMLOFT_SYNC_AGENTS` | `claude-code` | the coding agents whose files are synced. `claude-code` is the only one memloft knows for now. Without it in the list, memloft [leaves Claude Code's files alone](docs/cli.md#turning-an-agent-off) |
| `sync.instructions` | `MEMLOFT_SYNC_INSTRUCTIONS` | `true` | whether the instructions you write for every project are synced: `~/.claude/CLAUDE.md`, your rules in `~/.claude/rules` and your skills in `~/.claude/skills`; `false` if something else, such as a dotfiles tool, already manages them |
| `checkouts.folders` | `MEMLOFT_CHECKOUTS_FOLDERS` | none | folders to search for checkouts Claude Code hasn't opened on this machine yet |

Set them in `~/.memloft/config.toml`, which memloft works without:

```toml
[repo]
url = "git@github.com:you/memories.git"

[checkouts]
folders = ["~/git", "~/work"]
```

memloft reads the defaults that ship with it first, then this file, then the environment variables; a later one wins.

- A folder is a full path, or starts with `~/`.
- In an environment variable, a list is separated the way `PATH` is: `;` on Windows, `:` elsewhere. `true` and
  `false` are written that way. An empty variable counts as not set.
- A setting or an agent memloft doesn't know is a warning. A value of the wrong type is an error.

`memloft config` shows every setting, its value, and where the value came from; `--json` prints the same for scripts.
`--config FILE` reads another settings file.

## Contributing

- **Bug reports and questions** are welcome, as an issue. Say which system you use, and paste what the command printed.
  `memloft status` and `memloft config` help too, but they name your projects, your folders and your memory repo, so
  take out what you don't want to share.
- **Small fixes** are welcome as a pull request right away.
- **Anything larger** starts as an issue, so you don't write something that doesn't fit. What is planned is in the
  [open issues](https://github.com/seanmccu/memloft/issues).

One person maintains this, so an answer can take a while. Report a vulnerability privately:
[SECURITY.md](https://github.com/seanmccu/memloft/blob/main/SECURITY.md).

[AGENTS.md](https://github.com/seanmccu/memloft/blob/main/AGENTS.md) has the rules for a change, for people and agents
alike.

## Working on it

Needs [uv](https://docs.astral.sh/uv/). It installs the newest patch of the Python version in `.python-version` and
the tools pinned in `uv.lock`.

```
uv sync                   # install
uv run memloft --help     # run
uv run pytest             # tests, in parallel (-n 0 runs them one at a time), with their coverage
uv run ruff check         # lint
uv run ruff format        # format
uv run mypy               # types
```

The tests fail if they cover less than 95% of the lines and branches. To run only some of them, add `--no-cov`:
`uv run pytest tests/test_sync.py --no-cov`.

CI (`.github/workflows/ci.yml`) runs the same checks on Linux, Windows and macOS, plus a secret scan, on every pull
request into any branch and on every push to `main`. One job, `memloft: all checks`, passes only when all the others
do; it's the check `main` requires. Renovate (`renovate.json`) opens weekly update PRs, grouped, for versions at
least 14 days old.

## Releases

`.github/workflows/release.yml` publishes to PyPI through trusted publishing, so no token is stored anywhere. Each
file carries a [PEP 740](https://peps.python.org/pep-0740/) attestation saying which repo, workflow and tag built it,
which PyPI shows and anyone can verify.

- **A release:** push a tag `vX.Y.Z` matching the version in `pyproject.toml`. Only the repo's admins can push `v*`
  tags.
- **The name placeholder:** run the workflow by hand with `placeholder` on. It publishes a `0.0.0` that only holds the
  name `memloft` on PyPI, and refuses once the name has any release.

Both run in the `pypi` environment, which only runs from `main` and `v*` tags.

## Layout

| Path | What |
|---|---|
| `src/memloft/` | the package; `cli.py` is the `memloft` command, `defaults.toml` the settings and their defaults |
| `tests/` | its tests (pytest); `check_skills.py` checks the skills for coding agents working here, if there are any |
| `docs/design.md` | the design |
| `docs/cli.md` | the command-line interface: commands, options, output, exit codes, settings |
| `pyproject.toml`, `uv.lock` | the project, its tools, and their pinned versions |
| `.python-version` | the Python version uv uses (patch releases are taken as they come) |
| `AGENTS.md` | rules for coding agents working here |
| `SECURITY.md` | how to report a vulnerability privately |
| `LICENSE` | MIT |
| `.github/workflows/ci.yml` | CI |
| `.github/workflows/release.yml` | releases to PyPI |
| `.github/CODEOWNERS` | who approves changes |
| `renovate.json` | dependency updates |

## License

[MIT](https://github.com/seanmccu/memloft/blob/main/LICENSE)
