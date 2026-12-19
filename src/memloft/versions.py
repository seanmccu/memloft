"""One memory note: when two copies count as the same, and what the second version in a conflict is called."""

import hashlib
import re

# Claude Code updates these under metadata: every time it writes a note, so they say nothing about what it holds
BOOKKEEPING = (b"originSessionId:", b"modified:")

_CONFLICT = re.compile(r"\.conflict-[0-9a-f]{12,64}(?=\.md$)")


def lf(text: bytes) -> bytes:
    """The text with Linux line endings, the only ones memloft syncs."""
    return text.replace(b"\r\n", b"\n")


def digest(note: bytes) -> str:
    """What a note is compared by: equal for two copies that differ only in line endings or Claude Code's
    bookkeeping."""
    return hashlib.sha256(_without_bookkeeping(lf(note))).hexdigest()


def conflict_name(name: str, note: bytes, length: int = 12) -> str:
    """The name that version of the note is kept under, next to the other: build.conflict-1f0c5a7e9b21.md for build.md.

    It comes from the contents, so every machine gives the same version the same name."""
    stem = original_name(name).removesuffix(".md")
    return f"{stem}.conflict-{hashlib.sha256(lf(note)).hexdigest()[:length]}.md"


def original_name(name: str) -> str:
    """build.md for build.conflict-1f0c5a7e9b21.md, and for build.md itself."""
    return _CONFLICT.sub("", name)


def _without_bookkeeping(note: bytes) -> bytes:
    lines = note.splitlines(keepends=True)
    if not lines or lines[0].rstrip() != b"---":
        return note
    kept = [lines[0]]
    in_metadata = False
    indent: int | None = None  # of the keys directly under metadata:
    for number, line in enumerate(lines[1:], start=1):
        if line.rstrip() == b"---":
            return b"".join(kept + lines[number:])
        text = line.lstrip(b" ")
        depth = len(line) - len(text)
        if depth == 0 and text.strip():
            in_metadata, indent = text.rstrip() == b"metadata:", None
        elif in_metadata and text.strip():
            indent = depth if indent is None else indent
            if depth == indent and text.startswith(BOOKKEEPING):
                continue
        kept.append(line)
    return note  # the frontmatter never ends, so it isn't frontmatter
