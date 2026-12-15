"""What a note's frontmatter says, and the text after it.

Read loosely, not as YAML: Claude writes these by hand, and a description with a colon in it isn't valid YAML."""

import codecs
import json
import re


def fields(note: bytes) -> dict[str, str]:
    """A note's top-level frontmatter fields, each as one line of text."""
    return {key: _text(parts) for key, parts in _fields(note).items()}


def body(note: bytes) -> str:
    """What a note says after its frontmatter."""
    lines = note.removeprefix(codecs.BOM_UTF8).split(b"\n")
    closing = _closing(lines)
    return b"\n".join(lines if closing is None else lines[closing + 1 :]).decode("utf-8", "replace")


def _closing(lines: list[bytes]) -> int | None:
    """The line that ends the frontmatter. None if the note has none, or it never ends and so isn't frontmatter."""
    if lines[0].rstrip() != b"---":
        return None
    return next((n for n, line in enumerate(lines[1:], start=1) if line.rstrip() == b"---"), None)


def _fields(note: bytes) -> dict[str, list[str]]:
    """Each field that isn't indented: the rest of its line, then the lines that go on with its value."""
    lines = note.removeprefix(codecs.BOM_UTF8).split(b"\n")
    closing = _closing(lines)
    found: dict[str, list[str]] = {}
    key = None
    for line in [] if closing is None else lines[1:closing]:
        text = line.decode("utf-8", "replace").rstrip("\r")
        field = re.match(r"([\w-]+):(?:\s+(.*))?$", text)
        if field:
            key = field[1]
            found[key] = [field[2] or ""]
        elif key and text[:1] in (" ", "\t", "-"):  # YAML doesn't ask for a list's items to be indented
            found[key].append(text)
    return found


def _text(parts: list[str]) -> str:
    """A field's value as one line, without YAML's quotes or the sign that a block of text follows."""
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
