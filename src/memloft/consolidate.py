"""memloft consolidate: have Claude Code settle what a sync can't, and open a pull request with what it proposes.

The work happens in a clone of its own, so a sync can run meanwhile, and nothing on this machine changes."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from memloft import manifest
from memloft.github import PullRequestError
from memloft.home import Home
from memloft.manifest import Manifest
from memloft.notes import REPO_HOME, repo_folder
from memloft.proposals import HOME, Ask, Change, Proposals, Task, consolidate, find_tasks, project_of
from memloft.sharing import copy_of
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
    now: datetime,
) -> Done:
    """Consolidate what is in the memory repo now.

    url is the one this machine is set up with; claude_md says whether the user's CLAUDE.md is synced; ask gives what
    asks Claude Code, once there is something to ask; starting is told what it is about to be asked."""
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
        if not changes:
            if proposals.failed:
                reasons = set(proposals.failed.values())  # often the same one for all, such as no sign-in
                raise ConsolidateError(reasons.pop() if len(reasons) == 1 else "; ".join(failures(proposals.failed)))
            return Done(None, len(tasks), proposals)
        branch = f"{BRANCH}{now.astimezone(UTC):%Y%m%d-%H%M%S}"
        copy.start_branch(branch)
        copy.commit(changes, TITLE, machine)
        copy.push(why_not_private)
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
    kept: set[str] = set()
    copies: set[tuple[str, str]] = set()
    for pair, entries in last.folders.items():
        for name, entry in entries.items():
            if not entry.kept:
                continue
            copy, project = copy_of(name), project_of(f"{pair.repo}/{name}")
            if copy is None:
                kept.add(f"{pair.repo}/{name}")
            elif entry.origin and project:
                # The memory repo only has the note it is a copy of
                copies.add((f"{repo_folder(entry.origin)}/{copy.note}", project))
    return kept, copies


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
