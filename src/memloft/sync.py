"""Sync a project's notes between this machine and memloft's working copy of the memory repo.

Each note is compared three ways: this machine's copy, the repo's, and both as they were at the last sync (the
manifest). plan() decides and touches nothing; apply() carries a plan out. Neither runs git: the caller pulls first,
then commits and pushes, then saves the manifest.

Stopping at any point loses nothing. Until the manifest is saved, the next sync compares with the same last sync
again and finishes the work."""

import os
import re
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from memloft import files
from memloft.allowlist import INDEX, allowed
from memloft.manifest import Entries, Entry, Manifest, Pair
from memloft.notes import conflict_name, digest, original_name


class Side(StrEnum):
    MACHINE = "machine"
    REPO = "repo"


@dataclass(frozen=True)
class Snapshot:
    """The notes in one folder, as they were when it was read."""

    notes: Mapping[str, bytes]
    left_out: Mapping[str, str] = field(default_factory=dict)  # names memloft won't sync, and why
    new: bool = False  # no notes and no index: nobody has used this folder yet


@dataclass(frozen=True)
class Write:
    """One change to one file. None stands for no file."""

    side: Side
    name: str
    before: bytes | None
    after: bytes | None


@dataclass(frozen=True)
class Step:
    """Everything one note needs, and what the manifest says about it once that's done."""

    writes: tuple[Write, ...]
    entries: Entries


@dataclass(frozen=True)
class Plan:
    steps: Mapping[str, Step]
    left_out: Mapping[str, str]


@dataclass(frozen=True)
class Result:
    writes: tuple[Write, ...]
    conflicts: tuple[str, ...]  # notes that wait for consolidation, from earlier syncs too
    left_out: Mapping[str, str]
    busy: tuple[str, ...]  # notes that changed while the sync ran: the next sync takes them


def sync_project(
    claude: Path, repo: Path, project: str, folders: Sequence[str], manifest: Manifest
) -> tuple[Manifest, Result]:
    """Sync one project's notes. claude is ~/.claude, repo is the working copy of the memory repo, project is the
    project's key, and folders are the project's folders in ~/.claude/projects: one per checkout on this machine.

    Returns the manifest to save once the push went through."""
    writes: list[Write] = []
    conflicts: set[str] = set()  # the last pass sees every checkout's
    left_out: dict[str, str] = {}
    busy: set[str] = set()
    # What a later checkout adds to the repo has to reach the earlier ones too
    for folder in [*folders, *folders[:-1]]:
        pair = Pair(f"projects/{folder}/memory", f"claude-code/repos/{project}/memory")
        places = {Side.MACHINE: claude / pair.machine, Side.REPO: repo / pair.repo}
        machine, stored = (read(places[side], pair.machine) for side in (Side.MACHINE, Side.REPO))
        last = manifest.entries(pair)
        todo = plan(machine, stored, last)
        entries, done, skipped = apply(todo, places, last)
        manifest = manifest.updated(pair, entries)
        conflicts = waiting_conflicts(entries)
        writes += done
        left_out |= todo.left_out
        busy |= skipped
    return manifest, Result(tuple(writes), tuple(sorted(conflicts)), left_out, tuple(sorted(busy)))


def read(folder: Path, place: str) -> Snapshot:
    """The notes in a folder. place is where they belong in ~/.claude: only files the allowlist has there are opened.

    A note that can't be read is an error, since leaving it out would look like a deletion."""
    try:
        with os.scandir(folder) as found:
            entries = sorted(found, key=lambda entry: entry.name)
    except FileNotFoundError:
        return Snapshot({}, new=True)
    notes: dict[str, bytes] = {}
    left_out: dict[str, str] = {}
    for entry in entries:
        if not allowed(f"{place}/{entry.name}"):
            continue
        if not entry.is_file(follow_symlinks=False):
            left_out[entry.name] = "not a regular file"  # a link could lead to a file that isn't on the allowlist
        elif not _portable(entry.name):
            left_out[entry.name] = "Windows doesn't allow this name"
        else:
            notes[entry.name] = Path(entry.path).read_bytes()
    new = not notes and not left_out and all(entry.name != INDEX for entry in entries)
    return Snapshot(notes, left_out, new)


