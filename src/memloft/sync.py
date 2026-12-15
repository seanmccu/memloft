"""Sync notes, and the user's own CLAUDE.md, between this machine and memloft's working copy of the memory repo.

Each file is compared three ways: this machine's copy, the repo's, and both as they were at the last sync (the
manifest). plan() decides and touches nothing; apply() carries a plan out. Neither runs git: the caller pulls first,
then commits and pushes, then saves the manifest.

A note that lists other projects (repos: in its frontmatter) is kept once in the repo, under its own project, and
copied into the folders of the others. A copy is compared with that one note the same way, so an edit to it goes back
there. Two things differ: deleting a copy doesn't delete the note, and a note that stops listing a project leaves its
folder.

Stopping at any point loses nothing. Until the manifest is saved, the next sync compares with the same last sync
again and finishes the work."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path

from memloft import files
from memloft.frontmatter import machines, with_machines
from memloft.index import rebuild
from memloft.manifest import Entries, Entry, Manifest, Pair
from memloft.notes import (
    LOOK_ALIKE,
    REPO_HOME,
    Snapshot,
    is_claude_md,
    look_alikes,
    memory_place,
    read,
    repo_folder,
    repo_path,
    stored_projects,
)
from memloft.sharing import copy_name, copy_of, listed_projects, tag
from memloft.versions import conflict_name, digest, original_name

UNKNOWN_COPY = "a copy of a note from a project that is neither in the memory repo nor on this machine"
# The files directly in ~/.claude
HOME = Pair("", REPO_HOME)


class Side(StrEnum):
    MACHINE = "machine"
    REPO = "repo"


@dataclass(frozen=True)
class Write:
    """One change to one file. None stands for no file. The name is the one in the project's folder on the machine: the
    repo has a copy's note under its own name, in its own project."""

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
    """What a sync did for one project. Names are those in the project's folders on this machine."""

    writes: tuple[Write, ...]
    conflicts: tuple[str, ...]  # notes that wait for consolidation, from earlier syncs too
    left_out: Mapping[str, str]
    busy: tuple[str, ...]  # notes that changed while the sync ran: the next sync takes them


class Stored:
    """The notes in the working copy of the memory repo, as each project sees them: its own, and other projects' under
    the names their copies have."""

    def __init__(self, repo: Path, projects: Iterable[str]) -> None:
        self._repo = repo
        self._tags = {tag(project): project for project in projects}
        self._read: dict[str, Snapshot] = {}

    def seen_by(self, project: str) -> Snapshot:
        """Every note in the repo, also those that aren't about the project: is_about() tells."""
        notes: dict[str, bytes] = {}
        left_out: dict[str, str] = {}
        for its_tag, origin in self._tags.items():
            if origin not in self._read:
                # The allowlist is written for ~/.claude, and the repo holds the same files
                self._read[origin] = read(self._repo / repo_folder(origin), memory_place(its_tag))
            found = self._read[origin]
            notes |= {copy_name(name, its_tag): note for name, note in found.notes.items()}
            left_out |= {copy_name(name, its_tag): reason for name, reason in found.left_out.items()}
            if origin == project:
                notes |= {name: note for name, note in found.notes.items() if not copy_of(name)}
                left_out |= found.left_out
        return Snapshot(notes, left_out)

    def origin(self, name: str) -> str | None:
        """The project a copy's note belongs to. None if the name isn't a copy's, or no project here has its tag."""
        copy = copy_of(name)
        return self._tags.get(copy.tag) if copy else None

    def path(self, project: str, name: str) -> Path:
        """Where the repo has the note that the project's folders have under this name."""
        copy = copy_of(name)
        return self._repo / (repo_path(self._tags[copy.tag], copy.note) if copy else repo_path(project, name))

    def changed(self, project: str, name: str) -> None:
        """Read the notes of the project this one belongs to again."""
        self._read.pop(self.origin(name) or project, None)


