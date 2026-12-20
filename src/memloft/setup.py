"""Setting up a machine: memloft init and memloft join.

All the work happens in a draft of the working copy, which gets its real name as the last step. So a machine with a
working copy is set up, and one where init or join failed partway isn't: running it again finishes the job."""

from collections.abc import Callable, Sequence
from pathlib import Path

from memloft.git import GitError
from memloft.home import Home
from memloft.notes import Notes
from memloft.progress import CHECKING, CLONING, PUSHING, Step
from memloft.remote import url_problem
from memloft.settings import with_repo_url
from memloft.working_copy import LAYOUT_FILES, WorkingCopy, real_url

PrivacyCheck = Callable[[str], str | None]


class SetupError(Exception):
    """This machine can't be set up as asked. Nothing was changed."""


def init(
    home: Home,
    url: str,
    config: Path,
    *,
    machine: str,
    why_not_private: PrivacyCheck,
    gather: Callable[[], Notes],
    agents: Sequence[str] | None = None,
    step: Step = lambda _: None,
) -> Notes:
    """Set up the first machine: put memloft's layout and this machine's notes in the memory repo. Returns the notes.
    agents are those to name in the settings, if the user chose them now. step is called with what is done next."""
    step(CHECKING)
    new_config = _check(home, url, config, agents, why_not_private)
    step("reading this machine's notes")
    notes = gather()
    draft = WorkingCopy(home.repo_draft)
    step(CLONING)
    if not _was_pushed(draft, url):
        _start(draft, url, set_up=False)
        draft.commit({**LAYOUT_FILES, **notes.files}, "Set up the memory repo", machine)
        step(PUSHING)
        draft.push(why_not_private)
    _finish(home, draft, config, new_config)
    return notes


def join(
    home: Home,
    url: str,
    config: Path,
    *,
    why_not_private: PrivacyCheck,
    agents: Sequence[str] | None = None,
    step: Step = lambda _: None,
) -> None:
    """Add this machine to a memory repo another one set up. agents and step are as for init."""
    step(CHECKING)
    new_config = _check(home, url, config, agents, why_not_private)
    draft = WorkingCopy(home.repo_draft)
    step(CLONING)
    _start(draft, url, set_up=True)
    _finish(home, draft, config, new_config)


def _check(home: Home, url: str, config: Path, agents: Sequence[str] | None, why_not_private: PrivacyCheck) -> bytes:
    """Everything that can be refused before anything changes. Returns the settings file's new contents."""
    problem = url_problem(url)
    if problem:
        raise SetupError(problem)
    if home.repo.exists():
        raise SetupError(f"this machine is already set up, with {WorkingCopy(home.repo).url()}")
    new_config = with_repo_url(config, url, agents)
    problem = why_not_private(real_url(url))
    if problem:
        raise SetupError(problem)
    return new_config


def _was_pushed(draft: WorkingCopy, url: str) -> bool:
    """Whether an earlier init got as far as pushing this draft."""
    try:
        return draft.path.exists() and draft.url() == url and draft.has_layout() and draft.is_pushed()
    except GitError:
        return False  # a draft cut off halfway: start again


def _start(draft: WorkingCopy, url: str, *, set_up: bool) -> None:
    """Clone the memory repo, which has to be set_up already or not. If it isn't as it should be, the clone goes."""
    draft.delete()
    draft.clone(url)
    try:
        if draft.has_layout() and not set_up:
            raise SetupError("the memory repo is already set up: add this machine to it with memloft join")
        if set_up and not draft.has_layout():
            raise SetupError("the memory repo isn't set up yet: start it from this machine with memloft init")
    except (GitError, SetupError):
        draft.delete()
        raise


def _finish(home: Home, draft: WorkingCopy, config: Path, new_config: bytes) -> None:
    config.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    config.write_bytes(new_config)
    # One left from an earlier setup would make notes this repo never had look deleted
    home.manifest.unlink(missing_ok=True)
    draft.path.rename(home.repo)
