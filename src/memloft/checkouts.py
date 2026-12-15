"""Checkouts on this machine that Claude Code may not have opened yet."""

from collections.abc import Iterator
from pathlib import Path

# How far below a folder to look: enough for <host>/<owner>/<name>, with a group in between
DEPTH = 4


def find_checkouts(folder: Path, depth: int = DEPTH) -> Iterator[Path]:
    """The main checkouts in a folder, or the folder itself if it is one. Doesn't look inside a checkout, in hidden
    folders or through links."""
    # Claude Code names its folder after the path with links followed
    yield from _search(folder.resolve(), depth)


def _search(folder: Path, depth: int) -> Iterator[Path]:
    git = folder / ".git"
    if git.is_dir():
        yield folder
    # .git is a file in a worktree, which uses the main checkout's memory, and in a submodule
    elif depth and not git.exists():
        for inside in _folders(folder):
            yield from _search(inside, depth - 1)


def _folders(folder: Path) -> list[Path]:
    try:
        return sorted(
            path
            for path in folder.iterdir()
            if not path.name.startswith(".") and path.is_dir() and not path.is_symlink() and not path.is_junction()
        )
    except OSError:
        return []  # not ours to read