def sync_projects(
    claude_projects: Path, repo: Path, projects: Mapping[str, Sequence[str]], manifest: Manifest
) -> tuple[Manifest, dict[str, Result]]:
    """Sync the notes of every project on this machine. claude_projects is ~/.claude/projects, repo is the working copy
    of the memory repo, and projects holds each project's key and its folders in claude_projects: one per checkout on
    this machine.

    Returns the manifest to save once the push went through, and each project's result."""
    origins = {e.origin for entries in manifest.folders.values() for e in entries.values() if e.origin}
    stored = Stored(repo, sorted({*stored_projects(repo), *projects, *origins}))
    writes: dict[str, list[Write]] = {project: [] for project in projects}
    left_out: dict[str, dict[str, str]] = {project: {} for project in projects}
    busy: dict[str, set[str]] = {project: set() for project in projects}
    folders = [(project, folder) for project, its_folders in projects.items() for folder in its_folders]
    # What a later folder adds to the repo has to reach the earlier ones too
    for project, folder in [*folders, *folders[:-1]]:
        pair = Pair(memory_place(folder), repo_folder(project))
        memory = claude_projects / folder / "memory"
        last = manifest.entries(pair)
        todo = plan(_without_unknown_copies(read(memory, pair.machine), stored), stored.seen_by(project), last, project)
        paths = {
            Side.MACHINE: lambda name, memory=memory: memory / name,
            Side.REPO: lambda name, project=project: stored.path(project, name),
        }
        entries, done, skipped = apply(todo, paths, last)
        rebuild(memory)
        for write in done:
            if write.side is Side.REPO:
                stored.changed(project, write.name)
        entries = {name: replace(entry, origin=stored.origin(name)) for name, entry in entries.items()}
        manifest = manifest.updated(pair, entries)
        writes[project] += done
        left_out[project] |= todo.left_out
        busy[project] |= skipped
    conflicts: dict[str, set[str]] = {project: set() for project in projects}
    for project, folder in folders:
        conflicts[project] |= waiting_conflicts(manifest.entries(Pair(memory_place(folder), repo_folder(project))))
    return manifest, {
        project: Result(
            tuple(writes[project]), tuple(sorted(conflicts[project])), left_out[project], tuple(sorted(busy[project]))
        )
        for project in projects
    }


def sync_claude_md(claude: Path, repo: Path, manifest: Manifest) -> tuple[Manifest, Result]:
    """Sync the user's own CLAUDE.md. claude is ~/.claude, and repo is the working copy of the memory repo.

    Run it before sync_projects, which brings back the notes whose absence says that ~/.claude was started over.

    Returns the manifest to save once the push went through."""
    return sync_files(claude, repo, HOME, manifest, permits=is_claude_md, started_over=_started_over(claude, manifest))


def sync_files(
    folder: Path,
    repo: Path,
    pair: Pair,
    manifest: Manifest,
    *,
    permits: Callable[[str], bool],
    started_over: bool = False,
) -> tuple[Manifest, Result]:
    """Sync files that are compared like notes but have no index. folder is the one on this machine, pair says which
    one in the memory repo it goes with, and permits says, by name, which files in them to sync: the second versions
    that conflicts leave too.

    A file missing here was deleted, unless the folder is gone or was started_over: then it comes back.

    Returns the manifest to save once the push went through."""
    places = {Side.MACHINE: folder, Side.REPO: repo / pair.repo}
    machine, stored = (read(places[side], "", permits) for side in (Side.MACHINE, Side.REPO))
    missing = not machine.notes and not machine.left_out
    last = manifest.entries(pair)
    todo = plan(replace(machine, new=missing and (started_over or not folder.exists())), stored, last)
    entries, done, busy = apply(todo, {side: place.joinpath for side, place in places.items()}, last)
    conflicts = tuple(sorted(waiting_conflicts(entries)))
    return manifest.updated(pair, entries), Result(done, conflicts, todo.left_out, tuple(sorted(busy)))


