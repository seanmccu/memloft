"""Sync this whole machine, or work out what a sync would do: memloft sync, status and diff.

sync.py compares one project's notes, or CLAUDE.md, trees.py the rules and the skills, claude_settings.py a settings
file, and personal.py the user's own CLAUDE.local.md in a project's checkouts. This adds everything around them: the
lock, git, every project, and the record of the last sync."""

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum

from memloft import claude_settings, index, lock, manifest, personal, trees
from memloft.agents import CLAUDE_CODE
from memloft.allowlist import INDEX
from memloft.claude_settings import LINK, SETTINGS, stored_text, sync_settings
from memloft.git import GitError
from memloft.home import Home
from memloft.manifest import Manifest
from memloft.notes import REPO_HOME, is_claude_md, memory_place, project_folder, repo_folder, sort_out
from memloft.personal import checkout_conflicts, preview_checkouts, sync_checkouts
from memloft.progress import FETCHING, PUSHING, Step
from memloft.rules import RULES
from memloft.skills import SKILLS
from memloft.sync import (
    HOME,
    Preview,
    Result,
    Side,
    Write,
    preview_claude_md,
    preview_project,
    project_conflicts,
    sync_claude_md,
    sync_project,
    waiting_conflicts,
)
from memloft.trees import is_a_link
from memloft.versions import lf, original_name
from memloft.working_copy import WorkingCopy

# Where a project's notes are, as docs/cli.md writes it
NOTES = "memory/"
# The folders in ~/.claude where the user keeps rules and skills
TREES = (RULES, SKILLS)
RULE_FILES, SKILL_FILES = (f"{tree.pair.machine}/" for tree in TREES)

# How often to start again because another machine pushed in the meantime
ATTEMPTS = 5


@dataclass(frozen=True)
class Scope:
    """What to sync."""

    projects: Mapping[str, Sequence[str]]  # each project's key, and its folders in ~/.claude/projects
    instructions: bool = True  # whether the user's CLAUDE.md, rules and skills in ~/.claude are synced
    checkouts: Mapping[str, Sequence[str]] = field(default_factory=dict)  # the paths of each project's checkouts
    never_sync: Sequence[str] = ()  # the keys in settings files that stay on this machine
    # The names of those that are on. All of the above is Claude Code's: if it is off, none of it counts
    agents: Collection[str] = (CLAUDE_CODE.name,)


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
        return f"{CLAUDE_CODE.shown}/{self.path}" if self.project is None else f"{self.project}: {self.path}"


HOME_SETTINGS = File(None, SETTINGS.machine)


@dataclass(frozen=True)
class Change:
    file: File
    kind: Kind
    origin: Side  # the side it comes from


@dataclass(frozen=True)
class Setting:
    """One setting in a settings file. Never with its value, which could be private."""

    file: File
    key: str  # joined with dots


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
    own_values: tuple[Setting, ...] = ()  # both sides changed it, and this machine keeps its value
    held_back: tuple[Setting, ...] = ()  # it is or could be a secret, so it stays on this machine
    left_out: Mapping[File, str] = field(default_factory=dict)  # files memloft won't sync, and why


@dataclass(frozen=True)
class Edit:
    """One file a sync would change. None stands for no file."""

    file: File
    # The one in ~/.claude/projects, "" for ~/.claude itself, a checkout's path, or None for the memory repo
    folder: str | None
    before: bytes | None
    after: bytes | None

    @property
    def kind(self) -> Kind:
        return kind_of(self.before, self.after)


@dataclass(frozen=True)
class SettingsEdit:
    """One settings file a sync would change: which keys, and never their values."""

    file: File
    folder: str | None  # as in Edit
    edit: claude_settings.Edit

    @property
    def kind(self) -> Kind:
        return _settings_kind(self.edit)


@dataclass(frozen=True)
class _Previews:
    files: list[tuple[str | None, str, Preview]]  # the project, and what goes before the names to make File.path
    settings: claude_settings.Preview
    left_out: dict[File, str]


