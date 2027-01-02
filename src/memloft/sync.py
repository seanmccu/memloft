"""Sync a project's notes, and the user's own instructions, between this machine and memloft's working copy of the
memory repo.

Each file is compared three ways: this machine's copy, the repo's, and both as they were at the last sync (the
manifest). plan() decides and touches nothing; apply() carries a plan out. Neither runs git or saves the manifest:
machine_sync.py pulls first, and then commits, pushes and saves.

Stopping at any point loses nothing. Until the manifest is saved, the next sync compares with the same last sync
again and finishes the work. Bringing back a folder that was deleted is the one case where that isn't enough: halfway,
the files still missing look deleted. A marker in the folder says they aren't, until all of them are back."""

from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence, Set
from contextlib import suppress
from dataclasses import dataclass, replace
from enum import StrEnum
from functools import partial
from pathlib import Path

from memloft import cloud_memory, files
from memloft.agents import CLAUDE, Folder
from memloft.allowlist import INDEX
from memloft.files import is_a_link
from memloft.index import has_own_text, rebuild
from memloft.manifest import Entries, Entry, Manifest, Pair, home_pair
from memloft.notes import (
    IN_A_FILE,
    IN_A_LINK,
    LINK,
    LOOK_ALIKE,
    RESTORING,
    Snapshot,
    folded,
    folders_of,
    is_own_file,
    links_in,
    look_alikes,
    memory_place,
    not_notes,
    read,
    repo_folder,
    without_links,
)
from memloft.versions import conflict_name, digest, lf, original_name, recorded_by_0_2

OWN_TEXT = "some of its text is in no note, and stays on this machine"


class Side(StrEnum):
    MACHINE = "machine"
    REPO = "repo"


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
    machine: Mapping[str, Edits]  # for each folder on this machine
    conflicts: tuple[str, ...]  # those it would leave, from earlier syncs too
    left_out: Mapping[str, str]
    # What the memory repo holds now, if repo.before has what other folders on this machine put there first
    held: Mapping[str, bytes] | None = None


@dataclass(frozen=True)
class Result:
    writes: tuple[Write, ...]
    conflicts: tuple[str, ...]  # notes that wait for consolidation, from earlier syncs too
    left_out: Mapping[str, str]
    busy: tuple[str, ...]  # notes that changed while the sync ran: the next sync takes them


def sync_project(
    claude_projects: Path,
    repo: Path,
    project: str,
    folders: Sequence[str],
    manifest: Manifest,
    links: Collection[str] = (),
) -> tuple[Manifest, Result]:
    """Sync one project's notes. claude_projects is ~/.claude/projects, repo is the working copy of the memory repo,
    project is the project's key, and folders are the project's folders in claude_projects: one per checkout on this
    machine. links are the memory repo's, from WorkingCopy.links(). The project's folder there may not be behind one.

    Returns the manifest to save once the push went through."""
    writes: list[Write] = []
    left_out = _not_synced(claude_projects, folders)
    busy: set[str] = set()
    for folder in passes(without_links(claude_projects, folders)):
        pair = _pair(project, folder)
        places = {Side.MACHINE: claude_projects / folder / "memory", Side.REPO: repo / pair.repo}
        machine = read(places[Side.MACHINE], pair.machine, nested=True)
        stored = read(places[Side.REPO], pair.machine, links=links_in(pair.repo, links), nested=True)
        last = manifest.entries(pair)
        todo = plan(machine, stored, last)
        entries, done, skipped = apply(todo, places, last)
        rebuild(places[Side.MACHINE])
        manifest = manifest.updated(pair, entries)
        writes += done
        left_out |= todo.left_out
        busy |= skipped
    conflicts = tuple(sorted(project_conflicts(project, folders, manifest)))
    return manifest, Result(tuple(writes), conflicts, left_out, tuple(sorted(busy)))


