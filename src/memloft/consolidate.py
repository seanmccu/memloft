"""memloft consolidate: have a coding agent settle what a sync can't, and open a pull request with what it proposes.

The work happens in a clone of its own, so a sync can run meanwhile. No memory on this machine changes. Only the record
of the last sync can: a note that one side deleted stops being a conflict if the agent leaves it as it is."""

from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from memloft import lock, manifest
from memloft.agents import AGENTS, folders_of
from memloft.github import PullRequestError
from memloft.home import Home
from memloft.manifest import Manifest, Pair
from memloft.notes import link_at
from memloft.progress import CHECKING, CLONING, PUSHING, Step
from memloft.proposals import MY_SKILLS, NAMES, Ask, Change, Files, Proposals, Task, consolidate, find_tasks, project_of
from memloft.versions import digest, lf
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
    agents: Collection[str],
    instructions: bool,
    share_skills: bool,
    why_not_private: Callable[[str], str | None],
    asked: str,
    ask: Callable[[], Ask],
    pull_requests: PullRequests,
    starting: Callable[[list[Task]], None],
    keeping: Callable[[list[str]], None],
    now: datetime,
    step: Step = lambda _: None,
) -> Done:
    """Consolidate what is in the memory repo now.

    url is the one this machine is set up with; agents names those that are on; instructions says whether the user's
    instructions and skills are synced, and share_skills whether agents share the skills; asked is the agent's name, as
    the user is told; ask gives what asks it, once there is something to ask; starting is told what it is about to be
    asked; keeping is told which notes stay though one side had deleted them; step is told what is done next."""
    step(CHECKING)
    real = real_url(home.root, url)
    problem = why_not_private(real)
    if problem:
        raise ConsolidateError(problem)
    step(CLONING)
    copy = WorkingCopy(home.consolidation)
    copy.delete()  # one left from a run that was cut off
    try:
        copy.clone(url)
        if not copy.has_layout():
            raise ConsolidateError("the memory repo isn't set up yet: run memloft init")
        base = copy.branch()
        step("looking for an earlier consolidation")
        _refuse_a_second(copy, real, pull_requests)
        step("looking for conflicts and duplicates")
        files = read_files(copy.files, agents, instructions=instructions, share_skills=share_skills, links=copy.links())
        tasks = find_tasks(files, kept_notes(manifest.load(home.manifest, url)))
        if not tasks:
            return Done(None, 0, Proposals())
        asking = ask()
        starting(tasks)

        def say_asking(project: str, number: int) -> None:
            step(f"waiting for {asked}: {name_of(project)} ({number} of {len(tasks)})")

        proposals = consolidate(files, tasks, asking, claude_md=instructions, asking=say_asking)
        changes = {path: after for path, after in proposals.files().items() if after != files.get(path)}
        kept = kept_as_they_are(tasks, proposals, changes, files)
        if not changes:
            _settle(home, url, kept, keeping, step)
            if proposals.failed:
                reasons = set(proposals.failed.values())  # often the same one for all, such as no sign-in
                raise ConsolidateError(reasons.pop() if len(reasons) == 1 else "; ".join(failures(proposals.failed)))
            return Done(None, len(tasks), proposals)
        branch = f"{BRANCH}{now.astimezone(UTC):%Y%m%d-%H%M%S}"
        copy.start_branch(branch)
        copy.commit(changes, TITLE, machine)
        step(PUSHING)
        copy.push(why_not_private)
        _settle(home, url, kept, keeping, step)
        step("opening the pull request")
        try:
            link = pull_requests.create(real, branch, base, TITLE, text(proposals, asked))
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


def read_files(
    root: Path,
    agents: Collection[str],
    *,
    instructions: bool,
    share_skills: bool = False,
    links: Collection[str] = (),
) -> dict[str, bytes]:
    """The files in the memory repo that consolidation is about, by their path in it, with Linux line endings. Those of
    an agent that is off aren't, nor are the skills Claude Code had to itself before this machine shared them. links
    are the memory repo's: nothing behind one is read."""
    found: dict[str, bytes] = {}
    skipped: set[str | None] = {None} if instructions else {None, *NAMES}
    if share_skills:
        skipped.add(MY_SKILLS)
    for folder in folders_of([agent for agent in AGENTS if agent.name in agents], share_skills=share_skills):
        for path in (root / folder.name).rglob("*.md"):
            name = path.relative_to(root).as_posix()
            if project_of(name) not in skipped and link_at(name, links) is None and path.is_file():
                found[name] = lf(path.read_bytes())
    return found


def kept_notes(last: Manifest) -> set[str]:
    """The notes this machine flagged because one side deleted them and the other changed them."""
    return {path for _, _, path in _flags(last)}


def _flags(last: Manifest) -> Iterator[tuple[Pair, str, str]]:
    """Everything this machine flagged: where its entry is, and the note's path in the memory repo."""
    for pair, entries in last.folders.items():
        for name, entry in entries.items():
            if entry.kept:
                yield pair, name, f"{pair.repo}/{name}"


def kept_as_they_are(
    tasks: Collection[Task], proposals: Proposals, changes: Collection[str], files: Files
) -> dict[str, str]:
    """The notes the agent was asked about because one side deleted them and the other changed them, and left as they
    are, each with the digest of the text it was shown."""
    answered = [task for task in tasks if task.project not in proposals.failed]
    return {path: digest(files[path]) for task in answered for path in task.kept if path not in changes}


def _settle(home: Home, url: str, kept: Mapping[str, str], keeping: Callable[[list[str]], None], step: Step) -> None:
    """Take the flags off what the agent left as it is. Otherwise it would stay a conflict, and every consolidation
    would ask about it again.

    kept is from kept_as_they_are(). A note with another text than the agent was shown keeps its flag."""
    if not kept:
        return
    stay: set[str] = set()
    with lock.hold(home.lock, lambda: step("waiting for another memloft")):
        last = manifest.load(home.manifest, url)  # a sync may have saved it since
        folders = {pair: dict(entries) for pair, entries in last.folders.items()}
        for pair, name, path in _flags(last):
            entry = folders[pair][name]
            if kept.get(path) == entry.digest:
                folders[pair][name] = replace(entry, kept=False)
                stay.add(path)
        if stay:
            manifest.save(home.manifest, replace(last, folders=folders))
    if stay:
        keeping(sorted(stay))


def name_of(project: str) -> str:
    return NAMES.get(project, project)


def failures(failed: Mapping[str, str]) -> list[str]:
    return [f"nothing proposed for {name_of(project)}: {reason}" for project, reason in failed.items()]


def text(proposals: Proposals, asked: str) -> str:
    """The pull request's text: every change and why, since the user decides by it."""
    parts = [
        f"`memloft consolidate` had {asked} propose these changes. Check each one against the diff: nothing reaches "
        "your machines until you merge this and they sync. To keep a file as it was, undo its change on this branch "
        "before you merge.",
    ]
    for project, changes in proposals.changes.items():
        title = name_of(project)
        if project in NAMES:
            title = title[0].upper() + title[1:]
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
