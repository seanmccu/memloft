"""Sync the user's own rules: the .md files in ~/.claude/rules and the folders in it, each compared like a note.

A rule that is a link, or is in a folder that is one, is left alone on both sides."""

from collections.abc import Iterable
from pathlib import Path

from memloft.agents import CLAUDE
from memloft.notes import LINK, NOT_UTF8, folded, folders_of, is_utf8, portable_path
from memloft.trees import Listing, Synced, Tree, walk

IN_A_LINK = "a folder it is in is a link, so something else manages it"
IN_A_FILE = "a file has the name of a folder it is in"
A_FOLDER = "a folder has the same name"


def _listing(folder: Path, synced: Synced) -> dict[str, bytes | None]:
    found: dict[str, bytes | None] = {}
    for name, entry in walk(folder):
        if not entry.is_file(follow_symlinks=False):
            found[name] = None
        else:
            found[name] = Path(entry.path).read_bytes() if synced(name) else b""
    return found


def _left_out(here: Listing, stored: Listing, last: Iterable[str], synced: Synced) -> dict[str, str]:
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
        if not is_utf8(name):
            return NOT_UTF8
        if not portable_path(name):
            return "Windows doesn't allow this name"
        return None

    names = {name for name in (*here, *stored, *last) if synced(name) or folded(name) in links}
    return {name: why for name in sorted(names) if (why := problem(name))}


RULES = Tree(CLAUDE, "rules", _listing, _left_out)