def preview_project(
    claude_projects: Path, stored: Snapshot, project: str, folders: Sequence[str], manifest: Manifest
) -> Preview:
    """What sync_project would do. stored is what the memory repo holds for the project."""
    own = without_links(claude_projects, folders)
    machine = {folder: read(claude_projects / folder / "memory", memory_place(folder), nested=True) for folder in own}
    found = preview(machine, {folder: _pair(project, folder) for folder in own}, stored, manifest)
    return replace(found, left_out={**_not_synced(claude_projects, folders), **found.left_out})


def _not_synced(claude_projects: Path, folders: Sequence[str]) -> dict[str, str]:
    """What is in a project's memory folders besides notes, and why it isn't synced. "" is a whole folder."""
    own = without_links(claude_projects, folders)
    left_out = {} if len(own) == len(folders) else {"": LINK}
    for folder in own:
        memory = claude_projects / folder / "memory"
        left_out |= not_notes(memory) | ({INDEX: OWN_TEXT} if has_own_text(memory) else {})
    return left_out


def preview(
    folders: Mapping[str, Snapshot], pairs: Mapping[str, Pair], stored: Snapshot, manifest: Manifest
) -> Preview:
    """What a sync would do to folders on this machine that share one in the memory repo."""
    return foresee(folders, pairs, stored, manifest)[0]


def foresee(
    folders: Mapping[str, Snapshot], pairs: Mapping[str, Pair], stored: Snapshot, manifest: Manifest
) -> tuple[Preview, Manifest]:
    """What preview says, and the manifest there would be after it."""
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
    found = Preview(
        Edits(stored.notes, repo.notes),
        {folder: Edits(folders[folder].notes, machine[folder].notes) for folder in machine},
        tuple(sorted(conflicts)),
        left_out,
    )
    return found, manifest


def project_conflicts(project: str, folders: Iterable[str], manifest: Manifest) -> set[str]:
    """The notes of a project that wait for consolidation. A note that was kept though one side deleted it is flagged
    only for the checkout where that came up, so every one is asked."""
    return {name for folder in folders for name in waiting_conflicts(manifest.entries(_pair(project, folder)))}


def _pair(project: str, folder: str) -> Pair:
    return Pair(memory_place(folder), repo_folder(project))


def passes[T](folders: Sequence[T]) -> list[T]:
    """The order to sync a project's folders in: what a later one adds to the repo has to reach the earlier ones too."""
    return [*folders, *folders[:-1]]


def sync_own_file(
    folder: Folder, root: Path, repo: Path, manifest: Manifest, links: Collection[str] = ()
) -> tuple[Manifest, Result]:
    """Sync the user's own instructions, such as CLAUDE.md. root is where folder is on this machine, such as ~/.claude,
    and repo is the working copy of the memory repo. links are as for sync_project.

    Run it before sync_project, which brings back the notes whose absence says that ~/.claude was started over. If it
    fails, don't go on to sync_project.

    Returns the manifest to save once the push went through."""
    return sync_files(
        root,
        repo,
        home_pair(folder),
        manifest,
        permits=partial(is_own_file, folder),
        started_over=was_started_over(folder, root, manifest),
        links=links,
    )


def preview_own_file(folder: Folder, root: Path, stored: Snapshot, manifest: Manifest) -> Preview:
    """What sync_own_file would do. stored is what the memory repo holds of it."""
    pair, permits = home_pair(folder), partial(is_own_file, folder)
    started_over = was_started_over(folder, root, manifest)
    return preview_files({pair.machine: root}, pair.repo, stored, manifest, permits, started_over)


def sync_files(
    folder: Path,
    repo: Path,
    pair: Pair,
    manifest: Manifest,
    *,
    permits: Callable[[str], bool],
    started_over: bool = False,
    links: Collection[str] = (),
) -> tuple[Manifest, Result]:
    """Sync files that are compared like notes but have no index. folder is the one on this machine, pair says which
    one in the memory repo it goes with, and permits says, by name, which files in them to sync: the second versions
    that conflicts leave too. links are as for sync_project.

    A file missing here was deleted, unless the folder is gone or was started_over: then it comes back.

    Returns the manifest to save once the push went through."""
    places = {Side.MACHINE: folder, Side.REPO: repo / pair.repo}
    here = _read_files(folder, permits, started_over)
    there = read(places[Side.REPO], "", permits, links_in(pair.repo, links))
    return sync_snapshots(places, pair, here, there, manifest)


