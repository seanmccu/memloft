"""Sync notes, and the user's own CLAUDE.md, between this machine and memloft's working copy of the memory repo.

Each file is compared three ways: this machine's copy, the repo's, and both as they were at the last sync (the
manifest). plan() decides and touches nothing; apply() carries a plan out. Neither runs git: the caller pulls first,
then commits and pushes, then saves the manifest.

A note that lists other projects (repos: in its frontmatter) is kept once in the repo, under its own project, and
copied into the folders of the others. A copy is compared with that one note the same way, so an edit to it goes back
there. Two things differ: deleting a copy doesn't delete the note, and a note that stops listing a project leaves its
folder.

Stopping at any point loses nothing. Until the manifest is saved, the next sync compares with the same last sync
again and finishes the work. Bringing back a folder that was deleted is the one case where that isn't enough: halfway,
the files still missing look deleted. A marker in the folder says they aren't, until all of them are back."""

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence, Set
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
    RESTORING,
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
    restores: bool = False  # brings back files that the manifest has, so they'd look deleted if it were cut short


@dataclass(frozen=True)
class Edits:
    """The files in one folder before and after a sync."""

    before: Mapping[str, bytes]
    after: Mapping[str, bytes]

    def differences(self) -> Iterator[tuple[str, bytes | None, bytes | None]]:
        """Each file that changes, with its text before and after. None stands for no file."""
        for name in sorted(self.before.keys() | self.after.keys()):
            before, after = self.before.get(name), self.after.get(name)
            if before != after:
                yield name, before, after


@dataclass(frozen=True)
class Preview:
    """What a sync would do, without doing it."""

    repo: Edits
    machine: Mapping[str, Edits]  # for each folder on this machine: "" is ~/.claude itself
    conflicts: tuple[str, ...]  # those it would leave, from earlier syncs too
    left_out: Mapping[str, str]
    held: frozenset[str]  # the files in repo that this machine has, be it as a copy in another project's folder
    offered: Mapping[str, bytes]  # what the repo has for the folders now, copies of other projects' notes included


@dataclass(frozen=True)
class Result:
    """What a sync did for one project. Names are those in the project's folders. A copy of another project's note is
    in this project's result for what happened to the copy, and in that one's for what happened to the note."""

    writes: tuple[Write, ...]
    conflicts: tuple[str, ...]  # notes that wait for consolidation, from earlier syncs too
    left_out: Mapping[str, str]
    busy: tuple[str, ...]  # notes that changed while the sync ran: the next sync takes them


class Stored:
    """The memory repo's notes as each project sees them: its own, and other projects' under the names their copies
    have."""

    def __init__(self, notes: Mapping[str, Snapshot]) -> None:
        """notes holds every project in the repo, and every other one this machine knows."""
        self.notes = dict(notes)
        self._tags = {tag(project): project for project in notes}

    def seen_by(self, project: str) -> Snapshot:
        """Every note in the repo, also those that aren't about the project: is_about() tells."""
        notes: dict[str, bytes] = {}
        left_out: dict[str, str] = {}
        for its_tag, origin in self._tags.items():
            found = self.notes[origin]
            notes |= {copy_name(name, its_tag): note for name, note in found.notes.items()}
            left_out |= {copy_name(name, its_tag): reason for name, reason in found.left_out.items()}
        own = self.notes[project]
        notes |= {name: note for name, note in own.notes.items() if not copy_of(name)}
        return Snapshot(notes, {**left_out, **own.left_out})

    def origin(self, name: str) -> str | None:
        """The project a copy's note belongs to. None if the name isn't a copy's, or no project here has its tag."""
        copy = copy_of(name)
        return self._tags.get(copy.tag) if copy else None

    def place(self, project: str, name: str) -> tuple[str, str]:
        """The project and the name under which the repo has the note that project's folders have under this name."""
        copy, origin = copy_of(name), self.origin(name)
        return (origin, copy.note) if copy and origin else (project, name)

    def update(self, project: str, name: str, note: bytes | None) -> None:
        """Take over a write to the repo. project and name are as in place()."""
        notes = {n: text for n, text in self.notes[project].notes.items() if n != name}
        if note is not None:
            notes[name] = note
        self.notes[project] = replace(self.notes[project], notes=notes)


