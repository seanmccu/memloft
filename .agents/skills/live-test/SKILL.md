---
name: live-test
description: Test memloft in the real Copilot CLI or Claude Code on Windows, Linux and macOS, with throwaway home folders and a local model. Use before a release, after a change to hooks, setup, syncing or what memloft knows about an agent, or when asked for a live or end-to-end test, or to walk somebody through one. Not for the unit tests, which are pytest.
---

# Test memloft live

`pytest` runs memloft without an agent. This runs the checked-out code in a real agent. [tests/live](../../../tests/live)
does it. One computer is enough for one system: two folders play two machines, and a third is their memory repo.

- **In Copilot CLI** (the default): setup, a pull when a session starts, a push after a turn, a conflict, and a skill
  shared with Claude Code's folder.
- **In Claude Code** (`--agent claude-code`): setup with skills shared through `~/.agents/skills`, a pull when a session
  starts, a push after a turn, and a conflict between the two skills folders. Its folder is outside the home folder,
  since Claude Code reads `CLAUDE.md` and skills in every folder above the one it starts in.

It doesn't cover Claude Code's notes, `memloft consolidate`, or the check that the memory repo is private.

## What it needs

- **The agent.** If Copilot CLI is missing, ask the maintainer before downloading it. Then take the file for the system from the
  [releases](https://github.com/github/copilot-cli/releases), compare its SHA-256 with the one the release lists, unpack
  it in a folder of its own, and name the program with `--copilot`. Delete that folder after the test. Claude Code is
  `claude`, or the program `--claude` names.
- **A model with an OpenAI-style API,** by default at `http://localhost:8000/v1`, and for Claude Code with Claude's
  Messages API at the same address too (`/v1/messages`), as vLLM and llama.cpp's server have. The agent runs offline
  and needs no subscription or sign-in. Each request goes through a logger in the script, which fails the test if
  another model was asked.

## Run it

```
uv run --locked python tests/live run
uv run --locked python tests/live run --agent claude-code
```

Each takes a few minutes. `--model-url` and `--model` name another model, and `--keep` keeps the folder to look at.

- **`PASS` and `FAIL`** are about memloft. Any `FAIL` is a bug, in memloft or in the test. The folder stays.
- **`yes` and `no`** are about the model. A `no` isn't a failure: whether the model uses a skill is up to it, and Copilot
  CLI can't show what a hook says, so memloft can only ask the model to
  [tell the user](../../../docs/design.md#copilot-clis-hooks). Report how often it did.

## By hand

To see what a user sees in Copilot CLI, or to walk the maintainer through it:

```
uv run --locked python tests/live shell
```

Type these only at the `TEST>` prompt: anywhere else they would use the real setup. They work in Bash and in PowerShell 7.

| Do | Expect |
|---|---|
| `memloft init https://example.com/you/memories.git`, then `y` twice | it asks about Copilot CLI and about sharing skills, and uploads `copilot-instructions.md` and a skill |
| `pc2 join https://example.com/you/memories.git`, then `y` twice | the other machine gets the file, and the skill in `.claude/skills` and `.agents/skills` |
| `copilot`, choose 2 to trust the folder, ask it to load its skill harbor-word, `/exit` | MARZIPAN |
| `echo "End every answer with PINEAPPLE." > ../pc2/.copilot/copilot-instructions.md`, then `pc2 sync` | the change is uploaded |
| `copilot`, ask something, `/exit`. Do it again | PINEAPPLE from the second session on |
| in a session, `!echo "Call me Captain." >> ../pc1/.copilot/copilot-instructions.md`, then ask something. After `/exit`, `pc2 sync` | the line is in `../pc2/.copilot/copilot-instructions.md` |
| `echo "Use metric units." > ../pc2/.copilot/copilot-instructions.md`, `pc2 sync`, then `echo "Use imperial units." > ../pc1/.copilot/copilot-instructions.md` | nothing yet |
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

Put in the pull request: the systems, the version of Copilot CLI, the model, what passed, how often the model passed on
the conflict, and what wasn't run.
