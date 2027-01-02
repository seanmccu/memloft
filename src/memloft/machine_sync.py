"""Sync this whole machine, or work out what a sync would do: memloft sync, status and diff.

sync.py compares one project's notes, or the user's own instructions such as CLAUDE.md, trees.py the rules and the
skills, and personal.py the user's own CLAUDE.local.md in a project's checkouts. This adds everything around them: the
lock, git, every project, and the record of the last sync."""

import json
import logging
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from functools import partial
from urllib.parse import quote

from memloft import files, index, lock, manifest, personal
from memloft.agents import AGENTS, CLAUDE, CLAUDE_CODE, COPILOT, SHARED, Folder, folders_of
from memloft.allowlist import INDEX
from memloft.files import is_a_link
from memloft.git import GitError, NoAnswer
from memloft.home import Home
from memloft.manifest import Manifest, Pair, home_pair
from memloft.notes import LINK, is_own_file, link_at, memory_place, portable, project_folder, repo_folder, sort_out
from memloft.personal import checkout_conflicts, preview_checkouts, sync_checkouts
from memloft.progress import FETCHING, PUSHING, Step
from memloft.rules import RULES
from memloft.settings import SKILLS as SKILLS_SHARED
from memloft.skills import SKILLS
from memloft.sync import (
    Preview,
    Result,
    Side,
    Write,
    preview_own_file,
    preview_project,
    project_conflicts,
    sync_own_file,
    sync_project,
    waiting_conflicts,
)
from memloft.trees import Tree, preview_together, sync_order
from memloft.versions import digest, lf, original_name
from memloft.working_copy import WorkingCopy

_log = logging.getLogger(__name__)

# Where a project's notes are, as docs/cli.md writes it
NOTES = "memory/"
# Copilot CLI's instructions in files of their own are what rules are to Claude Code
INSTRUCTIONS = replace(RULES, folder=COPILOT, name="instructions")
# The folders where the user keeps rules and skills, in those that agents read
TREES = (RULES, SKILLS, INSTRUCTIONS, replace(SKILLS, folder=COPILOT), replace(SKILLS, folder=SHARED))
SKILL_FILES = f"{SKILLS.name}/"
# Claude Code's skills where agents share them: the same place in the memory repo as ~/.agents/skills
SHARED_SKILLS = replace(SKILLS, shared_with=SHARED)

# In the memory repo, a file for each machine that shares its skills, so that status can tell the others. It goes when
# the machine stops
SHARING = f"{SHARED.name}/across-agents"

# In a folder that agents read, such as ~/.claude, once files in it have synced. If the folder was deleted and the agent
# made it again, this is gone too. Then nobody deleted the files one by one, and they come back.
MARK = ".memloft-synced"
ABOUT_MARK = (
    b"memloft synced the files in this folder. If this file is gone, memloft takes the folder for a new one, and "
    b"brings back what is missing.\n"
)

# What to tell the user when Report.started_over
STARTED_OVER = (
    "the memory repo was started over, or its history was rewritten, so this sync deleted nothing: a file that only "
    "one side had is on both now"
)

# How often to try in all, when another machine pushes in the meantime
ATTEMPTS = 5


@dataclass(frozen=True)
class Scope:
    """What to sync."""

    projects: Mapping[str, Sequence[str]]  # each project's key, and its folders in ~/.claude/projects
    instructions: bool = True  # whether the user's own files in the home folder are: CLAUDE.md, rules and skills
    checkouts: Mapping[str, Sequence[str]] = field(default_factory=dict)  # the paths of each project's checkouts
    # The names of those that are on. The projects and the checkouts are Claude Code's: if it is off, they don't count
    agents: Collection[str] = (CLAUDE_CODE.name,)
    share_skills: bool = False  # whether ~/.claude/skills and ~/.agents/skills are kept the same


class NotReady(Exception):
    """This machine can't sync as it is set up now."""


class Kind(StrEnum):
    """What happened to a file. The values are part of the interface (docs/cli.md)."""

    ADDED = "added"
    CHANGED = "changed"
    DELETED = "deleted"


@dataclass(frozen=True)
class File:
    project: str | None  # None for a file in the home folder
    path: str  # inside the project or home, as docs/cli.md writes it: memory/<note>.md
    home: str = CLAUDE.shown  # the folder an agent reads that the file is in, if it has no project

    def __str__(self) -> str:
        return f"{self.home}/{self.path}" if self.project is None else f"{self.project}: {self.path}"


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
    started_over: bool = False  # the memory repo was, since the last sync


