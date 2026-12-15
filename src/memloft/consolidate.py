"""memloft consolidate: have Claude Code settle what a sync can't, and open a pull request with what it proposes.

The work happens in a clone of its own, so a sync can run meanwhile. No memory on this machine changes. Only the record
of the last sync can: a note that one side deleted, or whose copy was deleted, stops being a conflict if Claude leaves
it as it is."""

from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from memloft import lock, manifest
from memloft.github import PullRequestError
from memloft.home import Home
from memloft.manifest import Manifest, Pair
from memloft.notes import REPO_HOME, repo_folder
from memloft.notes import project_of as project_of_folder
from memloft.proposals import HOME, Ask, Change, Files, Proposals, Task, consolidate, find_tasks, project_of
from memloft.sharing import copy_of
from memloft.versions import digest
from memloft.working_copy import WorkingCopy, real_url

# Every branch memloft pushes for a pull request starts with this, so that a later run can find it
BRANCH = "memloft/consolidate-"
TITLE = "Consolidate memories"
# GitHub refuses a pull request with more text than 65,536 characters
LONGEST_TEXT = 60_000


class ConsolidateError(Exception):
    """There is no pull request to show for it."""


class PullRequests(Protocol):
    """Where the memory repo's pull requests are: memloft.github, outside tests. Both raise PullRequestError."""

    def open_pull_requests(self, url: str) -> dict[str, str]: ...

    def create(self, url: str, branch: str, base: str, title: str, text: str) -> str: ...


@dataclass(frozen=True)
class Done:
    """link is None if there was nothing to open a pull request for."""

    link: str | None
    tasks: int  # the projects that had something to settle
    proposals: Proposals


def run(
    home: Home,
    url: str,
    *,
    machine: str,
    claude_md: bool,
    why_not_private: Callable[[str], str | None],
    ask: Callable[[], Ask],
    pull_requests: PullRequests,
    starting: Callable[[list[Task]], None],
    returning: Callable[[list[tuple[str, str]]], None],
    keeping: Callable[[list[str]], None],
    now: datetime,
) -> Done:
    """Consolidate what is in the memory repo now.

    url is the one this machine is set up with; claude_md says whether the user's CLAUDE.md is synced; ask gives what
    asks Claude Code, once there is something to ask; starting is told what it is about to be asked; returning is told
    which notes' copies come back with the next sync, each with the project it comes back to; keeping is told which
    notes stay though one side had deleted them."""
    real = real_url(url)
    problem = why_not_private(real)
    if problem:
        raise ConsolidateError(problem)
    copy = WorkingCopy(home.consolidation)
    copy.delete()  # one left from a run that was cut off
    try:
        copy.clone(url)
        if not copy.has_layout():
            raise ConsolidateError("the memory repo isn't set up yet: run memloft init")
        base = copy.branch()
        _refuse_a_second(copy, real, pull_requests)
        files = read_files(copy.files, claude_md=claude_md)
        tasks = find_tasks(files, *flagged(manifest.load(home.manifest, url)))
        if not tasks:
            return Done(None, 0, Proposals())
        asking = ask()
        starting(tasks)
        proposals = consolidate(files, tasks, asking, claude_md=claude_md)
        changes = {path: after for path, after in proposals.files().items() if after != files.get(path)}
        left = left_alone(tasks, proposals, changes)
        kept = kept_as_they_are(tasks, proposals, changes, files)
        if not changes:
            _settle(home, url, left, kept, returning, keeping)
            if proposals.failed:
                reasons = set(proposals.failed.values())  # often the same one for all, such as no sign-in
                raise ConsolidateError(reasons.pop() if len(reasons) == 1 else "; ".join(failures(proposals.failed)))
            return Done(None, len(tasks), proposals)
        branch = f"{BRANCH}{now.astimezone(UTC):%Y%m%d-%H%M%S}"
        copy.start_branch(branch)
        copy.commit(changes, TITLE, machine)
        copy.push(why_not_private)
        _settle(home, url, left, kept, returning, keeping)
        try:
            link = pull_requests.create(real, branch, base, TITLE, text(proposals))
        except PullRequestError as e:
            raise ConsolidateError(
                f"pushed the changes to the branch {branch} of the memory repo, but couldn't open a pull request: {e}. "
                f"Open one into {base} yourself"
            ) from e
        return Done(link, len(tasks), proposals)
    finally:
        copy.delete()


def _refuse_a_second(copy: WorkingCopy, url: str, pull_requests: PullRequests) -> None:
    """Stop if the user hasn't dealt with the last consolidation: a second one would propose the same changes again."""
    try:
        found = pull_requests.open_pull_requests(url)
    except PullRequestError:
        # Nothing says which pull requests are open. A branch that isn't merged is the closest to one.
        waiting = copy.unmerged(BRANCH)
        if waiting:
            raise ConsolidateError(
                f"the branch {waiting[0]} of the memory repo holds an earlier consolidation. Merge it, then delete it "
                "and run this again"
            ) from None
        return
    for branch, link in found.items():
        if branch.startswith(BRANCH):
            raise ConsolidateError(f"an earlier consolidation is still open: merge or close it first. {link}")


