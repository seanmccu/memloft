"""The notes Claude Code keeps for each project on this machine, the user's own CLAUDE.md, and where each goes in the
memory repo."""

import os
import posixpath
import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from memloft.agents import CLAUDE, Folder
from memloft.allowlist import INDEX, allowed
from memloft.files import is_a_link
from memloft.versions import lf, original_name

REPOS = CLAUDE.repo_projects
# Where the files directly in ~/.claude go
REPO_HOME = CLAUDE.repo_home

LINK = "it is a link, so something else manages it"
IN_A_LINK = "a folder it is in is a link, so something else manages it"
IN_A_FILE = "a file has the name of a folder it is in"
A_FOLDER = "a folder has the same name"
NOT_MD = "its name doesn't end in .md"
NOT_UTF8 = "its name isn't UTF-8"
LOOK_ALIKE = "another file's name differs only in upper and lower case or in how accents are stored"

# Files nobody put there: what macOS and Windows make by themselves, and what a memloft that was cut off left
LITTER = re.compile(r"\.ds_store|desktop\.ini|thumbs\.db|\.memloft-.*\.tmp", re.IGNORECASE)

# In a folder while a sync brings its files back. Left there, it says that the sync was cut short.
RESTORING = ".memloft-restoring"


@dataclass(frozen=True)
class Notes:
    files: dict[str, bytes]  # each note's path in the memory repo, and its text, with Linux line endings

    @property
    def projects(self) -> int:
        return len({path.partition("/memory/")[0] for path in self._notes})

    @property
    def count(self) -> int:
        return len(self._notes)

    @property
    def has_claude_md(self) -> bool:
        return f"{REPO_HOME}/CLAUDE.md" in self.files

    @property
    def _notes(self) -> list[str]:
        return [path for path in self.files if path.startswith(f"{REPOS}/")]


@dataclass(frozen=True)
class Snapshot:
    """The notes in one folder, as they were when it was read."""

    notes: Mapping[str, bytes]
    left_out: Mapping[str, str] = field(default_factory=dict)  # names memloft won't sync, and why
    new: bool = False  # no notes and no index: nobody has used this folder yet
    restoring: bool = False  # a sync that was bringing its notes back was cut short
    # Entries in the way of notes under them, and why those notes are left out
    blockers: Mapping[str, str] = field(default_factory=dict)


def project_folder(project: str) -> str:
    """Everything the memory repo holds for a project."""
    return f"{REPOS}/{project}"


def repo_folder(project: str) -> str:
    return f"{project_folder(project)}/memory"


def repo_path(project: str, note: str) -> str:
    return f"{repo_folder(project)}/{note}"


def memory_place(folder: str) -> str:
    """A project folder's memory, relative to ~/.claude."""
    return f"projects/{folder}/memory"


def gather(claude_projects: Path, projects: Mapping[str, Iterable[str]]) -> Notes:
    """Every project's notes. projects holds each project's key and its folders in claude_projects.

    A note that two folders of one project hold different versions of isn't in it: a sync can keep both."""
    versions: dict[str, set[bytes]] = {}
    left_out: set[str] = set()
    for project, folders in projects.items():
        names: set[str] = set()
        for folder in without_links(claude_projects, folders):
            found = read(claude_projects / folder / "memory", memory_place(folder), nested=True)
            names |= found.notes.keys()
            left_out |= {repo_path(project, name) for name in found.left_out}
            for name, text in found.notes.items():
                versions.setdefault(repo_path(project, name), set()).add(lf(text))
        left_out |= {repo_path(project, name) for name in look_alikes(names)}
    return Notes(
        {path: next(iter(texts)) for path, texts in versions.items() if len(texts) == 1 and path not in left_out}
    )


def without_links(claude_projects: Path, folders: Iterable[str]) -> list[str]:
    """The project folders whose memory isn't a link. What a link leads to isn't the project's to sync."""
    return [folder for folder in folders if not is_a_link(claude_projects / folder / "memory")]


def not_notes(memory: Path) -> dict[str, str]:
    """What is in a project's memory folder or its folders but isn't a note, and why it isn't synced. MEMORY.md isn't
    one of them, and neither is what a program leaves there."""
    if not memory.is_dir():
        return {}
    from memloft.trees import walk

    found: dict[str, str] = {}
    for name, entry in walk(memory):
        if any(part.startswith(".") or LITTER.fullmatch(part) for part in name.split("/")):
            continue
        path = Path(entry.path)
        if is_a_link(path):
            found[name] = LINK
        elif not entry.is_file(follow_symlinks=False):
            found[name] = "not a regular file"
        elif not is_utf8(name):
            found[name] = NOT_UTF8
        elif not portable_path(name):
            found[name] = "Windows doesn't allow this name"
        elif not name.endswith(".md"):
            found[name] = NOT_MD
    return found