def _started_over(claude: Path, manifest: Manifest) -> bool:
    """Whether every note that was ever synced is gone from ~/.claude. Then somebody deleted the folder, and Claude Code
    made it again: nobody chose to delete CLAUDE.md."""
    # The other folders in the manifest are checkouts, which say nothing about ~/.claude
    synced = [p.machine for p, entries in manifest.folders.items() if entries and p.machine.startswith("projects/")]
    return bool(synced) and all(read(claude / place, place).new for place in synced)


def is_about(project: str | None, name: str, note: bytes) -> bool:
    """Whether a note belongs in the project's folders under this name: all its own do, and copies of the notes that
    list it."""
    copy = copy_of(name)
    return copy is None or (project in listed_projects(note) and copy.tag != tag(project))


def plan(machine: Snapshot, repo: Snapshot, last: Entries, project: str | None = None) -> Plan:
    """What a sync has to do in one folder, given both sides now and what the manifest says about the last sync. project
    is the one the folder is for, if it holds notes."""
    if machine.new:
        # The folder was deleted, or Claude Code made it again. Nobody deleted the notes one by one: bring them back.
        last = {}
    here = machine.notes.keys() | last.keys()
    # A file left out of the repo wasn't read, so nothing says which projects it lists: it matters to a folder that has
    # a copy of it
    there = {name: reason for name, reason in repo.left_out.items() if not copy_of(name) or name in here}
    left_out = {**there, **machine.left_out}
    names = sorted((here | {n for n, note in repo.notes.items() if is_about(project, n, note)}) - left_out.keys())
    steps = {
        name: _copy_step(name, machine, repo, last, left_out, project)
        if copy_of(name)
        else _step(name, machine, repo, last, left_out)
        for name in names
    }
    for name in look_alikes({name for step in steps.values() for name in step.entries}):
        left_out[name] = LOOK_ALIKE
        steps.pop(name, None)
    return Plan(steps, left_out)


def apply(
    plan: Plan, paths: Mapping[Side, Callable[[str], Path]], last: Entries
) -> tuple[Entries, tuple[Write, ...], set[str]]:
    """Carry a plan out. paths says where each side has the file of a name.

    Returns the new manifest entries, the writes made, and the notes it left for the next sync because they changed
    after they were read."""
    entries = {name: entry for name, entry in last.items() if name in plan.left_out}
    done: list[Write] = []
    busy: set[str] = set()
    # Deletions first: where upper and lower case are the same, deleting Build.md after writing build.md would delete
    # the new file
    for name, step in sorted(plan.steps.items(), key=lambda item: _writes_a_file(item[1])):
        for write in step.writes:
            if not _carry_out(write, paths[write.side](write.name)):
                busy.add(name)
                break
            done.append(write)
        if name not in busy:
            entries |= step.entries
        elif name in last:
            entries[name] = last[name]
    return entries, tuple(done), busy


def waiting_conflicts(entries: Entries) -> set[str]:
    """The notes with a second version next to them, and those kept though one side, or this folder, deleted them."""
    return {original_name(name) for name, entry in entries.items() if entry.kept or original_name(name) != name}


def _step(name: str, machine: Snapshot, repo: Snapshot, last: Entries, left_out: Mapping[str, str]) -> Step:
    found, stored, entry = machine.notes.get(name), repo.notes.get(name), last.get(name)
    mine = _with_its_machines(found, stored, entry)
    ours, theirs = (None if note is None else digest(note) for note in (mine, stored))
    before = entry.digest if entry else None
    to_machine, to_repo = Write(Side.MACHINE, name, found, stored), Write(Side.REPO, name, stored, mine)
    restore = () if mine == found else (Write(Side.MACHINE, name, found, mine),)
    if ours == theirs:
        unchanged = entry if ours == before else None
        return Step(restore, {} if mine is None else {name: unchanged or _entry(mine)})
    if ours == before:
        return Step((to_machine,), {} if stored is None else {name: _entry(stored)})
    if theirs == before:
        return Step((*restore, to_repo), {} if mine is None else {name: _entry(mine)})

    # Both sides changed it since the last sync: a conflict
    if mine is None:
        assert stored is not None  # or ours == theirs
        return Step((to_machine,), {name: _entry(stored, kept=True)})
    if stored is None:
        return Step((*restore, to_repo), {name: _entry(mine, kept=True)})
    # The repo's version keeps the name, since other machines have it already. This machine's is safe under its own
    # name on both sides before its file is replaced.
    second = _second_name(name, mine, machine, repo, left_out)
    return Step(
        (Write(Side.MACHINE, second, None, mine), Write(Side.REPO, second, None, mine), to_machine),
        {name: _entry(stored), second: _entry(mine)},
    )