@dataclass(frozen=True)
class State:
    """Where the memory repo and this machine stand, as of the last fetch."""

    url: str
    last_sync: str | None
    waiting: tuple[Change, ...]
    conflicts: tuple[File, ...]
    left_out: Mapping[File, str] = field(default_factory=dict)  # files memloft won't sync, and why
    others_share: bool = False  # another machine shares its skills between agents now, and this one doesn't


@dataclass(frozen=True)
class Edit:
    """One file a sync would change. None stands for no file."""

    file: File
    # The one in ~/.claude/projects, or a checkout's path. For a file in the home folder, anything. None for the memory
    # repo
    folder: str | None
    before: bytes | None
    after: bytes | None

    @property
    def kind(self) -> Kind:
        return kind_of(self.before, self.after)


@dataclass(frozen=True)
class _Group:
    """Files that sync together."""

    project: str | None
    prefix: str  # what goes before their names to make File.path
    home: str = CLAUDE.shown

    def file(self, name: str) -> File:
        return File(self.project, self.prefix + name, self.home)


@dataclass(frozen=True)
class _Previews:
    files: list[tuple[_Group, Preview]]
    left_out: dict[File, str]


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
    step: Step = lambda _: None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Report:
    """Pull, merge, write the result to this machine, and push. waiting is called if another memloft has to finish
    first, and step with what is done next."""
    with lock.hold(home.lock, waiting):
        known = earlier = manifest.load(home.manifest, copy.url())
        arrived: set[Change] = set()
        for attempt in range(1, ATTEMPTS + 1):
            step(FETCHING)
            base = copy.pull()
            last = _forget_agents_skills(home, scope, _without_new_folders(home, scope, _last_sync(known, copy)))
            step("merging")
            new, held, report = _merge(home, copy, scope, last, machine)
            earlier = new = _keep_flags(earlier, new)
            # Before the push: if it fails, the next attempt or sync must not take what arrived for this machine's own
            known = _save(home, scope, replace(_agreed(last, new, held), commit=base, sharing=_shares(home, scope)))
            arrived |= {change for change in report.changes if change.origin is Side.REPO}
            try:
                if copy.commit_changes(_message(report, sharing=_shares(home, scope)), machine):
                    step(PUSHING)
                    copy.push(why_not_private)
                break
            except NoAnswer:
                raise  # Asking again would only wait as long again
            except GitError:
                copy.fetch()
                if attempt == ATTEMPTS or copy.upstream() == base:
                    raise
                # Another machine pushed in the meantime: merge with that too
        last_sync = now().strftime("%Y-%m-%dT%H:%M:%SZ")
        _save(
            home,
            scope,
            replace(new, commit=copy.upstream(), last_sync=last_sync, started_over=False, sharing=_shares(home, scope)),
        )
    sent = {change for change in report.changes if change.origin is Side.MACHINE}
    changes = _in_order(arrived | sent)
    for change in changes:
        _log.info(f"{change.kind}, from the {change.origin}: {change.file}")
    return replace(
        report,
        changes=changes,
        conflicts=_conflicts(home, scope, new),
        started_over=new.started_over,
    )


def _agreed(last: Manifest, new: Manifest, held: Mapping[str, str | None]) -> Manifest:
    """What has synced even if the push fails: of the new manifest, the files that this machine and the memory repo
    have the same. The rest stays as at the last sync: this machine's own changes, which would look deleted or undone in
    the repo, and what one folder on this machine got from another. held is from _merge."""

    def same(pair: Pair, name: str) -> bool:
        path, entry = f"{pair.repo}/{name}", new.entries(pair).get(name)
        return path not in held or held[path] == (entry and entry.digest)

    folders = {
        pair: {name: entry for name, entry in last.entries(pair).items() if not same(pair, name)}
        | {name: entry for name, entry in entries.items() if same(pair, name)}
        for pair, entries in new.folders.items()
    }
    return replace(new, folders=folders)


