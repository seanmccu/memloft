# Security

memloft copies your coding agents' memories, instructions and skills between your machines through a private git repo
of your own, and the agents follow what those files say. [docs/cli.md](docs/cli.md#what-never-happens) lists what memloft never does, and
[docs/design.md](docs/design.md) says why.

## Reporting a vulnerability

Report it privately: on this repo's Security tab, choose "Report a vulnerability". Please don't open a public issue or
pull request for it.

Worth reporting, for example:

- A file that leaves the machine although it isn't on the [allowlist](docs/design.md#an-allowlist), such as
  `settings.json` or Claude Code's credentials.
- A push to a memory repo that a stranger can read.
- Something in the memory repo that makes memloft run a program, or write outside the files it syncs and its own folder.
- Text in a note that makes `memloft consolidate` do anything but propose changes to the memories in a pull request.
- A password or token in what memloft prints, or in the files it keeps.

A vulnerability in Claude Code, Copilot CLI, git or `gh` itself belongs with that project.

These limits are known, and aren't vulnerabilities on their own:

- memloft uploads the files it syncs as they are: notes, `CLAUDE.md`, rules, skills, `CLAUDE.local.md`, and Copilot
  CLI's instructions and skills if that is on. It doesn't encrypt them or look for secrets in them.
- Who can read the memory repo can read all of that, and who can write to it can change what your agents follow on your
  machines. memloft only checks that a stranger can't read it.
- `memloft consolidate` sends files to the company behind the model of the agent it asks: for each project it asks about,
  all of its notes, and your `CLAUDE.md` unless `sync.instructions` is `false`. It also sends the other files that have a
  conflict, another agent's too if you sync both, and the names of all your projects. With Copilot CLI, the question
  stays in its sessions on the machine.

## Supported versions

Only the latest release gets fixes.
