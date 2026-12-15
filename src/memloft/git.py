"""What git says about the paths sessions started in."""

import os
import subprocess
from pathlib import Path

from memloft.projects import Checkout, Location, Reason

# Set inside a git hook, where they would point git at the hook's repo instead of the folder asked about
REPO_VARIABLES = {"GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR"}


class GitError(Exception):
    """git can't be run."""


def look(path: str) -> Location:
    """What is at path. If it is gone, the checkout around it is still found: a deleted worktree inside a checkout says
    where that checkout is."""
    here = Path(path)
    exists = here.is_dir()
    if not exists:
        around = next((parent for parent in here.parents if parent.is_dir()), None)
        if around is None:
            return Location(False, None)
        here = around
    answer = _git(here, "rev-parse", "--git-dir", "--git-common-dir", "--show-cdup")
    if answer is None:
        return Location(exists, None)
    # In a bare repo there is no third line
    git_dir, common_dir, up = [*answer.split("\n"), ""][:3]
    common = Path(os.path.normpath(here / common_dir))
    part = None
    if not os.path.samefile(here / git_dir, common):
        root, part = common.parent if common.name == ".git" else common, Reason.WORKTREE
    else:
        root = Path(os.path.normpath(here / up))
        if up:
            part = Reason.SUBFOLDER
    return Location(exists, Checkout(str(root), remote_url(here)), part)


def remote_url(checkout: Path) -> str | None:
    """The URL of origin, or of the only remote. With several and no origin, nothing says which one is the project."""
    remotes = (_git(checkout, "remote") or "").split()
    name = "origin" if "origin" in remotes else remotes[0] if len(remotes) == 1 else None
    return _git(checkout, "remote", "get-url", name) if name else None


def _git(folder: Path, *arguments: str) -> str | None:
    """What a git command prints, or None if it fails, as it does outside a checkout."""
    environ = {name: value for name, value in os.environ.items() if name not in REPO_VARIABLES}
    try:
        done = subprocess.run(["git", "-C", str(folder), *arguments], capture_output=True, env=environ)
    except FileNotFoundError as e:
        raise GitError("git isn't installed, or isn't on the PATH") from e
    return os.fsdecode(done.stdout).rstrip("\r\n") if done.returncode == 0 else None