def _save(home: Home, scope: Scope, last: Manifest) -> Manifest:
    """Save the manifest, and leave the marks. The manifest says that ~/.claude has one only once it is there: where it
    can't be left, every sync would otherwise take the folder for a new one. Returns the manifest as saved."""
    if CLAUDE in _marked_folders(home, scope):
        last = replace(last, marked=(home.claude / MARK).exists())
    manifest.save(home.manifest, last)
    # Second: with the mark there and an older manifest, a file that isn't back yet would look deleted
    if CLAUDE in _leave_marks(home, scope, last):
        last = replace(last, marked=True)
        manifest.save(home.manifest, last)
    return last


def _last_sync(saved: Manifest, copy: WorkingCopy) -> Manifest:
    """What to compare with. If the memory repo was started over since this machine's last sync, that is nothing, as on
    a first sync. Otherwise every file the new repo doesn't have would look deleted there, and be deleted here."""
    if saved.commit is None or copy.has_commit(saved.commit):
        return saved
    return Manifest(saved.repo_url, last_sync=saved.last_sync, started_over=True)


def _marked_folders(home: Home, scope: Scope) -> set[Folder]:
    """The folders on this machine that get a mark: those that something is synced in. Claude Code's has the notes, also
    if the user's own files aren't synced."""
    return {*_home_folders(home, scope), *([CLAUDE] if CLAUDE_CODE.name in scope.agents else [])}


def _without_new_folders(home: Home, scope: Scope, last: Manifest) -> Manifest:
    """The last sync, without what it says of a folder that was made again since. A ~/.claude that had no mark then says
    nothing by having none now: sync.was_started_over tells it by the notes."""
    for folder in _marked_folders(home, scope):
        if (folder != CLAUDE or last.marked) and not (home.of(folder) / MARK).exists():
            last = last.without(folder)
    return last


def _forget_agents_skills(home: Home, scope: Scope, last: Manifest) -> Manifest:
    """The last sync, without what it says of ~/.agents/skills, when sharing was turned on. Both folders then start as
    on a first sync, which deletes nothing."""
    if not _shares(home, scope):
        return last
    sharing = last.sharing if last.sharing is not None else SHARED_SKILLS.pair in last.folders
    return last if sharing else last.without(SHARED)


def _leave_marks(home: Home, scope: Scope, last: Manifest) -> set[Folder]:
    """Leave the mark where it is missing, and return those folders. Where that fails, the sync has still worked: the
    next one tries again."""
    left = set()
    for folder in _marked_folders(home, scope):
        root = home.of(folder)
        if last.has(folder) and root.is_dir() and not (root / MARK).exists():
            with suppress(OSError):
                files.replace(root / MARK, ABOUT_MARK)
                left.add(folder)
    return left


