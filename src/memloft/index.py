"""MEMORY.md, Claude Code's index of a project's notes: one line per note, made from the note's own frontmatter."""

import json
import re
from collections.abc import Mapping
from pathlib import Path

from memloft import files
from memloft.allowlist import INDEX

# An index line, as Claude Code or memloft writes it: "- [title](note.md)", and maybe more. A link out of the folder
# isn't one.
ENTRY = re.compile(r"\s*[-*] \[[^\]]*\]\([^/\\]+?\.md\)")


def rebuild(folder: Path) -> bool:
    """Make a memory folder's MEMORY.md list the notes that are in the folder now. Returns whether it changed.

    A file that is right already isn't written: Claude Code would take it for changed. A folder with no notes gets no
    MEMORY.md, since that is how a sync knows a folder nobody has used from one whose notes were all deleted."""
    if not folder.is_dir():
        return False
    notes = {
        path.name: path.read_bytes()
        for path in folder.glob("*.md")
        if path.name.casefold() != INDEX.casefold() and path.is_file()
    }
    index = folder / INDEX
    old = index.read_bytes() if index.exists() else None
    if old is None and not notes:
        return False
    new = contents(notes, old or b"")
    if new == old:
        return False
    files.replace(index, new)
    return True


def contents(notes: Mapping[str, bytes], old: bytes = b"") -> bytes:
    """What MEMORY.md should hold. notes holds each note's file name and text; old is the MEMORY.md there is now.

    Its index lines are dropped and made again. Anything else in it is only there, not in a note, so it stays, above
    the list."""
    # surrogateescape gives back the same bytes, even those that aren't UTF-8
    lines = old.decode("utf-8", "surrogateescape").replace("\r\n", "\n").split("\n")
    kept = "\n".join(line for line in lines if not ENTRY.match(line)).strip("\n")
    entries = "".join(entry(name, note) + "\n" for name, note in sorted(notes.items()))
    parts = [kept + "\n" if kept.strip() else "", entries]
    return "\n".join(part for part in parts if part).encode("utf-8", "surrogateescape")


def entry(file: str, note: bytes) -> str:
    """A note's index line: its name and description, or its file's name if it doesn't say."""
    fields = frontmatter(note)
    # A ] would end the link's text early
    title = (fields.get("name") or file.removesuffix(".md")).replace("[", "(").replace("]", ")")
    description = fields.get("description")
    return f"- [{title}]({file})" + (f" — {description}" if description else "")


def frontmatter(note: bytes) -> dict[str, str]:
    """A note's top-level frontmatter fields, each as one line of text.

    Read loosely, not as YAML: Claude writes these by hand, and a description with a colon in it isn't valid YAML."""
    fields: dict[str, list[str]] = {}
    key = None
    for line in frontmatter_lines(note):
        field = re.match(r"([\w-]+):(?:\s+(.*))?$", line)
        if field:
            key = field[1]
            fields[key] = [field[2] or ""]
        elif key and line[:1] in (" ", "\t"):
            fields[key].append(line)  # the value goes on
    return {key: _text(parts) for key, parts in fields.items()}


def frontmatter_lines(note: bytes) -> list[str]:
    """The lines between the two --- at the start of a note, or none if it doesn't start that way."""
    lines = note.decode("utf-8-sig", "replace").replace("\r\n", "\n").split("\n")
    if lines[0].rstrip() != "---":
        return []
    for end, line in enumerate(lines[1:], start=1):
        if line.rstrip() == "---":
            return lines[1:end]
    return []  # the frontmatter never ends, so it isn't frontmatter


def _text(parts: list[str]) -> str:
    """A field's value, without YAML's quotes or the sign that a block of text follows."""
    if re.fullmatch(r"[|>][-+\d]*\s*", parts[0]):
        parts = parts[1:]
    text = " ".join(" ".join(parts).split())
    if len(text) > 1 and text[0] == text[-1] == '"':
        try:
            return " ".join(str(json.loads(text)).split())
        except ValueError:
            return text[1:-1]
    if len(text) > 1 and text[0] == text[-1] == "'":
        return text[1:-1].replace("''", "'")
    return text