def sync_projects(
    claude_projects: Path, repo: Path, projects: Mapping[str, Sequence[str]], manifest: Manifest
) -> tuple[Manifest, dict[str, Result]]:
    """Sync the notes of every project on this machine. claude_projects is ~/.claude/projects, repo is the working copy
    of the memory repo, and projects holds each project's key and its folders in claude_projects: one per checkout on
    this machine.

    Returns the manifest to save once the push went through, and each project's result. That can include a project that
    isn't on this machine, if a copy of its note was changed here."""
    stored = Stored(
        {
            project: read(repo / repo_folder(project), memory_place(tag(project)))
            for project in _known_projects(stored_projects(repo), projects, manifest)
        }
    )
    planner = _Planner(stored)
    writes: dict[str, list[Write]] = {project: [] for project in projects}
    left_out: dict[str, dict[str, str]] = {project: {} for project in projects}
    busy: dict[str, set[str]] = {project: set() for project in projects}
    for project, folder in passes(_folders(projects)):
        pair = _pair(project, folder)
        memory = claude_projects / folder / "memory"
        last = manifest.entries(pair)
        todo = planner.plan(project, folder, read(memory, pair.machine), last)
        paths = {
            Side.MACHINE: memory.joinpath,
            Side.REPO: lambda name, project=project: repo / repo_path(*stored.place(project, name)),
        }
        entries, done, skipped = apply(todo, paths, last)
        rebuild(memory)
        for write in done:
            owner = project
            if write.side is Side.REPO:
                owner, name = stored.place(project, write.name)
                stored.update(owner, name, write.after)
                write = replace(write, name=name)
            writes.setdefault(owner, []).append(write)
        manifest = manifest.updated(pair, _with_origins(entries, stored))
        left_out[project] |= todo.left_out
        busy[project] |= skipped
    return manifest, {
        project: Result(
            tuple(done),
            tuple(sorted(project_conflicts(project, projects.get(project, ()), manifest))),
            left_out.get(project, {}),
            tuple(sorted(busy.get(project, ()))),
        )
        for project, done in writes.items()
    }


def preview_projects(
    claude_projects: Path, notes: Mapping[str, Snapshot], projects: Mapping[str, Sequence[str]], manifest: Manifest
) -> dict[str, Preview]:
    """What sync_projects would do. notes is what the memory repo holds for every project in it."""
    known = _known_projects(notes, projects, manifest)
    stored = Stored({project: notes.get(project, Snapshot({})) for project in known})
    planner = _Planner(stored)
    before = {
        (project, folder): read(claude_projects / folder / "memory", memory_place(folder))
        for project, folder in _folders(projects)
    }
    machine = dict(before)
    left_out: dict[str, dict[str, str]] = {project: {} for project in projects}
    for project, folder in passes(_folders(projects)):
        pair, here = _pair(project, folder), (project, folder)
        last = manifest.entries(pair)
        todo = planner.plan(project, folder, machine[here], last)
        machine[here] = _once_done(todo, Side.MACHINE, machine[here])
        for step in todo.steps.values():
            for write in step.writes:
                if write.side is Side.REPO:
                    stored.update(*stored.place(project, write.name), write.after)
        manifest = manifest.updated(pair, _with_origins(_entries_once_done(todo, last), stored))
        left_out[project] |= todo.left_out

    held = {stored.place(project, name) for (project, _), found in before.items() for name in found.notes}
    previews = {}
    for project in [*projects, *(project for project in known if project not in projects)]:
        repo = Edits(planner.at_start.notes[project].notes, stored.notes[project].notes)
        if project not in projects and repo.before == repo.after:
            continue
        seen = planner.at_start.seen_by(project).notes
        previews[project] = Preview(
            repo,
            {
                folder: Edits(before[project, folder].notes, machine[project, folder].notes)
                for folder in projects.get(project, ())
            },
            tuple(sorted(project_conflicts(project, projects.get(project, ()), manifest))),
            left_out.get(project, {}),
            held=frozenset(name for owner, name in held if owner == project),
            offered={name: note for name, note in seen.items() if is_about(project, name, note)},
        )
    return previews