@dataclass(frozen=True)
class Outlook:
    """What a sync run now would change."""

    edits: tuple[Edit, ...]
    settings: tuple[SettingsEdit, ...]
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
    step: Step = lambda _: None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Report:
    """Pull, merge, write the result to this machine, and push. waiting is called if another memloft has to finish
    first, and step with what is done next."""
    with lock.hold(home.lock, waiting):
        last = manifest.load(home.manifest, copy.url())
        arrived: set[Change] = set()
        earlier = last
        for attempt in range(1, ATTEMPTS + 1):
            step(FETCHING)
            copy.pull()
            base = copy.upstream()
            step("merging")
            # Always from the last sync that finished: until a push goes through, the repo has nothing of this one
            new, report = _merge(home, copy, scope, last)
            new = _keep_flags(earlier, new)
            earlier = new
            arrived |= {change for change in report.changes if change.origin is Side.REPO}
            try:
                if copy.commit_changes(_message(report), machine):
                    step(PUSHING)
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
    previews = _previews(home, copy, scope, last)
    waiting = {change for preview in previews.files for change in _waiting(*preview)}
    settings = previews.settings
    for edit, origin in ((settings.machine, Side.REPO), (settings.repo, Side.MACHINE)):
        if edit:
            waiting.add(Change(HOME_SETTINGS, _settings_kind(edit), origin))
    return State(
        last.repo_url,
        last.last_sync,
        _in_order(waiting),
        _conflicts(scope, last),
        tuple(Setting(HOME_SETTINGS, key) for key in settings.own_values),
        tuple(Setting(HOME_SETTINGS, key) for key in settings.held_back),
        previews.left_out,
    )


def look_ahead(
    home: Home,
    copy: WorkingCopy,
    scope: Scope,
    waiting: Callable[[], None] = lambda: None,
    step: Step = lambda _: None,
) -> Outlook:
    """Fetch, and work out what a sync would do. Changes no memories, only memloft's working copy."""
    with lock.hold(home.lock, waiting):
        last = manifest.load(home.manifest, copy.url())
        step(FETCHING)
        copy.pull()
        step("comparing files")
        previews = _previews(home, copy, scope, last)
        edits = [edit for preview in previews.files for edit in _edits(home, *preview)]
    return Outlook(
        tuple(edits),
        _settings_edits(previews.settings),
        tuple(File(project, prefix + name) for project, prefix, p in previews.files for name in p.conflicts),
        previews.left_out,
    )


def _merge(home: Home, copy: WorkingCopy, scope: Scope, last: Manifest) -> tuple[Manifest, Report]:
    """Sync every file with the working copy. The manifest keeps what it has of an agent that is off, so that the first
    sync once it is on again goes on from there."""
    if CLAUDE_CODE.name not in scope.agents:
        return last, Report((), (), {}, ())
    results: list[tuple[str | None, str, Result | personal.Result]] = []
    # First, since the notes a sync brings back would hide that ~/.claude was started over
    if scope.instructions:
        last, result = sync_claude_md(home.claude, copy.files, last)
        results.append((None, "", result))
        for tree in TREES:
            name = tree.pair.machine
            if is_a_link(home.claude / name):
                results.append((None, "", Result((), (), {name: trees.LINK}, ())))
            else:
                last, result = tree.sync(home.claude, copy.files, last)
                results.append((None, f"{name}/", result))
    last, result = _sync_settings(home, copy, scope, last)
    results.append((None, "", result))
    for project, folders in scope.projects.items():
        last, result = sync_project(home.claude_projects, copy.files, project, folders, last)
        results.append((project, NOTES, result))
    for project, checkouts in scope.checkouts.items():
        last, done = sync_checkouts(copy.files, project, checkouts, last)
        results.append((project, "", done))
    return last, Report(
        tuple(_change(project, prefix, write) for project, prefix, result in results for write in result.writes),
        (),
        {File(project, prefix + name): why for project, prefix, r in results for name, why in r.left_out.items()},
        tuple(File(project, prefix + name) for project, prefix, result in results for name in sorted(result.busy)),
    )


