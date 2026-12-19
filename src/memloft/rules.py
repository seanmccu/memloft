"""Sync the user's own rules: the .md files in ~/.claude/rules and the folders in it, each compared like a note.

A rule that is a link, or is in a folder that is one, is left alone on both sides."""

from collections.abc import Iterable
from pathlib import Path

from memloft.allowlist import allowed
from memloft.manifest import Pair
from memloft.notes import LINK, REPO_HOME, folded, folders_of, portable
from memloft.trees import Listing, Tree, walk

PAIR = Pair("rules", f"{REPO_HOME}/rules")

IN_A_LINK = "a folder it is in is a link, so something else manages it"
IN_A_FILE = "a file has the name of a folder it is in"
A_FOLDER = "a folder has the same name"


def _synced(name: str) -> bool:
    return allowed(f"{PAIR.machine}/{name}")


def _listing(folder: Path) -> dict[str, bytes | None]:
    found: dict[str, bytes | None] = {}
    for name, entry in walk(folder):
        if not entry.is_file(follow_symlinks=False):
            found[name] = None
        else:
            found[name] = Path(entry.path).read_bytes() if _synced(name) else b""
    return found


def _left_out(here: Listing, stored: Listing, last: Iterable[str]) -> dict[str, str]:
    """The rules that can't be synced, and every link. Names are compared as Windows and macOS do, where a link called
    Work is in the way of the rule work/style.md."""
    files = {folded(name) for side in (here, stored) for name in side}
    links = {folded(name) for side in (here, stored) for name, text in side.items() if text is None}
    folders = {folded(folder) for side in (here, stored) for name in side for folder in folders_of(name)}

    def problem(name: str) -> str | None:
        inside = {folded(folder) for folder in folders_of(name)}
        if folded(name) in links:
            return LINK
        if inside & links:
            return IN_A_LINK
        if inside & files:
            return IN_A_FILE
        if folded(name) in folders:
            return A_FOLDER
        # Windows drops a dot or space at the end of a folder's name
        if any(not portable(part) or part.endswith((".", " ")) for part in name.split("/")):
            return "Windows doesn't allow this name"
        return None

    names = {name for name in (*here, *stored, *last) if _synced(name) or folded(name) in links}
    return {name: why for name in sorted(names) if (why := problem(name))}


RULES = Tree(PAIR, _listing, _left_out)
