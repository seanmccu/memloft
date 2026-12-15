"""What git says about the paths sessions started in."""

import os
import subprocess
from collections.abc import Iterable
from pathlib import Path

from memloft import files
from memloft.projects import Checkout, Location, Reason

# Set inside a git hook, where they would point git at the hook's repo instead of the folder asked about
HOOK_VARIABLES = {
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_NAMESPACE",
    "GIT_PREFIX",
}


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


def tracked(checkout: Path, names: Iterable[str]) -> set[str] | None:
    """Which of these files git has in its index, so the project's own commits carry them. None if checkout isn't one
    with files in it, such as a bare repo."""
    names = list(names)
    # icase: where upper and lower case are the same, a committed claude.local.md is the same file
    answer = _git(checkout, "ls-files", "-z", "--", *(f":(top,icase,literal){name}" for name in names))
    if answer is None or _git(checkout, "rev-parse", "--is-inside-work-tree") != "true":
        return None
    listed = {path.casefold() for path in answer.split("\0")}
    return {name for name in names if name.casefold() in listed}


def hide(checkout: Path, name: str, pattern: str | None = None) -> None:
    """Keep git add from taking a file memloft is about to create: unless the project or the user ignores it already,
    list it, or the pattern it is one of, in the checkout's own .git/info/exclude, which is never committed."""
    if _git(checkout, "check-ignore", "--quiet", "--", name) is not None:
        return
    answer = _git(checkout, "rev-parse", "--git-path", "info/exclude")
    if answer is None:
        raise GitError(f"git can't say where {checkout} keeps its list of ignored files")
    path = checkout / answer
    old = path.read_bytes() if path.exists() else b""
    newline = b"" if not old or old.endswith(b"\n") else b"\n"
    files.replace(path, old + newline + f"/{pattern or name}\n".encode())


def _git(folder: Path, *arguments: str) -> str | None:
    """What a git command prints, or None if it fails, as it does outside a checkout."""
    environ = {name: value for name, value in os.environ.items() if name not in HOOK_VARIABLES}
    try:
        done = subprocess.run(["git", "-C", str(folder), *arguments], capture_output=True, env=environ)
    except FileNotFoundError as e:
        raise GitError("git isn't installed, or isn't on the PATH") from e
    return os.fsdecode(done.stdout).rstrip("\r\n") if done.returncode == 0 else None