def _sync_settings(home: Home, copy: WorkingCopy, scope: Scope, last: Manifest) -> tuple[Manifest, Result]:
    name = SETTINGS.machine
    last, done = sync_settings(home.claude / name, copy.files / SETTINGS.repo, SETTINGS, last, scope.never_sync)
    left_out = {name: done.plan.left_out} if done.plan.left_out else {}
    return last, Result(done.writes, (), left_out, (name,) if done.busy else ())


def _keep_flags(earlier: Manifest, new: Manifest) -> Manifest:
    """The new manifest, with the notes an earlier attempt kept though one side had deleted them still flagged. That
    attempt brought the note back, so to the next one it is the same on both sides."""
    folders = {}
    for pair, entries in new.folders.items():
        kept = {(name, entry.digest) for name, entry in earlier.entries(pair).items() if entry.kept}
        folders[pair] = {
            name: replace(entry, kept=entry.kept or (name, entry.digest) in kept) for name, entry in entries.items()
        }
    return replace(new, folders=folders)


def _message(report: Report) -> str:
    sent = [change.file for change in report.changes if change.origin is Side.MACHINE]
    at_home = {original_name(file.path) for file in sent if file.project is None}
    parts = sorted(path for path in at_home if not path.startswith((RULE_FILES, SKILL_FILES)))
    for what, folder in (("rules", RULE_FILES), ("skills", SKILL_FILES)):
        found = [path for path in at_home if path.startswith(folder)]
        if found:
            parts.append(found[0] if len(found) == 1 else f"{len(found)} {what}")
    for what, are_notes in (("the notes", True), ("the personal files", False)):
        projects = sorted({f.project for f in sent if f.project and f.path.startswith(NOTES) is are_notes})
        if projects:
            parts.append(f"{what} of {projects[0] if len(projects) == 1 else f'{len(projects)} projects'}")
    return f"Sync {' and '.join(filter(None, [', '.join(parts[:-1]), *parts[-1:]]))}"


def _previews(home: Home, copy: WorkingCopy, scope: Scope, last: Manifest) -> _Previews:
    """What a sync would do."""
    if CLAUDE_CODE.name not in scope.agents:
        return _Previews([], claude_settings.Preview(), {})
    places = [REPO_HOME, *map(repo_folder, scope.projects), *map(project_folder, scope.checkouts)]
    stored = copy.stored(places, trees=[tree.pair.repo for tree in TREES])
    previews = _Previews([], _preview_settings(home, stored[REPO_HOME], scope, last), {})
    if scope.instructions:
        claude_md = preview_claude_md(home.claude, sort_out(stored[REPO_HOME], "", is_claude_md), last)
        previews.files.append((None, "", claude_md))
        for tree in TREES:
            name = tree.pair.machine
            if is_a_link(home.claude / name):
                previews.left_out[File(None, name)] = trees.LINK
            else:
                previews.files.append((None, f"{name}/", tree.preview(home.claude, stored[tree.pair.repo], last)))
    for project, folders in scope.projects.items():
        # The allowlist is the same for each of the folders
        notes = sort_out(stored[repo_folder(project)], memory_place(folders[0]))
        previews.files.append((project, NOTES, preview_project(home.claude_projects, notes, project, folders, last)))
    for project, checkouts in scope.checkouts.items():
        found = preview_checkouts(stored[project_folder(project)], project, checkouts, last)
        previews.files.append((project, "", found.files))
        previews.left_out.update({File(project, name): why for name, why in found.left_out.items()})
    for owner, prefix, files in previews.files:
        previews.left_out.update({File(owner, prefix + name): why for name, why in files.left_out.items()})
    if previews.settings.left_out:
        previews.left_out[HOME_SETTINGS] = previews.settings.left_out
    return previews


