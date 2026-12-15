"""Notes about several projects: the projects a note lists, and what its copy in another project's folder is called."""

import hashlib
import re
from typing import NamedTuple

from memloft.index import frontmatter_lines
from memloft.projects import project_key
from memloft.versions import original_name


class Copy(NamedTuple):
    """What a copy's name says."""

    note: str  # the file name of the note it is a copy of
    tag: str  # of the project that note belongs to


def listed_projects(note: bytes) -> frozenset[str]:
    """The keys of the projects in a note's repos: field. Empty if it has none: then it is about its own project only.

    Read loosely: one value or a list, at the top level or directly under metadata:, as keys or as remotes' URLs.
    Claude and Claude Code both rewrite frontmatter in their own way."""
    if b"repos:" not in note:
        return frozenset()
    values: list[str] = []
    field: int | None = None  # how far repos: is indented, while its value goes on
    in_metadata = False
    indent: int | None = None  # of the keys directly under metadata:
    for line in frontmatter_lines(note):
        text = re.sub(r"(^|\s)#.*", "", line).strip()
        if not text:
            continue
        depth = len(line) - len(line.lstrip())
        if field is not None and (depth > field or (depth == field and text.startswith("-"))):
            values.append(text)
            continue
        field = None
        if depth == 0:
            in_metadata, indent = text == "metadata:", None
        elif in_metadata and indent is None:
            indent = depth
        if re.match(r"repos:(\s|$)", text) and (depth == 0 or (in_metadata and depth == indent)):
            field = depth
            values.append(text.removeprefix("repos:"))
    words = re.findall(r"[^\s,\[\]\"']+", " ".join(values))
    keys = (project_key(word) or project_key(f"https://{word}") for word in words)
    return frozenset(key for key in keys if key)


def tag(project: str) -> str:
    """What stands for a project in the names of its notes' copies: its name, for people, and a hash of its key."""
    name = re.sub(r"[^a-z0-9_-]", "-", project.rpartition("/")[2])
    return f"{name}-{hashlib.sha256(project.encode()).hexdigest()[:12]}"


def copy_name(note: str, tag: str) -> str:
    """The name of a note's copy in another project's folder: build.from-app-1f0c5a7e9b21.md for build.md.

    It never depends on what else is in the folder, so a copy is known for one even without the manifest. The second
    version in a conflict stays one: build.from-app-1f0c5a7e9b21.conflict-<hash>.md."""
    stem, rest = _split(note)
    return f"{stem}.from-{tag}{rest}"


def copy_of(name: str) -> Copy | None:
    """The other way around. None for a name that isn't a copy's."""
    stem, rest = _split(name)
    match = re.fullmatch(r"(.*)\.from-([a-z0-9_-]+-[0-9a-f]{12})", stem, re.DOTALL)
    return Copy(match[1] + rest, match[2]) if match else None


def _split(name: str) -> tuple[str, str]:
    """A note's name without its ending, and the ending: .md, or .conflict-<hash>.md for a second version."""
    stem = original_name(name).removesuffix(".md")
    return stem, name[len(stem) :]