class _Planner:
    """Plans each folder in turn, and remembers what the memory repo held at the start: whatever was added to it since
    is lost if the push fails."""

    def __init__(self, stored: Stored) -> None:
        self._stored = stored
        self.at_start = Stored(stored.notes)
        self._unsent: dict[str, frozenset[str]] = {}  # for each folder

    def plan(self, project: str, folder: str, machine: Snapshot, last: Entries) -> Plan:
        machine = _without_unknown_copies(machine, self._stored)
        if folder not in self._unsent:
            self._unsent[folder] = _unsent_copies(machine, self.at_start.seen_by(project), last)
        return plan(machine, self._stored.seen_by(project), last, project, self._unsent[folder])


def _unsent_copies(machine: Snapshot, repo: Snapshot, last: Entries) -> frozenset[str]:
    """The copies with a text that the memory repo never had, as far as this machine knows."""
    unsent = set()
    for name in filter(copy_of, machine.notes):
        stored, entry = repo.notes.get(name), last.get(name)
        note = _with_its_machines(machine.notes[name], stored, entry)
        sent = {entry.digest if entry else None, digest(stored) if stored is not None else None}
        if note is not None and digest(note) not in sent:
            unsent.add(name)
    return frozenset(unsent)


def _known_projects(stored: Iterable[str], here: Iterable[str], manifest: Manifest) -> list[str]:
    """Every project in the memory repo or on this machine, and those the copies here came from."""
    origins = {entry.origin for entries in manifest.folders.values() for entry in entries.values() if entry.origin}
    return sorted({*stored, *here, *origins})


def _with_origins(entries: Entries, stored: Stored) -> Entries:
    return {name: replace(entry, origin=stored.origin(name)) for name, entry in entries.items()}


def project_conflicts(project: str, folders: Iterable[str], manifest: Manifest) -> set[str]:
    """The notes of a project that wait for consolidation. A note that was kept though one side deleted it is flagged
    only for the checkout where that came up, so every one is asked."""
    return {name for folder in folders for name in waiting_conflicts(manifest.entries(_pair(project, folder)))}


def _pair(project: str, folder: str) -> Pair:
    return Pair(memory_place(folder), repo_folder(project))


def _folders(projects: Mapping[str, Sequence[str]]) -> list[tuple[str, str]]:
    return [(project, folder) for project, folders in projects.items() for folder in folders]


def passes[T](folders: Sequence[T]) -> list[T]:
    """The order to sync folders in: what a later one adds to the repo has to reach the earlier ones too."""
    return [*folders, *folders[:-1]]


def sync_claude_md(claude: Path, repo: Path, manifest: Manifest) -> tuple[Manifest, Result]:
    """Sync the user's own CLAUDE.md. claude is ~/.claude, and repo is the working copy of the memory repo.

    Run it before sync_projects, which brings back the notes whose absence says that ~/.claude was started over. If it
    fails, don't go on to sync_projects.

    Returns the manifest to save once the push went through."""
    return sync_files(claude, repo, HOME, manifest, permits=is_claude_md, started_over=_started_over(claude, manifest))