def read_files(root: Path, *, claude_md: bool) -> dict[str, bytes]:
    """The files in the memory repo that consolidation is about, by their path in it."""
    found: dict[str, bytes] = {}
    for path in (root / "claude-code").rglob("*.md"):
        name = path.relative_to(root).as_posix()
        # A link could lead to a file outside the repo
        if project_of(name) is not None and path.is_file() and not path.is_symlink():
            found[name] = path.read_bytes()
    return found if claude_md else {name: text for name, text in found.items() if not name.startswith(f"{REPO_HOME}/")}


def flagged(last: Manifest) -> tuple[set[str], set[tuple[str, str]]]:
    """The notes this machine flagged because one side deleted them and the other changed them, and those flagged
    because a copy was deleted from another project's folder, each with that project."""
    flags = list(_flags(last))
    kept = {path for pair, name, path in flags if not last.entries(pair)[name].copy_deleted}
    return kept, {(path, _project(pair)) for pair, name, path in flags if path not in kept}


def _flags(last: Manifest) -> Iterator[tuple[Pair, str, str]]:
    """Everything this machine flagged: where its entry is, and the note's path in the memory repo."""
    for pair, entries in last.folders.items():
        for name, entry in entries.items():
            copy = copy_of(name)
            if not entry.kept:
                continue
            if copy is None:
                yield pair, name, f"{pair.repo}/{name}"
            elif entry.origin:
                # The memory repo only has the note it is a copy of
                yield pair, name, f"{repo_folder(entry.origin)}/{copy.note}"


def _project(pair: Pair) -> str:
    return project_of_folder(pair.repo) or HOME


def left_alone(tasks: Collection[Task], proposals: Proposals, changes: Collection[str]) -> set[tuple[str, str]]:
    """The notes Claude was asked about because a copy was deleted, and left as they are, each with the project the
    copy was in: they are about it after all."""
    answered = [task for task in tasks if task.project not in proposals.failed]
    return {(path, project) for task in answered for path, project in task.copies if path not in changes}


def kept_as_they_are(
    tasks: Collection[Task], proposals: Proposals, changes: Collection[str], files: Files
) -> dict[str, str]:
    """The notes Claude was asked about because one side deleted them and the other changed them, and left as they are,
    each with the digest of the text it was shown."""
    answered = [task for task in tasks if task.project not in proposals.failed]
    return {path: digest(files[path]) for task in answered for path in task.kept if path not in changes}


def _settle(
    home: Home,
    url: str,
    left: Collection[tuple[str, str]],
    kept: Mapping[str, str],
    returning: Callable[[list[tuple[str, str]]], None],
    keeping: Callable[[list[str]], None],
) -> None:
    """Take the flags off what Claude left as it is. Otherwise it would stay a conflict, and every consolidation would
    ask about it again.

    left is from left_alone(): forget those copies, so that the next sync brings them back. kept is from
    kept_as_they_are(): those notes stay. A note with another text than Claude was shown keeps its flag."""
    if not left and not kept:
        return
    returned: set[tuple[str, str]] = set()
    stay: set[str] = set()
    with lock.hold(home.lock):
        last = manifest.load(home.manifest, url)  # a sync may have saved it since
        folders = {pair: dict(entries) for pair, entries in last.folders.items()}
        for pair, name, path in _flags(last):
            entry, copy = folders[pair][name], (path, _project(pair))
            if entry.copy_deleted:
                if copy in left:
                    del folders[pair][name]
                    returned.add(copy)
            elif kept.get(path) == entry.digest:
                folders[pair][name] = replace(entry, kept=False)
                stay.add(path)
        if returned or stay:
            manifest.save(home.manifest, replace(last, folders=folders))
    if returned:
        returning(sorted(returned))
    if stay:
        keeping(sorted(stay))


def name_of(project: str) -> str:
    return "your CLAUDE.md" if project == HOME else project


def failures(failed: Mapping[str, str]) -> list[str]:
    return [f"nothing proposed for {name_of(project)}: {reason}" for project, reason in failed.items()]


def text(proposals: Proposals) -> str:
    """The pull request's text: every change and why, since the user decides by it."""
    parts = [
        "`memloft consolidate` had Claude Code propose these changes. Check each one against the diff: nothing reaches "
        "your machines until you merge this and they sync. To keep a file as it was, undo its change on this branch "
        "before you merge.",
    ]
    for project, changes in proposals.changes.items():
        title = "Your CLAUDE.md" if project == HOME else project
        parts.append(f"## {title}\n\n" + "\n".join(_line(change) for change in changes))
    if proposals.failed:
        parts.append("## Not done\n\n" + "\n".join(f"- {line}" for line in failures(proposals.failed)))
    whole = "\n\n".join(parts) + "\n"
    if len(whole) > LONGEST_TEXT:
        whole = whole[:LONGEST_TEXT].rpartition("\n")[0] + "\n\nThe list is cut off here: the diff has the rest.\n"
    return whole


def _line(change: Change) -> str:
    what = "Added" if change.before is None else "Deleted" if change.after is None else "Changed"
    return f"- **{what}** `{change.path}`: {change.reason}"
