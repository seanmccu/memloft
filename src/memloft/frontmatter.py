"""A note's frontmatter: its fields, and those that name things, such as the machines the note is true on.

Read loosely, not as YAML: Claude writes these by hand, and a description with a colon in it isn't valid YAML. Claude
Code also rewrites them, and can move a field under metadata: or turn one value into a list."""

import codecs
import json
import re
import textwrap

# One item of a list written as [a, "b", 'c']
_ITEM = re.compile(r""""(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^,\[\]"'\s][^,\[\]]*""")


def fields(note: bytes) -> dict[str, str]:
    """A note's top-level frontmatter fields, each as one line of text."""
    return {key: _text(parts) for key, parts in _note_fields(note).items()}


def machines(note: bytes) -> tuple[str, ...] | None:
    """The machines its machine: field says the note is true on. None if it has no such field.

    The field can be there and empty. That is how a user says the note is true everywhere after all."""
    return names(note, "machine")


def names(note: bytes, field: str) -> tuple[str, ...] | None:
    """What a field names, one thing or several, at the top level or under metadata:. None if the note hasn't got it."""
    top = _note_fields(note)
    under_metadata = _fields(textwrap.dedent("\n".join(top.get("metadata", [])[1:])).split("\n"))
    value = top.get(field, under_metadata.get(field))
    return None if value is None else _names(value)


def body(note: bytes) -> str:
    """What a note says after its frontmatter."""
    lines = note.removeprefix(codecs.BOM_UTF8).split(b"\n")
    closing = _closing(lines)
    return b"\n".join(lines if closing is None else lines[closing + 1 :]).decode("utf-8", "replace")


def with_machines(note: bytes, names: tuple[str, ...]) -> bytes:
    """The note with a machine: field added that names these machines. Every other byte stays as it is.

    The field goes under metadata:, where Claude Code would move it."""
    values = [json.dumps(name, ensure_ascii=False) for name in names]
    field = f"machine: {values[0] if len(values) == 1 else f'[{", ".join(values)}]'}".encode()
    bom = codecs.BOM_UTF8 if note.startswith(codecs.BOM_UTF8) else b""
    lines = note.removeprefix(bom).split(b"\n")
    end = b"\r" if lines[0].endswith(b"\r") else b""
    closing = _closing(lines)
    if closing is None:
        new, at = [b"---", b"metadata:", b"  " + field, b"---", b""], 0
    else:
        metadata = next((n for n in range(1, closing) if lines[n].startswith(b"metadata:")), None)
        if metadata is None:
            new, at = [b"metadata:", b"  " + field], closing
        elif lines[metadata].rstrip() == b"metadata:":
            following = lines[metadata + 1]
            indent = following[: len(following) - len(following.lstrip(b" "))] if following.strip() else b""
            new, at = [(indent or b"  ") + field], metadata + 1
        else:
            new, at = [field], closing  # metadata: has its value on the same line, so nothing can go under it
    return bom + b"\n".join([*lines[:at], *(line + end for line in new), *lines[at:]])


def _closing(lines: list[bytes]) -> int | None:
    """The line that ends the frontmatter. None if the note has none, or it never ends and so isn't frontmatter."""
    if lines[0].rstrip() != b"---":
        return None
    return next((n for n, line in enumerate(lines[1:], start=1) if line.rstrip() == b"---"), None)


def _note_fields(note: bytes) -> dict[str, list[str]]:
    lines = note.removeprefix(codecs.BOM_UTF8).split(b"\n")
    closing = _closing(lines)
    return (
        {} if closing is None else _fields([line.decode("utf-8", "replace").rstrip("\r") for line in lines[1:closing]])
    )


def _fields(lines: list[str]) -> dict[str, list[str]]:
    """Each field that isn't indented: the rest of its line, then the lines that go on with its value."""
    found: dict[str, list[str]] = {}
    key = None
    for line in lines:
        field = re.match(r"([\w-]+):(?:\s+(.*))?$", line)
        if field:
            key = field[1]
            found[key] = [field[2] or ""]
        elif key and line[:1] in (" ", "\t", "-"):  # YAML doesn't ask for a list's items to be indented
            found[key].append(line)
    return found


def _names(parts: list[str]) -> tuple[str, ...]:
    """A field's value as a list, whether it holds one value or several."""
    text = " ".join(parts).strip()
    if text.startswith("["):
        items = [[item] for item in _ITEM.findall(text)]
    else:
        items = [[item[1]] for part in parts[1:] if (item := re.match(r"\s*-\s+(.*)", part))] or [parts]
    return tuple(name for name in map(_text, items) if name not in ("", "~", "null"))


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