def with_claude_md(notes: Notes, claude: Path) -> Notes:
    """The notes, and the user's own CLAUDE.md. claude is ~/.claude."""
    found = read(claude, "", is_claude_md)
    return Notes(notes.files | {f"{REPO_HOME}/{name}": lf(text) for name, text in found.notes.items()})


def is_claude_md(path: str) -> bool:
    """Whether a path in ~/.claude is the user's own CLAUDE.md, or a second version of it from a conflict."""
    return is_own_file(CLAUDE, path)


def is_own_file(folder: Folder, path: str) -> bool:
    """Whether a path in a folder that agents read is the user's own instructions, or a second version of them."""
    return original_name(path) == folder.file and allowed(path, folder)


def read(
    folder: Path,
    place: str,
    permits: Callable[[str], bool] = allowed,
    links: Collection[str] = (),
    *,
    nested: bool = False,
) -> Snapshot:
    """The notes in a folder, or other files that sync like them. place is where they belong in ~/.claude: only files
    that permits accepts there, by default those on the allowlist, are opened. links names those that git has as links
    though they can look like files here. With nested, the files in folders inside it too, by their path in it.

    A note that can't be read is an error, since leaving it out would look like a deletion."""
    if nested:
        return _read_nested(folder, place, permits, links)
    try:
        with os.scandir(folder) as entries:
            found = [(entry.name, entry) for entry in sorted(entries, key=lambda entry: entry.name)]
    except FileNotFoundError:
        return Snapshot({}, new=True)
    texts = {
        name: Path(entry.path).read_bytes() if entry.is_file(follow_symlinks=False) and name not in links else None
        for name, entry in found
        if permits(posixpath.join(place, name))
    }
    names = {name for name, _ in found}
    snapshot = sort_out(texts, place, permits, new=not texts and INDEX not in names)
    return replace(snapshot, restoring=RESTORING in names)


def _read_nested(folder: Path, place: str, permits: Callable[[str], bool], links: Collection[str]) -> Snapshot:
    from memloft.trees import walk

    try:
        found = list(walk(folder, folders=True))
    except FileNotFoundError:
        return Snapshot({}, new=True)
    walked = {name: entry for name, entry in found}
    linked = {folded(link) for link in links}
    all_names = sorted(set(walked) | set(links))
    kinds: dict[str, str] = {}
    paths: dict[str, str] = {}
    for name in all_names:
        entry = walked.get(name)
        if folded(name) in linked or entry is None:
            kinds[name] = "link"
        elif is_a_link(Path(entry.path)):
            kinds[name] = "link"
        elif entry.is_dir():
            if permits(posixpath.join(place, name)):
                kinds[name] = "folder"
        elif entry.is_file(follow_symlinks=False):
            kinds[name] = "file"
            paths[name] = entry.path
        else:
            kinds[name] = "other"
    blockers: dict[str, str] = {}
    for name, kind in kinds.items():
        key = folded(name)
        current = blockers.get(key)
        if current is None or _BLOCKER_PRIORITY[kind] < _BLOCKER_PRIORITY[current]:
            blockers[key] = kind
    texts: dict[str, bytes | None] = {}
    for name, kind in kinds.items():
        if kind != "file":
            texts[name] = None
            continue
        in_the_way = any(folded(folder) in blockers for folder in folders_of(name))
        if not in_the_way and permits(posixpath.join(place, name)):
            texts[name] = Path(paths[name]).read_bytes()
        else:
            texts[name] = b""
    present = any(permits(posixpath.join(place, name)) for name in all_names)
    snapshot = sort_out(texts, place, permits, new=not present and INDEX not in all_names, kinds=kinds, nested=True)
    return replace(snapshot, restoring=RESTORING in all_names)


_BLOCKER_PRIORITY = {"link": 0, "file": 1, "folder": 2, "other": 2}


def _descendant_reason(kind: str) -> str:
    if kind == "link":
        return IN_A_LINK
    if kind == "file":
        return IN_A_FILE
    return "not a regular file"


def _in_the_way(name: str, blockers: Mapping[str, str]) -> str | None:
    for folder in folders_of(name):
        why = blockers.get(folded(folder))
        if why is not None:
            return why
    return None