def _preview_settings(
    home: Home, stored: Mapping[str, bytes | None], scope: Scope, last: Manifest
) -> claude_settings.Preview:
    path = home.claude / SETTINGS.machine
    if path.is_symlink():
        return claude_settings.Preview(left_out=LINK)
    here = path.read_bytes() if path.exists() else None
    there = stored_text(stored, SETTINGS.machine)
    return claude_settings.preview(here, there, last.settings_values(SETTINGS), scope.never_sync)


def _waiting(project: str | None, prefix: str, preview: Preview) -> set[Change]:
    """What the next sync would move, as docs/cli.md lists it. A note changed on both sides is listed for both, and
    under its own name: the second version the sync will make of it doesn't exist yet."""
    here = {name for notes in preview.machine.values() for name in notes.before}
    stored = {name: lf(text) for name, text in preview.repo.before.items()}
    found = set()

    def add(name: str, kind: Kind, origin: Side) -> None:
        found.add(Change(File(project, prefix + name), kind, origin))

    for name, before, after in preview.repo.differences():
        if name in here or before is not None:
            add(name, kind_of(before, after), Side.MACHINE)
        else:
            add(original_name(name), Kind.CHANGED, Side.MACHINE)
    for notes in preview.machine.values():
        for name, before, after in notes.differences():
            # What comes from another checkout on this machine isn't the repo's
            if stored.get(name) == after:
                add(name, kind_of(before, after), Side.REPO)
    return found


def _edits(home: Home, project: str | None, prefix: str, preview: Preview) -> list[Edit]:
    edits = [Edit(File(project, prefix + name), None, *texts) for name, *texts in preview.repo.differences()]
    for folder, notes in preview.machine.items():
        edits += [Edit(File(project, prefix + name), folder, *texts) for name, *texts in notes.differences()]
        if prefix == NOTES:
            old, new = index.preview(home.claude_projects / folder / "memory", notes.before, notes.after)
            if old != new:
                edits.append(Edit(File(project, NOTES + INDEX), folder, old, new))
    return edits


def _settings_edits(preview: claude_settings.Preview) -> tuple[SettingsEdit, ...]:
    edits = ((None, preview.repo), ("", preview.machine))
    return tuple(SettingsEdit(HOME_SETTINGS, folder, edit) for folder, edit in edits if edit)


def _settings_kind(edit: claude_settings.Edit) -> Kind:
    """A settings file itself is never deleted: one that is gone comes back."""
    return Kind.ADDED if edit.creates else Kind.CHANGED


def _conflicts(scope: Scope, last: Manifest) -> tuple[File, ...]:
    """Every conflict the manifest knows of, but for those of an agent that is off."""
    if CLAUDE_CODE.name not in scope.agents:
        return ()
    found: list[File] = []
    if scope.instructions:
        found += [File(None, name) for name in waiting_conflicts(last.entries(HOME))]
        for tree in TREES:
            names = waiting_conflicts(last.entries(tree.pair))
            found += [File(None, f"{tree.pair.machine}/{name}") for name in names]
    for project, folders in scope.projects.items():
        found += [File(project, NOTES + name) for name in project_conflicts(project, folders, last)]
    for project, checkouts in scope.checkouts.items():
        found += [File(project, name) for name in checkout_conflicts(project, checkouts, last)]
    return tuple(sorted(found, key=place))


def place(file: File) -> tuple[str, str]:
    """What files are put in order by."""
    return file.project or "", file.path


def _in_order(changes: Iterable[Change]) -> tuple[Change, ...]:
    return tuple(sorted(changes, key=lambda c: (*place(c.file), c.origin, c.kind)))


def _change(project: str | None, prefix: str, write: Write) -> Change:
    origin = Side.REPO if write.side is Side.MACHINE else Side.MACHINE
    return Change(File(project, prefix + write.name), kind_of(write.before, write.after), origin)


def kind_of(before: bytes | None, after: bytes | None) -> Kind:
    if before is None:
        return Kind.ADDED
    return Kind.DELETED if after is None else Kind.CHANGED