def plan(machine: Snapshot, repo: Snapshot, last: Entries) -> Plan:
    """What a sync has to do, given both sides now and what the manifest says about the last sync."""
    if machine.new:
        # The folder was deleted, or Claude Code made it again. Nobody deleted the notes one by one: bring them back.
        last = {}
    left_out = {**repo.left_out, **machine.left_out}
    names = sorted((machine.notes.keys() | repo.notes.keys() | last.keys()) - left_out.keys())
    steps = {name: _step(name, machine, repo, last, left_out) for name in names}
    # Two names only some systems tell apart would overwrite each other on the rest
    same = Counter(_folded(name) for name in {name for step in steps.values() for name in step.entries})
    for name in names:
        if same[_folded(name)] > 1:
            left_out[name] = "another note's name differs only in upper and lower case or in how accents are stored"
            del steps[name]
    return Plan(steps, left_out)


def apply(plan: Plan, places: Mapping[Side, Path], last: Entries) -> tuple[Entries, tuple[Write, ...], set[str]]:
    """Carry a plan out. Returns the new manifest entries, the writes made, and the notes it left for the next sync
    because they changed after they were read."""
    entries = {name: entry for name, entry in last.items() if name in plan.left_out}
    done: list[Write] = []
    busy: set[str] = set()
    # Deletions first: where upper and lower case are the same, deleting Build.md after writing build.md would delete
    # the new file
    for name, step in sorted(plan.steps.items(), key=lambda item: _writes_a_file(item[1])):
        for write in step.writes:
            if not _carry_out(write, places[write.side]):
                busy.add(name)
                break
            done.append(write)
        if name not in busy:
            entries |= step.entries
        elif name in last:
            entries[name] = last[name]
    return entries, tuple(done), busy


def waiting_conflicts(entries: Entries) -> set[str]:
    """The notes with a second version next to them, and those kept though one side deleted them."""
    return {original_name(name) for name, entry in entries.items() if entry.kept or original_name(name) != name}


def _step(name: str, machine: Snapshot, repo: Snapshot, last: Entries, left_out: Mapping[str, str]) -> Step:
    mine, stored, entry = machine.notes.get(name), repo.notes.get(name), last.get(name)
    ours, theirs = (None if note is None else digest(note) for note in (mine, stored))
    before = entry.digest if entry else None
    to_machine, to_repo = Write(Side.MACHINE, name, mine, stored), Write(Side.REPO, name, stored, mine)
    if ours == theirs:
        unchanged = entry if ours == before else None
        return Step((), {} if ours is None else {name: unchanged or Entry(ours)})
    if ours == before:
        return Step((to_machine,), {} if theirs is None else {name: Entry(theirs)})
    if theirs == before:
        return Step((to_repo,), {} if ours is None else {name: Entry(ours)})

    # Both sides changed it since the last sync: a conflict
    if mine is None or ours is None:
        assert theirs is not None  # or ours == theirs
        return Step((to_machine,), {name: Entry(theirs, kept=True)})
    if theirs is None:
        return Step((to_repo,), {name: Entry(ours, kept=True)})
    # The repo's version keeps the name, since other machines have it already. This machine's is safe under its own
    # name on both sides before its file is replaced.
    copy = _copy_name(name, mine, machine, repo, left_out)
    return Step(
        (Write(Side.MACHINE, copy, None, mine), Write(Side.REPO, copy, None, mine), to_machine),
        {name: Entry(theirs), copy: Entry(ours)},
    )


def _copy_name(name: str, note: bytes, machine: Snapshot, repo: Snapshot, left_out: Mapping[str, str]) -> str:
    """A name for this machine's version that nothing else has. The same version saved earlier is reused."""
    for length in range(12, 65):
        copy = conflict_name(name, note, length)
        held = {machine.notes.get(copy, note), repo.notes.get(copy, note)}
        if held == {note} and copy not in left_out:
            return copy
    raise AssertionError(f"no free name for a second version of {name}")


def _writes_a_file(step: Step) -> bool:
    return any(write.after is not None for write in step.writes)


def _carry_out(write: Write, folder: Path) -> bool:
    """False if the file isn't what it was when the plan was made."""
    path = folder / write.name
    try:
        now = path.read_bytes()
    except FileNotFoundError:
        now = None
    if now == write.after:
        return True
    if now != write.before:
        return False
    if write.after is None:
        path.unlink()
    else:
        files.replace(path, write.after)
    return True


def _folded(name: str) -> str:
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", name).casefold())


def _portable(name: str) -> bool:
    """Whether every system can have a file of this name. git on Windows can't check out a repo that holds another."""
    device = re.fullmatch(r"(con|prn|aux|nul|com[1-9]|lpt[1-9])", name.split(".")[0].rstrip(), re.IGNORECASE)
    return device is None and re.search(r'[<>:"|?*\\\x00-\x1f]', name) is None