def state(home: Home, copy: WorkingCopy, scope: Scope, *, machine: str) -> State:
    """What waits to sync and what is in conflict. machine is this one's name. Uses no network and changes nothing."""
    last = _forget_agents_skills(home, scope, _last_sync(manifest.load(home.manifest, copy.url()), copy))
    previews = _previews(home, copy, scope, last)
    waiting = {change for preview in previews.files for change in _waiting(*preview)}
    return State(
        last.repo_url,
        last.last_sync,
        _in_order(waiting),
        _conflicts(home, scope, last),
        previews.left_out,
        not scope.share_skills and CLAUDE in _home_folders(home, scope) and others_share(copy, machine),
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
        step(FETCHING)
        copy.pull()
        last = _last_sync(manifest.load(home.manifest, copy.url()), copy)
        step("comparing files")
        previews = _previews(home, copy, scope, last)
        edits = [edit for preview in previews.files for edit in _edits(home, *preview)]
    return Outlook(
        tuple(edits),
        _each_once(scope, (group.file(name) for group, found in previews.files for name in found.conflicts)),
        previews.left_out,
    )


def _merge(
    home: Home, copy: WorkingCopy, scope: Scope, last: Manifest, machine: str
) -> tuple[Manifest, dict[str, str | None], Report]:
    """Sync every file with the working copy. The manifest keeps what it has of an agent that is off, so that the first
    sync once it is on again goes on from there.

    Also returns the digest of what the memory repo still holds of each file that this changed in the working copy, by
    its path there. None stands for no file."""
    links = copy.links()
    scope, left_out = _without_links(scope, links)
    # Each with its folder in the memory repo
    results: list[tuple[str, _Group, Result | personal.Result]] = []
    # First, since the notes a sync brings back would hide that ~/.claude was started over
    for folder in _home_folders(home, scope):
        root, whole = home.of(folder), _Group(None, "", folder.shown)
        if folder.file and link_at(f"{folder.repo_home}/{folder.file}", links):
            left_out[whole.file(folder.file)] = LINK
        elif folder.file:
            last, result = sync_own_file(folder, root, copy.files, last, links)
            results.append((folder.repo_home, whole, result))
    trees, linked = _trees_and_links(home, scope, links)
    left_out |= {File(None, tree.name, tree.folder.shown): LINK for tree in linked}
    for tree in sync_order(trees):
        last, result = tree.sync(home.of(tree.folder), copy.files, last, links)
        results.append((tree.pair.repo, _group(tree), result))
    if link_at(f"{SHARING}/{record_name(machine)}", links) is None:
        _record_sharing(copy, machine, sharing=_shares(home, scope))
    for project, folders in scope.projects.items():
        last, result = sync_project(home.claude_projects, copy.files, project, folders, last, links)
        results.append((repo_folder(project), _Group(project, NOTES), result))
    for project, checkouts in scope.checkouts.items():
        last, done = sync_checkouts(copy.files, project, checkouts, last, links)
        results.append((project_folder(project), _Group(project, ""), done))
    # Backwards, so that the first change to a file counts: two folders here can change the same one there
    held = {
        f"{there}/{write.name}": None if write.before is None else digest(write.before)
        for there, _, result in reversed(results)
        for write in reversed(result.writes)
        if write.side is Side.REPO
    }
    report = Report(
        tuple(_change(group, write) for _, group, result in results for write in result.writes),
        (),
        left_out | {group.file(name): why for _, group, result in results for name, why in result.left_out.items()},
        tuple(group.file(name) for _, group, result in results for name in sorted(result.busy)),
    )
    return last, held, report


def _without_links(scope: Scope, links: Collection[str]) -> tuple[Scope, dict[File, str]]:
    """The scope without the projects whose place in the memory repo is a link or is in one, and what that leaves out.
    For checkouts, that place is the file's. Without any project if Claude Code is off."""
    if CLAUDE_CODE.name not in scope.agents:
        return replace(scope, projects={}, checkouts={}), {}
    projects = {name: held for name, held in scope.projects.items() if not link_at(repo_folder(name), links)}
    checkouts = {
        name: held
        for name, held in scope.checkouts.items()
        if not link_at(f"{project_folder(name)}/{personal.LOCAL}", links)
    }
    left_out = {File(name, NOTES): LINK for name in scope.projects if name not in projects}
    left_out |= {File(name, personal.LOCAL): LINK for name in scope.checkouts if name not in checkouts}
    return replace(scope, projects=projects, checkouts=checkouts), left_out


def _shares(home: Home, scope: Scope) -> bool:
    """Whether this machine keeps Claude Code's skills the same as those in ~/.agents/skills."""
    return any(tree.shared_with for tree in _trees(home, scope))


def _record_sharing(copy: WorkingCopy, machine: str, *, sharing: bool) -> None:
    """Say in the memory repo whether this machine shares its skills: a file of its own, so that no two machines change
    the same one. Nothing is written while there are no skills to share."""
    record = copy.files / SHARING / record_name(machine)
    if not sharing:
        record.unlink(missing_ok=True)
    elif (copy.files / SHARED.repo_home).is_dir():
        record.parent.mkdir(exist_ok=True)
        record.write_bytes(json.dumps({"machine": machine, "across_agents": [SKILLS_SHARED]}).encode() + b"\n")


def record_name(machine: str) -> str:
    """The file that says a machine shares, by its name. Any character a system could refuse is written as %XX."""
    name = quote(machine, safe=" -_.")
    return f"{name if portable(name) and not name.endswith((' ', '.')) else '%' + name}.json"


def others_share(copy: WorkingCopy, machine: str) -> bool:
    """Whether the memory repo records that another machine shares its skills between agents."""
    return bool(_sharing(copy) - {machine})


def _sharing(copy: WorkingCopy) -> set[str]:
    """The names of the machines that shared their skills at the last fetch."""
    found = set()
    for text in copy.stored([SHARING])[SHARING].values():
        with suppress(ValueError, KeyError, TypeError):
            found.add(str(json.loads(text or b"")["machine"]))
    return found


def _home_folders(home: Home, scope: Scope) -> tuple[Folder, ...]:
    """The folders to sync the user's own files in: those of the agents that are on and used on this machine."""
    if not scope.instructions:
        return ()
    agents = [agent for agent in AGENTS if agent.name in scope.agents and home.has(agent)]
    return folders_of(agents, share_skills=scope.share_skills)


def _trees(home: Home, scope: Scope) -> list[Tree]:
    """The folders of rules and of skills to sync, in those that _home_folders gives."""
    trees = [tree for folder in _home_folders(home, scope) for tree in TREES if tree.folder == folder]
    return [SHARED_SKILLS if tree == SKILLS and scope.share_skills else tree for tree in trees]


def _trees_and_links(home: Home, scope: Scope, links: Collection[str]) -> tuple[list[Tree], list[Tree]]:
    """Those to sync, and those that are links, here or in the memory repo, which memloft leaves alone."""
    trees = _trees(home, scope)
    linked = [tree for tree in trees if is_a_link(home.of(tree.folder) / tree.name) or link_at(tree.pair.repo, links)]
    return [tree for tree in trees if tree not in linked], linked


def _group(tree: Tree) -> _Group:
    return _Group(None, f"{tree.name}/", tree.folder.shown)


def _keep_flags(earlier: Manifest, new: Manifest) -> Manifest:
    """The new manifest, with the notes an earlier attempt kept though one side had deleted them still flagged. If one
    folder on this machine deleted the note and another changed it, that attempt brought it back, so to the next one it
    is the same in both."""
    folders = {}
    for pair, entries in new.folders.items():
        kept = {(name, entry.digest) for name, entry in earlier.entries(pair).items() if entry.kept}
        folders[pair] = {
            name: replace(entry, kept=entry.kept or (name, entry.digest) in kept) for name, entry in entries.items()
        }
    return replace(new, folders=folders)


def _message(report: Report, *, sharing: bool) -> str:
    sent = [change.file for change in report.changes if change.origin is Side.MACHINE]
    at_home = {replace(file, path=original_name(file.path)) for file in sent if file.project is None}
    parts = sorted(file.path for file in at_home if "/" not in file.path)
    for what, folder in (("rules", RULES), ("instructions files", INSTRUCTIONS), ("skills", SKILLS)):
        found = [file for file in at_home if file.path.startswith(f"{folder.name}/")]
        if len(found) == 1:
            # Two agents can have a skill of the same name
            parts.append(found[0].path if found[0].home == CLAUDE.shown else str(found[0]))
        elif found:
            parts.append(f"{len(found)} {what}")
    for what, are_notes in (("the notes", True), ("the personal files", False)):
        projects = sorted({f.project for f in sent if f.project and f.path.startswith(NOTES) is are_notes})
        if projects:
            parts.append(f"{what} of {projects[0] if len(projects) == 1 else f'{len(projects)} projects'}")
    if not parts:  # only this machine's file in SHARING changed
        return "Share skills between agents" if sharing else "Stop sharing skills between agents"
    return f"Sync {' and '.join(filter(None, [', '.join(parts[:-1]), *parts[-1:]]))}"


def _previews(home: Home, copy: WorkingCopy, scope: Scope, last: Manifest) -> _Previews:
    """What a sync would do."""
    links = copy.links()
    scope, left_out = _without_links(scope, links)
    last = _forget_agents_skills(home, scope, _without_new_folders(home, scope, last))
    own = _home_folders(home, scope)
    places = [folder.repo_home for folder in own]
    places += [*map(project_folder, scope.checkouts)]
    stored_trees = [tree.pair.repo for tree in _trees(home, scope)]
    stored_trees += [*map(repo_folder, scope.projects)]
    stored = copy.stored(places, trees=stored_trees)
    previews = _Previews([], left_out)
    for folder in own:
        root, whole = home.of(folder), _Group(None, "", folder.shown)
        if folder.file and link_at(f"{folder.repo_home}/{folder.file}", links):
            left_out[whole.file(folder.file)] = LINK
        elif folder.file:
            there = sort_out(stored[folder.repo_home], "", partial(is_own_file, folder))
            previews.files.append((whole, preview_own_file(folder, root, there, last)))
    trees, linked = _trees_and_links(home, scope, links)
    left_out |= {File(None, tree.name, tree.folder.shown): LINK for tree in linked}
    for repo in dict.fromkeys(tree.pair.repo for tree in trees):
        together = [(tree, home.of(tree.folder)) for tree in trees if tree.pair.repo == repo]
        found_in = preview_together(together, stored[repo], last)
        previews.files.extend((_group(tree), preview) for tree, preview in found_in.items())
    for project, folders in scope.projects.items():
        # The allowlist is the same for each of the folders
        notes = sort_out(stored[repo_folder(project)], memory_place(folders[0]), nested=True)
        found = preview_project(home.claude_projects, notes, project, folders, last)
        previews.files.append((_Group(project, NOTES), found))
    for project, paths in scope.checkouts.items():
        local = preview_checkouts(stored[project_folder(project)], project, paths, last)
        previews.files.append((_Group(project, ""), local.files))
        left_out |= {File(project, name): why for name, why in local.left_out.items()}
    for group, preview in previews.files:
        left_out |= {group.file(name): why for name, why in preview.left_out.items()}
    return previews


def _waiting(group: _Group, preview: Preview) -> set[Change]:
    """What the next sync would move, as docs/cli.md lists it. A note changed on both sides is listed for both, and
    under its own name: the second version the sync will make of it doesn't exist yet."""
    here = {name for notes in preview.machine.values() for name in notes.before}
    held = preview.repo.before if preview.held is None else preview.held
    stored = {name: lf(text) for name, text in held.items()}
    found = set()

    def add(name: str, kind: Kind, origin: Side) -> None:
        found.add(Change(group.file(name), kind, origin))

    for name, before, after in preview.repo.differences():
        if name in here or before is not None:
            add(name, kind_of(before, after), Side.MACHINE)
        else:
            add(original_name(name), Kind.CHANGED, Side.MACHINE)
    for notes in preview.machine.values():
        for name, before, after in notes.differences():
            # What comes from another checkout, or another agent's folder, on this machine isn't the repo's
            if stored.get(name) == after:
                add(name, kind_of(before, after), Side.REPO)
    return found


def _edits(home: Home, group: _Group, preview: Preview) -> list[Edit]:
    edits = [Edit(group.file(name), None, *texts) for name, *texts in preview.repo.differences()]
    for folder, notes in preview.machine.items():
        edits += [Edit(group.file(name), folder, *texts) for name, *texts in notes.differences()]
        if group.prefix == NOTES:
            old, new = index.preview(home.claude_projects / folder / "memory", notes.before, notes.after)
            if old != new:
                edits.append(Edit(group.file(INDEX), folder, old, new))
    return edits


def _conflicts(home: Home, scope: Scope, last: Manifest) -> tuple[File, ...]:
    """Every conflict the manifest knows of, but for those of an agent that is off."""
    found: list[File] = []
    for folder in _home_folders(home, scope):
        found += [File(None, name, folder.shown) for name in waiting_conflicts(last.entries(home_pair(folder)))]
    for tree in _trees(home, scope):
        found += [_group(tree).file(name) for name in waiting_conflicts(last.entries(tree.pair))]
    if CLAUDE_CODE.name in scope.agents:
        for project, folders in scope.projects.items():
            found += [File(project, NOTES + name) for name in project_conflicts(project, folders, last)]
        for project, checkouts in scope.checkouts.items():
            found += [File(project, name) for name in checkout_conflicts(project, checkouts, last)]
    return tuple(sorted(_each_once(scope, found), key=place))


def _each_once(scope: Scope, conflicts: Iterable[File]) -> tuple[File, ...]:
    """The conflicts without doubles. One in a skill that agents share is in both folders, and is named in
    ~/.agents, where it is for every agent."""
    both = scope.share_skills
    return tuple(
        dict.fromkeys(
            replace(file, home=SHARED.shown)
            if both and (file.project, file.home) == (None, CLAUDE.shown) and file.path.startswith(SKILL_FILES)
            else file
            for file in conflicts
        )
    )


def place(file: File) -> tuple[str, str, str]:
    """What files are put in order by."""
    return file.project or "", file.home, file.path


def _in_order(changes: Iterable[Change]) -> tuple[Change, ...]:
    return tuple(sorted(changes, key=lambda c: (*place(c.file), c.origin, c.kind)))


def _change(group: _Group, write: Write) -> Change:
    origin = Side.REPO if write.side is Side.MACHINE else Side.MACHINE
    return Change(group.file(write.name), kind_of(write.before, write.after), origin)


def kind_of(before: bytes | None, after: bytes | None) -> Kind:
    if before is None:
        return Kind.ADDED
    return Kind.DELETED if after is None else Kind.CHANGED