def preview_claude_md(claude: Path, stored: Snapshot, manifest: Manifest) -> Preview:
    """What sync_claude_md would do. stored is what the memory repo holds of it."""
    started_over = _started_over(claude, manifest)
    return preview_files({HOME.machine: claude}, HOME.repo, stored, manifest, is_claude_md, started_over)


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
    last = manifest.entries(pair)
    todo = plan(_read_files(folder, permits, started_over), read(places[Side.REPO], "", permits), last)
    entries, done, busy = apply(todo, {side: place.joinpath for side, place in places.items()}, last)
    conflicts = tuple(sorted(waiting_conflicts(entries)))
    return manifest.updated(pair, entries), Result(done, conflicts, todo.left_out, tuple(sorted(busy)))


def preview_files(
    folders: Mapping[str, Path],
    repo: str,
    stored: Snapshot,
    manifest: Manifest,
    permits: Callable[[str], bool],
    started_over: bool,
) -> Preview:
    """What sync_files would do to each of these folders, which share one in the memory repo. They are named as in the
    manifest, and so is repo. stored is what that one holds."""
    machine = {name: _read_files(folder, permits, started_over) for name, folder in folders.items()}
    return _preview(machine, {name: Pair(name, repo) for name in folders}, stored, manifest)


def _preview(
    folders: Mapping[str, Snapshot], pairs: Mapping[str, Pair], stored: Snapshot, manifest: Manifest
) -> Preview:
    """What a sync would do to folders on this machine that share one in the memory repo."""
    machine, repo = dict(folders), stored
    left_out: dict[str, str] = {}
    for folder in passes(list(folders)):
        last = manifest.entries(pairs[folder])
        todo = plan(machine[folder], repo, last)
        machine[folder] = _once_done(todo, Side.MACHINE, machine[folder])
        repo = _once_done(todo, Side.REPO, repo)
        manifest = manifest.updated(pairs[folder], _entries_once_done(todo, last))
        left_out |= todo.left_out
    conflicts = {name for pair in pairs.values() for name in waiting_conflicts(manifest.entries(pair))}
    return Preview(
        Edits(stored.notes, repo.notes),
        {folder: Edits(folders[folder].notes, machine[folder].notes) for folder in machine},
        tuple(sorted(conflicts)),
        left_out,
        held=frozenset(name for found in folders.values() for name in found.notes),
        offered=stored.notes,
    )


def _read_files(folder: Path, permits: Callable[[str], bool], started_over: bool) -> Snapshot:
    found = read(folder, "", permits)
    missing = not found.notes and not found.left_out
    return replace(found, new=missing and (started_over or not folder.exists()))


def _started_over(claude: Path, manifest: Manifest) -> bool:
    """Whether every note that was ever synced is gone from ~/.claude. Then somebody deleted the folder, and Claude Code
    made it again: nobody chose to delete CLAUDE.md. Notes that a sync was still bringing back count as gone."""
    # The other folders in the manifest are checkouts, which say nothing about ~/.claude
    synced = [p.machine for p, entries in manifest.folders.items() if entries and p.machine.startswith("projects/")]
    found = [read(claude / place, place) for place in synced]
    return bool(found) and all(memory.new or memory.restoring for memory in found)


def is_about(project: str | None, name: str, note: bytes) -> bool:
    """Whether a note belongs in the project's folders under this name: all its own do, and copies of the notes that
    list it."""
    copy = copy_of(name)
    return copy is None or (project in listed_projects(note) and copy.tag != tag(project))


