"""Writing files so that a crash leaves the old version or the new one, never half of one, and at any path length."""

import os
import sys
import tempfile
import time
from pathlib import Path

# On Windows, replacing a file that another process has open fails for a moment. Try again until the reader closes it.
REPLACE_SECONDS = 2.0
REPLACE_WAIT_SECONDS = 0.05


def any_length(path: Path) -> Path:
    """The same path, in a form that Windows takes at any length. Without it, a path over 260 characters looks like one
    that doesn't exist, unless the user turned that limit off. Claude Code's files can have longer ones.

    git and some other programs don't know this form, so it is only for opening files."""
    if sys.platform != "win32" or str(path).startswith("\\\\?\\"):
        return path
    full = os.path.abspath(path)
    return Path(f"\\\\?\\UNC\\{full[2:]}" if full.startswith("\\\\") else f"\\\\?\\{full}")


def is_a_link(path: Path) -> bool:
    # To Python, a junction is a folder like any other
    return path.is_symlink() or path.is_junction()


def replace(path: Path, content: bytes) -> None:
    """Write content to path, creating its folder if needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # Not named .md, so that neither Claude Code nor another sync takes a leftover for a note
    handle, name = tempfile.mkstemp(prefix=".memloft-", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        _replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _replace(temporary: Path, path: Path) -> None:
    """Replace path. On Windows another process can have it open for a moment, which refuses the replace, so try again
    until it closes it."""
    deadline = time.monotonic() + REPLACE_SECONDS
    while True:
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if sys.platform != "win32" or time.monotonic() >= deadline:
                raise
            time.sleep(REPLACE_WAIT_SECONDS)


def replace_unchanged(path: Path, before: bytes | None, after: bytes | None) -> bool:
    """Write after to path, or delete it, if it still holds before. None stands for no file. False if it holds
    something else, which is left as it is."""
    try:
        now = path.read_bytes()
    except FileNotFoundError:
        now = None
    if now == after:
        return True
    if now != before:
        return False
    if after is None:
        path.unlink()
    else:
        replace(path, after)
    return True
