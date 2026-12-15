"""Sync this whole machine, or work out what a sync would do: memloft sync, status and diff.

sync.py compares the projects' notes, or CLAUDE.md. This adds everything around it: the lock, git, and the record of
the last sync."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum

from memloft import index, lock, manifest
from memloft.allowlist import INDEX
from memloft.git import GitError
from memloft.home import Home
from memloft.manifest import Manifest
from memloft.notes import REPO_HOME, is_claude_md, memory_place, project_of, sort_out
from memloft.sync import (
    HOME,
    Preview,
    Result,
    Side,
    Write,
    preview_claude_md,
    preview_projects,
    project_conflicts,
    sync_claude_md,
    sync_projects,
    waiting_conflicts,
)
from memloft.versions import original_name
from memloft.working_copy import WorkingCopy

# How often to start again because another machine pushed in the meantime
ATTEMPTS = 5


@dataclass(frozen=True)
class Scope:
    """What to sync."""

    projects: Mapping[str, Sequence[str]]  # each project's key, and its folders in ~/.claude/projects
    claude_md: bool = True  # whether ~/.claude/CLAUDE.md is synced


class NotReady(Exception):
    """This machine can't sync as it is set up now."""


class Kind(StrEnum):
    """What happened to a file. The values are part of the interface (docs/cli.md)."""

    ADDED = "added"
    CHANGED = "changed"
    DELETED = "deleted"


@dataclass(frozen=True)
class File:
    project: str | None  # None for a file in ~/.claude
    path: str  # inside the project or ~/.claude, as docs/cli.md writes it: memory/<note>.md

    def __str__(self) -> str:
        return f"~/.claude/{self.path}" if self.project is None else f"{self.project}: {self.path}"


@dataclass(frozen=True)
class Change:
    file: File
    kind: Kind
    origin: Side  # the side it comes from


@dataclass(frozen=True)
class Report:
    """What a sync did."""

    changes: tuple[Change, ...]
    conflicts: tuple[File, ...]  # every one that waits for consolidation, from earlier syncs too
    left_out: Mapping[File, str]  # files memloft won't sync, and why
    busy: tuple[File, ...]  # files that changed while the sync ran: the next one takes them


@dataclass(frozen=True)
class State:
    """Where the memory repo and this machine stand, as of the last fetch."""

    url: str
    last_sync: str | None
    waiting: tuple[Change, ...]
    conflicts: tuple[File, ...]


@dataclass(frozen=True)
class Edit:
    """One file a sync would change. None stands for no file."""

    file: File
    folder: str | None  # the one in ~/.claude/projects ("" for ~/.claude itself), or None for the memory repo
    before: bytes | None
    after: bytes | None

    @property
    def kind(self) -> Kind:
        return kind_of(self.before, self.after)


@dataclass(frozen=True)
class Outlook:
    """What a sync run now would change."""

    edits: tuple[Edit, ...]
    conflicts: tuple[File, ...]
    left_out: Mapping[File, str]


def open_repo(home: Home, url: str | None) -> WorkingCopy:
    """This machine's working copy. url is the memory repo the settings name, if they name one."""
    copy = WorkingCopy(home.repo)
    if not copy.path.exists():
        raise NotReady(
            "this machine isn't set up yet. Run memloft init <repo-url> if it is your first one, or "
            "memloft join <repo-url> if another machine already uses the memory repo"
        )
    if url not in (None, copy.url()):
        raise NotReady(f"the settings name the memory repo {url}, but this machine was set up with {copy.url()}")
    return copy


