# Contributing to memloft

- **Bug reports and questions** are welcome, as an issue. Say which system you use, and paste what the command printed.
  `memloft status` and `memloft config` help too, but they name your projects, your folders and your memory repo, so
  take out what you don't want to share.
- **Attach the log** of a command that failed: its last line says where that is. A hook's is in `~/.memloft/logs`. It has
  the commands memloft ran and what it printed. It has no text of your notes and no password, but it names your notes,
  projects, folders and memory repo, so look through it first. [cli.md](docs/cli.md#the-log) says what is in it.
- **Small fixes** are welcome as a pull request right away.
- **Anything larger** starts as an issue, so you don't write something that doesn't fit. What is planned is in the
  [open issues](https://github.com/seanmccu/memloft/issues).

One person maintains this, so an answer can take a while. Report a vulnerability privately: [SECURITY.md](SECURITY.md).

[AGENTS.md](AGENTS.md) has the rules for a change, for people and agents alike.

## Working on it

Needs [uv](https://docs.astral.sh/uv/). It installs the newest patch of the Python version in `.python-version` and
the tools pinned in `uv.lock`.

```
uv sync --locked                      # install
uv run --locked memloft --help        # run
uv run --locked pytest                # tests, in parallel (-n 0 runs them one at a time), with their coverage
uv run --locked ruff check            # lint
uv run --locked ruff format           # format; CI runs it with --check
uv run --locked mypy                  # types
```

`--locked` stops if `uv.lock` doesn't match `pyproject.toml`, as CI does.

The tests fail if they cover less than 95% of the lines and branches. To run only some of them, add `--no-cov`:
`uv run pytest tests/test_sync.py --no-cov`.

A helper or fixture that more than one test file needs goes in `tests/conftest.py`.

`uv run python tests/live run` tests memloft in the real Copilot CLI and Claude Code, with a model of your own: a set of
scenarios in `tests/live/scenarios`, which `uv run python tests/live list` describes. By default it expects an
OpenAI-style API at `http://localhost:8000/v1`; `--model-url` and `--model` change that. `--agent` picks one agent,
`--only` one scenario, and `--model-url stand-in` runs it without a model. It tests this checkout's memloft, or with
`--memloft` a release from PyPI, a branch, tag or commit, or a wheel, and skips what that one can't do.
`uv run python tests/live/install_agents.py <new folder>` installs the agent versions CI uses, pinned in
`tests/live/agents`, without touching the ones you have. It needs Node.js 22 or later, and `--newest` takes the latest
releases instead. CI runs the live test with the stand-in, against the wheel it builds, on every pull request into
`main`, and weekly on `main` with the newest agents. Before a release it is run with a real model too, and with
`--github`: against a new private repo on GitHub that the run makes with your `gh` sign-in, instead of a folder, with
memloft's check that the repo is private on. The run never deletes that repo: it names it at the end, and you delete it.
The steps are in [live-test](.agents/skills/live-test/SKILL.md).

CI (`.github/workflows/ci.yml`) runs the same checks on Linux, Windows and macOS, plus a secret scan, on every pull
request into any branch, on every push to `main` and to `feature/**` branches, and weekly on `main`. The live test runs
only on pull requests into `main` and weekly. One
job, `memloft: all checks`, passes only when all the others passed or were skipped; it's the check `main` requires.
Renovate (`renovate.json`) opens weekly update PRs, grouped, for versions at least 14 days old, the live test's agents
included.

## Docs

PyPI shows the README too, where a link to a file in this repo doesn't work. So the README links to files by their full
URL, `https://github.com/seanmccu/memloft/blob/main/<path>`. The other pages use relative links. `pytest` checks that
every link between them leads somewhere.

## Releases

`.github/workflows/release.yml` publishes to PyPI through trusted publishing, so no token is stored anywhere. Each
file carries a [PEP 740](https://peps.python.org/pep-0740/) attestation saying which repo, workflow and tag built it,
which PyPI shows and anyone can verify.

To release, push a tag `vX.Y.Z` matching the version in `pyproject.toml`, on a commit that is on `main` and passed CI
there. The workflow refuses any other. Only the repo's admins can push `v*` tags. The workflow runs in the `pypi`
environment, which only runs from `main` and `v*` tags.

## Layout

| Path | What |
|---|---|
| `src/memloft/` | the package; `cli.py` is the `memloft` command, `defaults.toml` the settings and their defaults |
| `tests/` | its tests (pytest); `check_skills.py` checks the skills below, and `live/` tests memloft in the real Copilot CLI and Claude Code, at the versions `live/agents/` pins |
| `.agents/skills/`, `.claude/skills/` | skills for coding agents working here: `live-test` |
| `README.md` | what memloft is and how to set it up; PyPI shows it too |
| `docs/syncing.md`, `docs/multiple-agents.md`, `docs/consolidating.md`, `docs/troubleshooting.md` | how to use it |
| `docs/cli.md` | the command-line interface: commands, options, output, exit codes, settings |
| `docs/design.md` | the design |
| `pyproject.toml`, `uv.lock` | the project, its tools, and their pinned versions |
| `.python-version` | the Python version uv uses (patch releases are taken as they come) |
| `AGENTS.md` | rules for coding agents working here |
| `CHANGELOG.md` | what changed for users in each release; a change they would notice adds a line under Unreleased |
| `SECURITY.md` | how to report a vulnerability privately |
| `LICENSE` | MIT |
| `.github/workflows/ci.yml` | CI |
| `.github/workflows/release.yml` | releases to PyPI |
| `.github/CODEOWNERS` | who approves changes |
| `renovate.json` | dependency updates |