def _entry(note: bytes, kept: bool = False) -> Entry:
    return Entry(digest(note), kept, machines=machines(note) or ())


def _with_its_machines(note: bytes | None, stored: bytes | None, entry: Entry | None) -> bytes | None:
    """This machine's copy of a note, with its machine: field put back if it had one at the last sync and has none now:
    Claude can drop it while rewriting the note, and the note would then read as true on every machine.

    If the repo has the same note without the field, it was taken out there, and an earlier sync was cut short."""
    if note is None or entry is None or not entry.machines or machines(note) is not None:
        return note
    if stored is not None and digest(stored) == digest(note):
        return note
    return with_machines(note, entry.machines)


def _copy_step(
    name: str, machine: Snapshot, repo: Snapshot, last: Entries, left_out: Mapping[str, str], project: str | None
) -> Step:
    """_step() for a copy of another project's note."""
    mine, stored, entry = machine.notes.get(name), repo.notes.get(name), last.get(name)
    if mine is None and stored is not None and entry and digest(stored) == entry.digest:
        # Somebody deleted the copy. That can mean the note isn't about this project, or that it's wrong: which one is
        # for consolidation to settle. The copy comes back if the note changes.
        return Step((), {name: replace(entry, kept=True)})
    if mine is None and entry and entry.kept:
        last = {}  # flagged already, and the note has changed since: that settles it
    step = _step(name, machine, repo, last, left_out)

    # What the note says once that's done decides whether a copy stays here
    entries = dict(step.entries)
    writes: list[Write] = []
    removed: list[Write] = []  # last, once the repo has what was in them
    for write in step.writes:
        if write.side is Side.MACHINE and write.after is not None and not is_about(project, write.name, write.after):
            entries.pop(write.name, None)
            if write.before is not None:
                removed.append(replace(write, after=None))
        else:
            writes.append(write)
    if name in entries and mine is not None and all(write.side is Side.REPO for write in writes):
        if not is_about(project, name, mine):
            del entries[name]
            removed.append(Write(Side.MACHINE, name, mine, None))
    return Step((*writes, *removed), entries)


def _without_unknown_copies(machine: Snapshot, stored: Stored) -> Snapshot:
    """Leave out the copies whose note can't be found, since nothing says where a change to them would go."""
    unknown = {name: UNKNOWN_COPY for name in machine.notes if copy_of(name) and stored.origin(name) is None}
    notes = {name: note for name, note in machine.notes.items() if name not in unknown}
    return replace(machine, notes=notes, left_out={**machine.left_out, **unknown})


def _second_name(name: str, note: bytes, machine: Snapshot, repo: Snapshot, left_out: Mapping[str, str]) -> str:
    """A name for this machine's version that nothing else has. The same version saved earlier is reused."""
    for length in range(12, 65):
        second = conflict_name(name, note, length)
        held = {machine.notes.get(second, note), repo.notes.get(second, note)}
        if held == {note} and second not in left_out:
            return second
    raise AssertionError(f"no free name for a second version of {name}")


def _writes_a_file(step: Step) -> bool:
    return any(write.after is not None for write in step.writes)


def _carry_out(write: Write, path: Path) -> bool:
    """False if the file isn't what it was when the plan was made."""
    return files.replace_unchanged(path, write.before, write.after)
