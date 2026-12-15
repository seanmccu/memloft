# app

Describe the project here: what it does and who it's for.

The design is in [docs/design.md](docs/design.md).

## Starting a project from this template

This repo is a GitHub template (seanmccu/template-python). To start a project:

```
gh repo create my-project --private --template seanmccu/template-python --clone
```

Then, in the new repo:

1. Rename the starter: the `app` package folder (`src/app`), `name` and `[project.scripts]` in `pyproject.toml`, the
   imports, and this README's title. Then run `uv lock`. Or ask the agents to do it as the first task.
2. Replace the description above and the placeholder code in `src/app/`.
3. For the agents: `agent-platform rulesets --repo owner/my-project`, then add the repo to `AGENTS_TRIGGERS_REPOS`
   in your settings and run `agent-platform configure`.
4. Delete this section.

## Working on it

Needs [uv](https://docs.astral.sh/uv/). It installs the newest patch of the Python version in `.python-version` and
the tools pinned in `uv.lock`.

```
uv sync                # install
uv run app Ada         # run
uv run pytest          # tests
uv run ruff check      # lint
uv run ruff format     # format
uv run mypy            # types
```

CI (`.github/workflows/ci.yml`) runs the same checks, plus a secret scan, on every pull request into any branch and on
every push to `main`. Renovate (`renovate.json`) opens daily update PRs for versions at least 14 days old.

## Layout

| Path | What |
|---|---|
| `src/app/` | the package |
| `tests/` | its tests (pytest) |
| `docs/design.md` | the design |
| `pyproject.toml`, `uv.lock` | the project, its tools, and their pinned versions |
| `.python-version` | the Python version uv uses (patch releases are taken as they come) |
| `AGENTS.md` | rules for coding agents working here |
| `.github/workflows/ci.yml` | CI |
| `renovate.json` | dependency updates |