def plan(
    machine: Snapshot, repo: Snapshot, last: Entries, project: str | None = None, unsent: Set[str] = frozenset()
) -> Plan:
    """What a sync has to do in one folder, given both sides now and what the manifest says about the last sync. project
    is the one the folder is for, if it holds notes, and unsent names the copies in it with a text the memory repo never
    had."""
    lost: Set[str] = set()
    if machine.new or machine.restoring:
        # The folder was deleted, or Claude Code made it again. Nobody deleted the notes one by one: bring them back. If
        # an earlier sync was cut short doing that, a note here may be a new one, by someone who never saw the old one.
        lost, last = last.keys(), {}
    here = machine.notes.keys() | last.keys()
    # A file left out of the repo wasn't read, so nothing says which projects it lists: it matters to a folder that has
    # a copy of it
    there = {name: reason for name, reason in repo.left_out.items() if not copy_of(name) or name in here}
    left_out = {**there, **machine.left_out}
    names = sorted((here | {n for n, note in repo.notes.items() if is_about(project, n, note)}) - left_out.keys())
    steps = {
        name: _copy_step(name, machine, repo, last, left_out, project, unsent)
        if copy_of(name)
        else _step(name, machine, repo, last, left_out)
        for name in names
    }
    for name in look_alikes({name for step in steps.values() for name in step.entries}):
        left_out[name] = LOOK_ALIKE
        steps.pop(name, None)
    brought_back = {write.name for step in steps.values() for write in step.writes if write.side is Side.MACHINE}
    return Plan(steps, left_out, restores=not brought_back.isdisjoint(lost))


def apply(
    plan: Plan, paths: Mapping[Side, Callable[[str], Path]], last: Entries
) -> tuple[Entries, tuple[Write, ...], set[str]]:
    """Carry a plan out. paths says where each side has the file of a name.

    Returns the new manifest entries, the writes made, and the notes it left for the next sync because they changed
    after they were read."""
    entries = _left_out_entries(plan, last)
    done: list[Write] = []
    busy: set[str] = set()
    marker = paths[Side.MACHINE](RESTORING)
    if plan.restores:
        files.replace(marker, b"memloft is bringing back the files in this folder. The next sync finishes it.\n")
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
    # A busy note may be a new one that is in the way of the old one, which then isn't back yet
    if not busy:
        marker.unlink(missing_ok=True)
    return entries, tuple(done), busy


def _entries_once_done(plan: Plan, last: Entries) -> Entries:
    """The manifest entries once all of a plan is done."""
    entries = _left_out_entries(plan, last)
    for step in plan.steps.values():
        entries |= step.entries
    return entries


def _left_out_entries(plan: Plan, last: Entries) -> dict[str, Entry]:
    return {name: entry for name, entry in last.items() if name in plan.left_out}


def _once_done(plan: Plan, side: Side, snapshot: Snapshot) -> Snapshot:
    """What a folder holds once all of a plan is done."""
    notes = dict(snapshot.notes)
    for step in plan.steps.values():
        for write in step.writes:
            if write.side is side and write.after is not None:
                notes[write.name] = write.after
            elif write.side is side:
                notes.pop(write.name, None)
    return Snapshot(notes, snapshot.left_out)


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
    name: str,
    machine: Snapshot,
    repo: Snapshot,
    last: Entries,
    left_out: Mapping[str, str],
    project: str | None,
    unsent: Set[str],
) -> Step:
    """_step() for a copy of another project's note."""
    mine, stored, entry = machine.notes.get(name), repo.notes.get(name), last.get(name)
    if mine is None and stored is not None and entry and digest(stored) == entry.digest:
        # Somebody deleted the copy. That can mean the note isn't about this project, or that it's wrong: which one is
        # for consolidation to settle. The copy comes back if the note changes.
        return Step((), {name: replace(entry, kept=True, copy_deleted=True)})
    if mine is None and entry and entry.kept:
        last = {}  # flagged already, and the note has changed since: that settles it
    if mine is not None and entry and entry.copy_deleted:
        entry = replace(entry, kept=False, copy_deleted=False)  # somebody put it back
        last = {**last, name: entry}
    step = _step(name, machine, repo, last, left_out)
    if mine is not None and name in unsent and not is_about(project, name, mine):
        # It has to leave, but until the push goes through, this is the only place that has it for sure. The next sync
        # finds it unchanged and takes it away.
        whole = _with_its_machines(mine, stored, entry) or mine
        return Step(tuple(write for write in step.writes if write.side is Side.REPO), {name: _entry(whole)})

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