def sync_snapshots(
    places: Mapping[Side, Path], pair: Pair, here: Snapshot, there: Snapshot, manifest: Manifest
) -> tuple[Manifest, Result]:
    """Sync two folders, given what was read from them on this machine and in the memory repo."""
    last = manifest.entries(pair)
    todo = plan(here, there, last)
    entries, done, busy = apply(todo, places, last)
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
    return preview(machine, {name: Pair(name, repo) for name in folders}, stored, manifest)


def _read_files(folder: Path, permits: Callable[[str], bool], started_over: bool) -> Snapshot:
    found = read(folder, "", permits)
    missing = not found.notes and not found.left_out
    return replace(found, new=missing and (started_over or not folder.exists()))


def was_started_over(folder: Folder, claude: Path, manifest: Manifest) -> bool:
    """Whether every note that was ever synced is gone from ~/.claude. Then somebody deleted the folder, and Claude Code
    made it again: nobody chose to delete CLAUDE.md or the skills. Notes that a sync was still bringing back count as
    gone. Those that Claude Code moved to the user's account don't.

    machine_sync.py leaves a mark in each folder, which also tells it once there are new notes. This is for a ~/.claude
    that has none yet, as 0.2.0 left it, and for one where only the notes are gone."""
    if folder != CLAUDE:
        return False
    # The other folders in the manifest are checkouts, which say nothing about ~/.claude
    synced = {
        p.machine.split("/")[1]: p.machine
        for p, entries in manifest.folders.items()
        if entries and p.machine.startswith("projects/")
    }
    in_cloud = cloud_memory.in_cloud(claude, synced)
    found = [
        read(claude / place, place, nested=True)
        for folder, place in synced.items()
        if folder not in in_cloud and not is_a_link(claude / place)
    ]
    return bool(found) and all(memory.new or memory.restoring for memory in found)


def plan(machine: Snapshot, repo: Snapshot, last: Entries) -> Plan:
    """What a sync has to do, given both sides now and what the manifest says about the last sync."""
    lost: Set[str] = set()
    if machine.new or machine.restoring:
        # The folder was deleted, or Claude Code made it again. Nobody deleted the notes one by one: bring them back. If
        # an earlier sync was cut short doing that, a note here may be a new one, by someone who never saw the old one.
        lost, last = last.keys(), {}
    left_out = {**repo.left_out, **machine.left_out}
    blockers: dict[str, str] = {}

    def add_blocker(name: str, why: str) -> None:
        key = folded(name)
        if key not in blockers or why == IN_A_LINK:
            blockers[key] = why

    for source in (repo.blockers, machine.blockers):
        for name, why in source.items():
            add_blocker(name, why)
    for name in (*machine.notes, *repo.notes):
        add_blocker(name, IN_A_FILE)
    for name, why in left_out.items():
        add_blocker(name, why)
    names_without = machine.notes.keys() | repo.notes.keys() | last.keys()
    for name in sorted(names_without):
        if name in left_out:
            continue
        blocked = next((blockers[folded(folder)] for folder in folders_of(name) if folded(folder) in blockers), None)
        if blocked is not None:
            left_out[name] = blocked
    names = sorted(names_without - left_out.keys())
    steps = {name: _step(name, machine, repo, last, left_out) for name in names}
    alike = look_alikes({name for step in steps.values() for name in step.entries})
    # One that is left out, such as a link, is in the way of another spelling too
    alike |= {name for name in steps if left_out and name in look_alikes({name, *left_out})}
    # Under another spelling too: a file isn't deleted for one that doesn't arrive
    same = {folded(name) for name in alike}
    for name in alike | {name for name in steps if folded(name) in same}:
        left_out[name] = LOOK_ALIKE
        steps.pop(name, None)
    brought_back = {write.name for step in steps.values() for write in step.writes if write.side is Side.MACHINE}
    return Plan(steps, left_out, restores=not brought_back.isdisjoint(lost))


