"""MEMORY.md, Claude Code's index of a project's notes: one line per note, made from the note's own frontmatter."""

import re
from collections.abc import Mapping
from pathlib import Path

from memloft import files
from memloft.allowlist import INDEX
from memloft.frontmatter import fields

# An index line, as Claude Code or memloft writes it: "- [title](note.md)", and maybe more. A link out of the folder
# isn't one.
ENTRY = re.compile(r"\s*[-*] \[[^\]]*\]\([^/\\]+?\.md\)")


def rebuild(folder: Path) -> bool:
    """Make a memory folder's MEMORY.md list the notes that are in the folder now. Returns whether it changed.

    A file that is right already isn't written: Claude Code would take it for changed. A folder with no notes gets no
    MEMORY.md, since that is how a sync knows a folder nobody has used from one whose notes were all deleted."""
    old, notes = _read(folder)
    new = _wanted(old, notes)
    if new is None or new == old:
        return False
    # Claude can have written to it since it was read. Then it stays as it is now, and the next sync lists the notes
    return files.replace_unchanged(folder / INDEX, old, new)


def has_own_text(folder: Path) -> bool:
    """Whether a folder's MEMORY.md says something that is in no note, besides titles."""
    index = folder / INDEX
    return index.exists() and any(line.strip() and not line.startswith("#") for line in _own_lines(index.read_bytes()))


def preview(folder: Path, before: Mapping[str, bytes], after: Mapping[str, bytes]) -> tuple[bytes | None, bytes | None]:
    """A folder's MEMORY.md now, and what rebuild would make it once the notes in before have become those in after."""
    old, notes = _read(folder)
    merged = {name: note for name, note in notes.items() if name not in before} | dict(after)
    # Like _read: only notes directly in the folder get a line, not notes in folders inside it
    return old, _wanted(old, {name: note for name, note in merged.items() if "/" not in name})


def _read(folder: Path) -> tuple[bytes | None, dict[str, bytes]]:
    """The MEMORY.md and the notes that are in a folder."""
    if not folder.is_dir():
        return None, {}
    notes = {
        path.name: path.read_bytes()
        for path in folder.glob("*.md")
        if path.name.casefold() != INDEX.casefold() and path.is_file()
    }
    index = folder / INDEX
    return index.read_bytes() if index.exists() else None, notes


def _wanted(old: bytes | None, notes: Mapping[str, bytes]) -> bytes | None:
    return None if old is None and not notes else contents(notes, old or b"")


def contents(notes: Mapping[str, bytes], old: bytes = b"") -> bytes:
    """What MEMORY.md should hold. notes holds each note's file name and text; old is the MEMORY.md there is now.

    Its index lines are dropped and made again. Anything else in it is only there, not in a note, so it stays, above
    the list."""
    kept = "\n".join(_own_lines(old)).strip("\n")
    entries = "".join(entry(name, note) + "\n" for name, note in sorted(notes.items()))
    parts = [kept + "\n" if kept.strip() else "", entries]
    return "\n".join(part for part in parts if part).encode("utf-8", "surrogateescape")


def _own_lines(index: bytes) -> list[str]:
    """The lines of a MEMORY.md that don't list a note."""
    # surrogateescape gives back the same bytes, even those that aren't UTF-8
    lines = index.decode("utf-8", "surrogateescape").replace("\r\n", "\n").split("\n")
    return [line for line in lines if not ENTRY.match(line)]


def entry(file: str, note: bytes) -> str:
    """A note's index line: its name and description, or its file's name if it doesn't say."""
    found = fields(note)
    # A ] would end the link's text early
    title = (found.get("name") or file.removesuffix(".md")).replace("[", "(").replace("]", ")")
    text = found.get("description")
    return f"- [{title}]({file})" + (f" — {text}" if text else "")
