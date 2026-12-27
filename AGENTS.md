# Working on this repo

Rules for any coding agent changing this repo. `README.md` says what the project is, and
`CONTRIBUTING.md` how the repo is laid out.

## Build, test and lint

```
uv sync --locked
uv run --locked ruff check
uv run --locked ruff format --check
uv run --locked mypy
uv run --locked pytest
```

`pytest` also fails below 95% coverage. Add `--no-cov` when you run only some of the tests.

A change isn't done until all of these pass. CI runs them on every pull request; run them before you push.

## Code

- Python 3.12 or newer, fully typed: mypy runs in strict mode on `src/` and `tests/`.
- Every change in behavior comes with a test that fails without it.
- Keep functions small and side effects at the edges: the command line in `cli.py`, logic elsewhere, so tests
  need no terminal and no network. They do use real files and real git repos, in temporary folders: most of what can go
  wrong is there.
- Only `cli.py` prints (ruff's `T20` fails a `print` elsewhere), through three helpers: `_show` for a result, on standard
  output; `_message` for a message about the run, on standard error, as `memloft: error: ...`, `memloft: warning: ...`,
  `memloft: conflict: ...` or `memloft: ...`; and `_ask` for a question.
- A module logs through `logging.getLogger(__name__)`. Only `cli.py` starts the log (`RunLog` in `log.py`), and nothing
  else adds a handler. Every run writes one, and it can go with a bug report, so a line in it never holds the text of a
  note, a secret, or what a program is given, in its environment too, or prints. Only the error of a git or gh command
  that failed may be in it. A program that is run gets its line from `log.ran`. A result that the log may not have is
  printed with `_show(..., logged=False)`, and a text that can end up in an error, such as an agent's own words, goes to
  `log.hide` first.
- Standard library first. A new dependency goes through `uv add` (or `uv add --dev`), which pins it in `uv.lock`;
  say why it's needed in the pull request.

## Keep it reproducible

- Pin everything: dependencies through `uv.lock` (`exclude-newer` keeps them at least 14 days old), GitHub Actions
  by commit. `.python-version` names the Python version without the patch: patch releases are only fixes, and
  the checks depend on the tools in `uv.lock`, not on them.
- Don't edit `.github/workflows/`: the agents' GitHub Apps can't push workflow changes. If CI needs a change,
  say what and why in the pull request and the maintainer makes it.

## Never

- Commit secrets, keys, tokens or private data. CI runs a secret scan over the whole history, and a secret stays in
  the history even after a later commit removes it. Keep local secrets in `.env` (git-ignored).
- Push to `main` or merge your own pull request.

## Commits and pull requests

- One logical change per commit. The subject says what changed; the body says why and how it was checked.
- Commit with a GitHub noreply address: the history is public, and a squash merge copies a commit's author into it.
- No line that credits a tool, in a commit or a pull request: no "Generated with", and no `Co-authored-by` for an agent.
- Update `README.md`, `CONTRIBUTING.md` and the pages in `docs/` in the same change when commands, layout or behavior
  they describe change. The README links to files by their full URL, since PyPI shows it too.
- Write docs and messages in plain, direct language.

## Agent skills

- A skill for agents that work on this repo (the steps for one kind of task) goes in `.agents/skills/<name>/SKILL.md`,
  and links to the docs instead of repeating them.
- Claude Code reads only `.claude/skills/`, which holds a pointer to each. Write the pointers with
  `uv run --locked python tests/check_skills.py --fix`. `pytest` fails if one is missing or doesn't match.
