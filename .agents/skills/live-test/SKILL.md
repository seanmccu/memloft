---
name: live-test
description: Test memloft in the real Copilot CLI and Claude Code on Windows, Linux and macOS, with throwaway home folders and a local model. Use before a release, after a change to hooks, setup, syncing or what memloft knows about an agent, or when asked for a live or end-to-end test, or to walk somebody through one. Not for the unit tests, which are pytest.
---

# Test memloft live

`pytest` runs memloft without an agent. This runs the checked-out code in real agents, Copilot CLI and Claude Code, or
[another memloft](#another-memloft).
[tests/live](../../../tests/live) does it. One computer is enough for one system: two folders play two machines, each
with a clone of a test project at a path of its own, and a third folder is their memory repo, or
[a private repo on GitHub](#against-github).

The test is a set of scenarios, each in a file of its own in [tests/live/scenarios](../../../tests/live/scenarios). Each
one starts from a new world where `memloft init` and `join` are done, and runs in each agent alone, or in both at once.
`list` shows what each one checks:

```
uv run --locked python tests/live list
```

At its end, every scenario also checks that the agents' hooks ran the test's memloft, that no hook failed, that
every request asked the chosen model, that nothing but memloft's files reached the memory repo: no settings,
transcripts or session logs, and that no log memloft wrote has a line of the notes, instructions or skills.

A new scenario is a new file there, with a docstring that says what it checks and a `SCENARIO` at its end. What differs
between the agents, such as the name of the instructions file, is in their drivers, `copilot_cli.py` and
`claude_code.py`, so a scenario is written once. Claude Code's folder is outside the home folder, since it reads
`CLAUDE.md` and skills in every folder above the one it starts in.

With the memory repo in a folder, it doesn't cover memloft's check that the repo is private, or the pull request
`memloft consolidate` opens: [`--github`](#against-github) does.

## What it needs

- **The agents.** `claude` and `copilot`, or the programs `--claude` and `--copilot` name. If one is missing, or to test
  the versions CI uses, install both in a new folder with
  [install_agents.py](../../../tests/live/install_agents.py). It needs Node.js 22 or later, leaves the agents on the
  PATH alone, and prints the two programs, `claude=` and `copilot=`, to give to `--claude` and `--copilot`. Delete
  that folder after the test.

  ```
  uv run --locked python tests/live/install_agents.py <new folder>            the versions CI pins
  uv run --locked python tests/live/install_agents.py <new folder> --newest   the newest ones
  ```

  Copilot CLI unpacks itself into a cache and runs the newest version there, whichever program started it. On Windows
  that cache is in `%LOCALAPPDATA%\copilot\pkg`, which the test doesn't swap, so a session can run the user's newer
  Copilot CLI, and a newer one the test runs becomes the user's. On Windows, run the test with `LOCALAPPDATA` set to a
  new folder, and `UV_CACHE_DIR` to uv's own cache, `%LOCALAPPDATA%\uv\cache`, so uv doesn't fill a new one.
- **A model with an OpenAI-style API,** by default at `http://localhost:8000/v1`, and for Claude Code with Claude's
  Messages API at the same address too (`/v1/messages`), as vLLM and llama.cpp's server have. The agents run offline
  and need no subscription or sign-in. Each request goes through a logger in the script, which fails the test if
  another model was asked.
- **Or no model:** `--model-url stand-in` starts a stand-in in the test, which gives every request a fixed answer. Every
  `PASS` and `FAIL` holds with it, since they are about memloft, and a run takes a few minutes. The `yes` and `no` lines
  mean nothing with it. Use it to check a change quickly, and the real model before a release.

## Run it

```
uv run --locked python tests/live run
```

That runs every scenario in both agents, a world each, and takes a while. `--agent claude-code` or
`--agent copilot-cli` runs them in one agent, and `--only <scenario>` runs one scenario, as often as it is given.
`--model-url` and `--model` name another model, and `--keep` keeps each scenario's folder to look at. Two runs at once
on one computer are fine: each world has a folder of its own.

- **`PASS` and `FAIL`** are about memloft. Any `FAIL` is a bug, in memloft or in the test. That scenario's folder
  stays, and the end of the run names every scenario that failed.
- **`SKIP`** names a scenario that the memloft under test can't run, and why. It isn't a failure, and the end of the
  run names each one.
- **`yes` and `no`** are about the model, and mean nothing with the stand-in. A `no` isn't a failure: whether the model uses a skill is up to it, and Copilot
  CLI can't show what a hook says, so memloft can only ask the model to
  [tell the user](../../../docs/design.md#copilot-clis-hooks). Report how often it did.

## Another memloft

`--memloft` picks the memloft both machines run, instead of this checkout's. The run installs it in a venv of its own,
in a folder it deletes at the end, and names it at the start.

```
uv run --locked python tests/live run --memloft 0.1.0                               a release from PyPI
uv run --locked python tests/live run --memloft origin/feature/live-scenarios       a branch, tag or commit of this repo
uv run --locked python tests/live run --memloft dist/memloft-0.1.0-py3-none-any.whl a wheel, such as uv build makes
```

Each scenario says the oldest memloft it needs, and so does each agent: `list` shows both. A run that needs more than
the memloft under test has is skipped. A release, and a tag `vX.Y.Z`, are that release. This checkout, any other branch
or commit, and a wheel count as later than every release, since the version in `pyproject.toml` is raised only for a
release. So `--memloft 0.1.0` runs the Claude Code scenarios that 0.1.0 can, sets up only what it has, and skips
Copilot CLI, which came after it.

A scenario can also put one machine on another memloft, to update it in place: `install(what, folder)` in `machines.py`
makes one, and `world.use(home, memloft)` has that machine's hooks, `world.memloft(home, ...)` and
`world.command(home)` run it from then on.

## In CI

CI's job `live` runs every scenario in both agents on Linux, Windows and macOS, with the stand-in, against the wheel
it builds:

- **On each pull request into `main`,** with the agents pinned in [tests/live/agents](../../../tests/live/agents):
  `package.json` names the versions, and `package-lock.json` has each package's checksum, which npm checks. Renovate
  updates them as it does the other pins, to versions at least 14 days old. A pull request into a `feature/**` branch
  and a push skip the job.
- **Weekly, on `main`,** with the newest agents, to show when an agent's update breaks memloft.

A scenario that fails keeps its folder as an artifact of the run, `failed-scenarios-<system>`.

CI has no real model, so it can't say how the model did, and it runs against a folder. Before a release, run it here
with the maintainer's model and [`--github`](#against-github), on Windows, Linux and macOS.

## Against GitHub

Before each release, run every scenario with `--github` and the local model, on Windows, Linux (WSL) and macOS:

```
uv run --locked python tests/live run --github
```

Instead of a folder, the memory repo is a new private repo on GitHub, with memloft's check that it is private on, as a
user has it. The `github` scenario runs too: `memloft init` refuses a public repo (GitHub's `octocat/Hello-World`,
which you can't push to, so a bug can't write there), and `consolidate` opens a real pull request. Without `--github`,
`github` is skipped.

- **One repo for the run.** It is named `memloft-live-test-<date>-<time>-<4 letters>`, under the account `gh` is signed
  in to, and the run prints the name before it makes it. Each scenario starts by emptying it: its main branch becomes one
  commit with no files, and every other branch is deleted, which closes its pull requests.
- **The run never deletes it.** At its end, failed or not, it prints the repo, its settings page, where "Delete this
  repository" is, and `gh repo delete <owner>/<name>`. The maintainer deletes it. Name every repo a run made in the
  pull request or the report, with its settings page.
- **What `gh` needs:** to be installed and signed in on that computer (`gh auth status`), with the scopes `gh auth login`
  gives (`repo` is the one used). No more: the maintainer's sign-in has no `delete_repo` on purpose, so that no run can
  delete a repo. The test finds `gh`'s sign-in before it swaps the home folder, passes its config folder on as
  `GH_CONFIG_DIR`, and both machines' git sign in through `gh auth git-credential`. No token is printed, and
  `GH_TOKEN` and `GITHUB_TOKEN` aren't passed on.

## By hand

To see what a user sees in Copilot CLI, or to walk the maintainer through it:

```
uv run --locked python tests/live shell
```

It starts in the first machine's clone of the project, `pc1/project`. Type these only at the `TEST>` prompt: anywhere
else they would use the real setup. They work in Bash and in PowerShell 7.

| Do | Expect |
|---|---|
| `memloft init https://example.com/you/memories.git`, then `y` twice | it asks about Copilot CLI and about sharing skills, and uploads the instructions and a skill |
| `pc2 join https://example.com/you/memories.git`, then `y` twice | the other machine gets the file, and the skill in `.claude/skills` and `.agents/skills` |
| `copilot`, choose 2 to trust the folder, ask it to load its skill harbor-word, `/exit` | MARZIPAN |
| `echo "End every answer with PINEAPPLE." > ../../pc2/.copilot/copilot-instructions.md`, then `pc2 sync` | the change is uploaded |
| `copilot`, ask something, `/exit`. Do it again | PINEAPPLE from the second session on |
| in a session, `!echo "Call me Captain." >> ../.copilot/copilot-instructions.md`, then ask something. After `/exit`, `pc2 sync` | the line is in `../../pc2/.copilot/copilot-instructions.md` |
| `echo "Use metric units." > ../../pc2/.copilot/copilot-instructions.md`, `pc2 sync`, then `echo "Use imperial units." > ../.copilot/copilot-instructions.md` | nothing yet |
| `copilot`, ask something, `/exit`, twice | Copilot mentions the conflict, if the model passes it on |
| `memloft sync`, then `copilot` again | the sync shows the conflict, and Copilot doesn't mention it any more |

`exit` leaves. Then delete the folder it names.

## The other systems

Test on every system a change could affect, and say which ones you ran. Which computers to use is in the maintainer's own
notes, not here. Ask if there are none.

**Linux on a Windows PC:** run it in WSL, with an environment outside the checkout, since the one in it is for Windows:

```
UV_PROJECT_ENVIRONMENT=~/.cache/memloft-live-test uv run --locked python tests/live run
```

**Another computer, over SSH.** Push the branch first. There, clone it into a new folder and run the same command. If the
model is on this computer, bring it along in the connection, without opening it to the network:

```
ssh -R 127.0.0.1:18090:127.0.0.1:8000 <user>@<computer>
uv run --locked python tests/live run --model-url http://127.0.0.1:18090/v1
```

- **A login key:** ask before you make one. Limit it with `from="<this computer's address>",expiry-time="<tomorrow>"` in
  `authorized_keys`, and let the maintainer add it there.
- **A Mac** may not find `uv` in a command given to `ssh`. `zsh -lc '<command>'` sets the PATH as its Terminal does.
- **Clean up in this order:** check that no process of the test is left, delete its folders, then the key. Give the
  maintainer the command that takes the key's line out of `authorized_keys`.

## Report it

Put in the pull request: the systems, the versions of the agents, the model, the scenarios that ran and what passed,
how often the model did what the `yes` lines ask, and what wasn't run.