def sync(
    home: Home,
    copy: WorkingCopy,
    scope: Scope,
    *,
    machine: str,
    why_not_private: Callable[[str], str | None],
    waiting: Callable[[], None] = lambda: None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Report:
    """Pull, merge, write the result to this machine, and push. waiting is called if another memloft has to finish
    first."""
    with lock.hold(home.lock, waiting):
        last = manifest.load(home.manifest, copy.url())
        arrived: set[Change] = set()
        earlier = last
        for attempt in range(1, ATTEMPTS + 1):
            copy.pull()
            base = copy.upstream()
            # Always from the last sync that finished: until a push goes through, the repo has nothing of this one
            new, report = _merge(home, copy, scope, last)
            new = _keep_flags(earlier, new)
            earlier = new
            arrived |= {change for change in report.changes if change.origin is Side.REPO}
            try:
                if copy.commit_changes(_message(report), machine):
                    copy.push(why_not_private)
                break
            except GitError:
                copy.fetch()
                if attempt == ATTEMPTS or copy.upstream() == base:
                    raise
                # Another machine pushed in the meantime: merge with that too
        manifest.save(home.manifest, replace(new, last_sync=now().strftime("%Y-%m-%dT%H:%M:%SZ")))
    sent = {change for change in report.changes if change.origin is Side.MACHINE}
    return replace(report, changes=_in_order(arrived | sent), conflicts=_conflicts(scope, new))


def state(home: Home, copy: WorkingCopy, scope: Scope) -> State:
    """What waits to sync and what is in conflict. Uses no network and changes nothing."""
    last = manifest.load(home.manifest, copy.url())
    waiting = {
        change
        for project, preview in _previews(home, copy, scope, last).items()
        for change in _waiting(project, preview)
    }
    return State(last.repo_url, last.last_sync, _in_order(waiting), _conflicts(scope, last))


def look_ahead(home: Home, copy: WorkingCopy, scope: Scope, waiting: Callable[[], None] = lambda: None) -> Outlook:
    """Fetch, and work out what a sync would do. Changes no memories, only memloft's working copy."""
    with lock.hold(home.lock, waiting):
        last = manifest.load(home.manifest, copy.url())
        copy.pull()
        previews = _previews(home, copy, scope, last)
        edits = [edit for project, preview in previews.items() for edit in _edits(home, project, preview)]
    return Outlook(
        tuple(edits),
        tuple(_file(project, name) for project, p in previews.items() for name in p.conflicts),
        {_file(project, name): why for project, p in previews.items() for name, why in p.left_out.items()},
    )


def _merge(home: Home, copy: WorkingCopy, scope: Scope, last: Manifest) -> tuple[Manifest, Report]:
    """Sync every file with the working copy."""
    results: dict[str | None, Result] = {}
    # First, since the notes a sync brings back would hide that ~/.claude was started over
    if scope.claude_md:
        last, results[None] = sync_claude_md(home.claude, copy.files, last)
    last, of_projects = sync_projects(home.claude_projects, copy.files, scope.projects, last)
    results |= {project: result for project, result in of_projects.items()}
    return last, Report(
        tuple(_change(project, write) for project, result in results.items() for write in result.writes),
        (),
        {_file(project, name): why for project, result in results.items() for name, why in result.left_out.items()},
        tuple(_file(project, name) for project, result in results.items() for name in result.busy),
    )


def _keep_flags(earlier: Manifest, new: Manifest) -> Manifest:
    """The new manifest, with the notes an earlier attempt kept though one side had deleted them still flagged. That
    attempt brought the note back, so to the next one it is the same on both sides. A deleted copy isn't brought back:
    each attempt finds that out by itself."""
    folders = {}
    for pair, entries in new.folders.items():
        kept = {
            (name, entry.digest)
            for name, entry in earlier.entries(pair).items()
            if entry.kept and not entry.copy_deleted
        }
        folders[pair] = {
            name: replace(entry, kept=entry.kept or (name, entry.digest) in kept) for name, entry in entries.items()
        }
    return replace(new, folders=folders)


def _message(report: Report) -> str:
    changed = {change.file.project for change in report.changes if change.origin is Side.MACHINE}
    projects = sorted(project for project in changed if project is not None)
    parts = ["CLAUDE.md"] if None in changed else []
    if projects:
        parts.append(f"the notes of {projects[0] if len(projects) == 1 else f'{len(projects)} projects'}")
    return f"Sync {' and '.join(parts)}"


def _previews(home: Home, copy: WorkingCopy, scope: Scope, last: Manifest) -> dict[str | None, Preview]:
    """What a sync would do to each project, and to CLAUDE.md under None. It needs every project's notes, since any can
    be about a project on this machine too."""
    stored = copy.stored(lambda folder: folder == REPO_HOME or project_of(folder) is not None)
    previews: dict[str | None, Preview] = {}
    if scope.claude_md:
        previews[None] = preview_claude_md(home.claude, sort_out(stored.get(REPO_HOME, {}), "", is_claude_md), last)
    # The allowlist is written for ~/.claude, where every project's folder has the same files
    notes = {
        project: sort_out(texts, memory_place("project"))
        for folder, texts in stored.items()
        if (project := project_of(folder))
    }
    return previews | preview_projects(home.claude_projects, notes, scope.projects, last)


def _waiting(project: str | None, preview: Preview) -> set[Change]:
    """What the next sync would move, as docs/cli.md lists it. A note changed on both sides is listed for both, and
    under its own name: the second version the sync will make of it doesn't exist yet."""
    found = set()
    for name, before, after in preview.repo.differences():
        if name in preview.held or after is None:
            found.add(Change(_file(project, name), kind_of(before, after), Side.MACHINE))
        else:
            found.add(Change(_file(project, original_name(name)), Kind.CHANGED, Side.MACHINE))
    for notes in preview.machine.values():
        for name, before, after in notes.differences():
            # What comes from another checkout on this machine isn't the repo's
            if preview.offered.get(name) == after:
                found.add(Change(_file(project, name), kind_of(before, after), Side.REPO))
    return found


def _edits(home: Home, project: str | None, preview: Preview) -> list[Edit]:
    edits = [Edit(_file(project, name), None, *texts) for name, *texts in preview.repo.differences()]
    for folder, notes in preview.machine.items():
        edits += [Edit(_file(project, name), folder, *texts) for name, *texts in notes.differences()]
        if project is not None:
            old, new = index.preview(home.claude_projects / folder / "memory", notes.before, notes.after)
            if old != new:
                edits.append(Edit(_file(project, INDEX), folder, old, new))
    return edits


def _conflicts(scope: Scope, last: Manifest) -> tuple[File, ...]:
    """Every conflict the manifest knows of."""
    home = waiting_conflicts(last.entries(HOME)) if scope.claude_md else set()
    return tuple(_file(None, name) for name in sorted(home)) + tuple(
        _file(project, name)
        for project, folders in scope.projects.items()
        for name in sorted(project_conflicts(project, folders, last))
    )


def _in_order(changes: Iterable[Change]) -> tuple[Change, ...]:
    return tuple(sorted(changes, key=lambda c: (c.file.project or "", c.file.path, c.origin, c.kind)))


def _change(project: str | None, write: Write) -> Change:
    origin = Side.REPO if write.side is Side.MACHINE else Side.MACHINE
    return Change(_file(project, write.name), kind_of(write.before, write.after), origin)


def kind_of(before: bytes | None, after: bytes | None) -> Kind:
    if before is None:
        return Kind.ADDED
    return Kind.DELETED if after is None else Kind.CHANGED


def _file(project: str | None, name: str) -> File:
    return File(project, name if project is None else f"memory/{name}")