def apply(plan: Plan, places: Mapping[Side, Path], last: Entries) -> tuple[Entries, tuple[Write, ...], set[str]]:
    """Carry a plan out. Returns the new manifest entries, the writes made, and the notes it left for the next sync
    because they changed after they were read."""
    entries = _left_out_entries(plan, last)
    done: list[Write] = []
    busy: set[str] = set()
    marker = places[Side.MACHINE] / RESTORING
    if plan.restores:
        files.replace(marker, b"memloft is bringing back the files in this folder. The next sync finishes it.\n")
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
    return Snapshot(notes, snapshot.left_out, blockers=snapshot.blockers)


def waiting_conflicts(entries: Entries) -> set[str]:
    """The notes with a second version next to them, and those kept though one side deleted them."""
    return {original_name(name) for name, entry in entries.items() if entry.kept or original_name(name) != name}


def _step(name: str, machine: Snapshot, repo: Snapshot, last: Entries, left_out: Mapping[str, str]) -> Step:
    mine, stored, entry = machine.notes.get(name), repo.notes.get(name), last.get(name)
    ours, theirs = (None if note is None else digest(note) for note in (mine, stored))
    for note in (mine, stored):
        if entry and note is not None and recorded_by_0_2(note, entry.digest):
            entry = replace(entry, digest=digest(note))
    before = entry.digest if entry else None
    # Whatever is written has Linux line endings. A file here that is the same but for those stays as it is
    my_text, stored_text = (None if note is None else lf(note) for note in (mine, stored))
    to_machine, to_repo = Write(Side.MACHINE, name, mine, stored_text), Write(Side.REPO, name, stored, my_text)
    # The repo's are put right even if nothing else changes
    tidy = () if stored == stored_text else (Write(Side.REPO, name, stored, stored_text),)
    if ours == theirs:
        unchanged = entry if ours == before else None
        return Step(tidy, {} if mine is None else {name: unchanged or _entry(mine)})
    if ours == before:
        return Step((to_machine, *tidy), {} if stored is None else {name: _entry(stored)})
    if theirs == before:
        return Step((to_repo,), {} if mine is None else {name: _entry(mine)})

    # Both sides changed it since the last sync: a conflict
    if my_text is None:
        assert stored is not None  # or ours == theirs
        return Step((to_machine, *tidy), {name: _entry(stored, kept=True)})
    if stored is None:
        return Step((to_repo,), {name: _entry(my_text, kept=True)})
    # The repo's version keeps the name, since other machines have it already. This machine's is safe under its own
    # name on both sides before its file is replaced.
    copy = _copy_name(name, my_text, machine, repo, left_out)
    return Step(
        (Write(Side.MACHINE, copy, None, my_text), Write(Side.REPO, copy, None, my_text), to_machine, *tidy),
        {name: _entry(stored), copy: _entry(my_text)},
    )


def _entry(note: bytes, kept: bool = False) -> Entry:
    return Entry(digest(note), kept)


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
    if write.after is not None:
        _spell_folders(folder, write.name)
    if not files.replace_unchanged(path, write.before, write.after):
        return False
    if write.after is None:  # a folder in it goes with its last file
        with suppress(OSError):
            for parent in path.parents[: write.name.count("/")]:
                parent.rmdir()
    return True


def _spell_folders(folder: Path, name: str) -> None:
    """Where upper and lower case are the same, a folder that other files kept from being deleted still has its old
    spelling. Give it the one in name, or the next sync would take that for a rename back."""
    for inside in folders_of(name):
        path = folder / inside
        if not path.is_dir():
            return
        spellings = {entry.name for entry in path.parent.iterdir()}
        if path.name not in spellings:
            old = next((entry for entry in spellings if folded(entry) == folded(path.name)), path.name)
            with suppress(OSError):  # a program has it open: then a later sync does it
                (path.parent / old).rename(path)