def sort_out(
    texts: Mapping[str, bytes | None],
    place: str,
    permits: Callable[[str], bool] = allowed,
    *,
    new: bool = False,
    kinds: Mapping[str, str] | None = None,
    nested: bool = False,
) -> Snapshot:
    """Which of the files in a folder memloft syncs. None stands for something that isn't a regular file. With nested,
    entries not on the allowlist can be in the way of notes under them."""
    notes: dict[str, bytes] = {}
    left_out: dict[str, str] = {}
    if not nested:
        for name, text in texts.items():
            if not permits(posixpath.join(place, name)):
                continue
            if text is None:
                left_out[name] = "not a regular file"  # a link could lead to a file that isn't on the allowlist
            elif not is_utf8(name):
                left_out[name] = NOT_UTF8
            elif not portable_path(name):
                left_out[name] = "Windows doesn't allow this name"
            else:
                notes[name] = text
        return Snapshot(notes, left_out, new)
    if kinds is None:
        kinds = {name: "file" if text is not None else "link" for name, text in texts.items()}
        inferred: dict[str, bytes | None] = {}
        for name in texts:
            for folder in folders_of(name):
                if folder not in kinds and permits(posixpath.join(place, folder)):
                    kinds[folder] = "folder"
                    inferred[folder] = None
        if inferred:
            texts = {**texts, **inferred}
    blocker_kinds: dict[str, str] = {}
    for name, kind in kinds.items():
        key = folded(name)
        current = blocker_kinds.get(key)
        if current is None or _BLOCKER_PRIORITY[kind] < _BLOCKER_PRIORITY[current]:
            blocker_kinds[key] = kind
    blockers = {name: _descendant_reason(kind) for name, kind in kinds.items()}
    blocker_reasons = {name: _descendant_reason(kind) for name, kind in blocker_kinds.items()}
    for name in sorted(texts):
        kind = kinds.get(name, "file" if texts[name] is not None else "link")
        text = texts[name]
        permitted = permits(posixpath.join(place, name))
        skip = any(part.startswith(".") or LITTER.fullmatch(part) for part in name.split("/"))
        if kind == "link":
            reason = "not a regular file" if permitted else None if skip else LINK
        elif kind in ("folder", "other"):
            reason = None if skip and not permitted else "not a regular file"
        elif kind == "file":
            if permitted:
                if not is_utf8(name):
                    reason = NOT_UTF8
                elif not portable_path(name):
                    reason = "Windows doesn't allow this name"
                else:
                    reason = None
            elif skip:
                reason = None
            elif not is_utf8(name):
                reason = NOT_UTF8
            elif not portable_path(name):
                reason = "Windows doesn't allow this name"
            elif not name.endswith(".md"):
                reason = NOT_MD
            else:
                reason = None  # MEMORY.md, the index
        else:
            reason = None
        in_the_way = _in_the_way(name, blocker_reasons)
        if permitted:
            if in_the_way is not None:
                left_out[name] = in_the_way
            elif reason is not None:
                left_out[name] = reason
            else:
                assert text is not None
                notes[name] = text
        elif reason is not None:
            left_out[name] = in_the_way or reason
    return Snapshot(notes, left_out, new, blockers=blockers)


def link_at(path: str, links: Iterable[str]) -> str | None:
    """Which of links is at a path in the memory repo, or at a folder it is in. Names are compared as Windows and macOS
    do, where a link called Memory is in the way of memory/build.md."""
    path = posixpath.normpath(path)
    places = {folded(place) for place in (path, *folders_of(path))}
    return next((link for link in links if folded(link) in places), None)


def links_in(folder: str, links: Iterable[str]) -> set[str]:
    """Those of links that are in a folder of the memory repo, by their path in it."""
    return {link.removeprefix(f"{folder}/") for link in links if link.startswith(f"{folder}/")}


def look_alikes(names: Iterable[str]) -> set[str]:
    """The names only some systems tell apart, or with a folder in them whose name is like that. On the rest, their
    files would overwrite each other, or end up in one folder."""
    names = set(names)
    spellings: defaultdict[str, set[str]] = defaultdict(set)
    for name in names:
        for path in (name, *folders_of(name)):
            spellings[folded(path)].add(path)
    return {name for name in names if any(len(spellings[folded(path)]) > 1 for path in (name, *folders_of(name)))}


def folders_of(name: str) -> list[str]:
    """The folders a file is in: a and a/b for a/b/c.md."""
    return [name[:at] for at, letter in enumerate(name) if letter == "/"]


def folded(name: str) -> str:
    """The same for two names that Windows or macOS doesn't tell apart."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", name).casefold())


def is_utf8(name: str) -> bool:
    """Whether a name is UTF-8 text. On Linux a file's name can be any bytes, and Python reads those that aren't UTF-8
    with surrogateescape. Such a name is left out: the manifest is saved as UTF-8, and Windows can't have it."""
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def portable(name: str) -> bool:
    """Whether every system can have a file of this name. git on Windows can't check out a repo that holds another."""
    device = re.fullmatch(r"(con|prn|aux|nul|com[1-9]|lpt[1-9])", name.split(".")[0].rstrip(), re.IGNORECASE)
    return device is None and re.search(r'[<>:"|?*\\\x00-\x1f]', name) is None


def portable_path(path: str) -> bool:
    """Whether every system can have each folder in a path, and the file or folder at its end. Windows drops a dot or
    space at the end of a folder's name."""
    return all(portable(part) and not part.endswith((".", " ")) for part in path.split("/"))
