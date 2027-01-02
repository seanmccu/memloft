"""What memloft does on each of an agent's hook events: memloft hooks run.

A session is never blocked: whatever goes wrong is said to the user, and the session carries on."""

import hashlib
import json
import logging
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from memloft import hook_state
from memloft.agents import CLAUDE_CODE, Agent, Folder
from memloft.allowlist import allowed
from memloft.git import GitError
from memloft.home import Home
from memloft.machine_sync import SKILL_FILES, STARTED_OVER, Change, File, Kind, NotReady, Report
from memloft.manifest import ManifestError
from memloft.sync import Side
from memloft.trees import walk

# Claude Code cuts a hook's answer at 10,000 characters, and MEMORY.md lists every note anyway
MOST_NAMES = 50

FAILURES = (GitError, ManifestError, NotReady, OSError)

# How long an attempt took, as in curl's "after 2057 ms". Any other number, such as a port, is part of the reason
TIME = re.compile(r"\b[\d.]+ (?:ms|milliseconds?|seconds?)\b")

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Event:
    name: str  # one of the agent's hooks. The caller leaves any other alone
    folder: str  # where the session is


@dataclass(frozen=True)
class Work:
    """What the hooks need done, all of it slow but fingerprint."""

    sync: Callable[[], Report]
    has_changes: Callable[[], bool]  # whether a change on this machine waits to be pushed. Uses no network
    fingerprint: Callable[[], str]  # differs once a note on this machine does
    project: Callable[[str], str | None]  # the key of the project a folder is in
    not_local: Callable[[], str | None] = lambda: None  # what to tell the user if some notes aren't in local files


@dataclass(frozen=True)
class Answer:
    for_model: str | None = None
    for_user: tuple[str, ...] = ()


def read_event(data: bytes, environ: Mapping[str, str]) -> Event:
    """The event an agent passes on standard input."""
    try:
        event = json.loads(data)
        # A session can change directory, and CLAUDE_PROJECT_DIR stays the one it started in
        folder = environ.get("CLAUDE_PROJECT_DIR") or event["cwd"]
        return Event(str(event["hook_event_name"]), str(folder))
    except (ValueError, KeyError, TypeError) as e:
        raise ValueError("standard input doesn't hold an agent's hook event") from e


def to_json(event: str, answer: Answer, agent: Agent = CLAUDE_CODE) -> str:
    """The answer, as the agent reads it from a hook's standard output. Empty if there is nothing to say."""
    out: dict[str, object] = {}
    said = "\n".join(f"memloft: {line}" for line in answer.for_user)
    if agent.shows_messages:
        if said:
            out["systemMessage"] = said
        if answer.for_model:
            out["hookSpecificOutput"] = {"hookEventName": event, "additionalContext": answer.for_model}
    elif event == "SessionStart":  # after a turn, all an answer can do is make the agent go on working
        # It can leave that out, so memloft doesn't take it as said
        ask = f"Tell the user this before anything else. memloft sync shows it too:\n{said}" if said else None
        context = "\n\n".join(filter(None, [ask, answer.for_model]))
        if context:
            out["additionalContext"] = context
    return json.dumps(out) if out else ""


def handle(event: Event, home: Home, work: Work, agent: Agent = CLAUDE_CODE) -> Answer:
    if not home.repo.exists():
        # Said when a session starts, not after every turn
        said = (
            "this machine isn't set up, so nothing is synced: run memloft init or memloft join, or memloft hooks remove"
        )
        return Answer(for_user=(said,) if event.name == "SessionStart" else ())
    if event.name == "Stop":
        return Answer(for_user=_push(home, work, agent))
    return _pull(event, home, work, agent)


def fingerprint(folders: Mapping[Folder, Path]) -> str:
    """Changes when a synced file in one of these folders, such as ~/.claude, is added, changed or deleted. It only
    looks at sizes and times, which takes a few milliseconds, so it can run after every turn."""
    found = hashlib.sha256()
    for folder, root in folders.items():
        for path in sorted(_candidates(folder, root)):
            name = path.relative_to(root).as_posix()
            if allowed(name, folder):
                try:
                    about = path.lstat()
                except FileNotFoundError:
                    continue  # deleted just now
                line = f"{folder.name}/{name}\0{about.st_size}\0{about.st_mtime_ns}\0"
                found.update(line.encode("utf-8", "surrogateescape"))
    return found.hexdigest()


def _candidates(folder: Folder, root: Path) -> set[Path]:
    """Every file in a folder that may be synced, and some that may not."""
    paths: set[Path] = set()
    for pattern in folder.patterns:
        top, deep, _ = pattern.partition("/**/")
        if not deep:
            paths |= set(root.glob(pattern))
        else:
            # Walk from the first folder in the pattern with no wildcard. The names it yields are still checked against
            # the allowlist, since a folder that matches a wildcard may hold ones the pattern leaves out.
            parts = top.split("/")
            start = 0
            while start < len(parts) and not any(char in parts[start] for char in "*?["):
                start += 1
            base = root.joinpath(*parts[:start])
            if base.is_dir():
                paths |= {base / name for name, _ in walk(base)}
    return paths


def _push(home: Home, work: Work, agent: Agent) -> tuple[str, ...]:
    """Sync if a note on this machine changed. Returns what to tell the user."""
    # Taken first: a note that changes from here on makes the next turn look again
    mark = work.fingerprint()
    last = hook_state.load(home.hook_state)
    if mark == last.checked:
        return ()
    said: tuple[str, ...] = ()
    try:
        if work.has_changes():
            # Claude isn't told what it brought in: an answer to Stop would make it go on working
            said = _worth_saying(home, work.sync(), agent)
    except FAILURES as e:
        # The change still waits, so every turn tries again. The same failure is only worth saying once.
        said = _failed(home, e, agent)
        return () if last.failure is not None and _reason(last.failure) == _reason(str(e)) else said
    hook_state.update(home, lambda state: (replace(state, checked=mark), None))
    return said


def _pull(event: Event, home: Home, work: Work, agent: Agent) -> Answer:
    """Sync, and tell the model what that brought in, in the session's project or in the folders the agent reads."""
    try:
        done = work.sync()
        said = _worth_saying(home, done, agent)
        # Not after every turn: it stays true until the user turns it off
        not_local = work.not_local() if agent.project_notes else None
    except FAILURES as e:
        return Answer(for_user=_failed(home, e, agent))
    if not_local:
        said = (*said, not_local)
    arrived = [change for change in done.changes if change.origin is Side.REPO]
    if not arrived:
        return Answer(for_user=said)
    # Another agent's files are nothing to this one
    project = work.project(event.folder) if agent.project_notes else None
    homes = {folder.shown for folder in agent.folders}
    mine = (c for c in arrived if (c.file.home in homes if c.file.project is None else c.file.project == project))
    return Answer(describe(mine, home.user, agent), said)


def _worth_saying(home: Home, done: Report, agent: Agent) -> tuple[str, ...]:
    """What to tell the user about a sync: conflicts they don't know of, and a memory repo that was started over. If
    the agent doesn't show it to them, it is said again until one that does, or memloft sync, has said it."""
    news = hook_state.record(home, done, said=agent.shows_messages)
    found = tuple(f"conflict: {file} waits for consolidation" for file in _most(news.conflicts))
    return (STARTED_OVER, *found) if news.started_over else found


def _reason(failure: str) -> str:
    """Why a sync failed: the same for every attempt that fails for one reason."""
    return TIME.sub("", failure)


def _failed(home: Home, problem: Exception, agent: Agent) -> tuple[str, ...]:
    # Every time, also when the user isn't told again
    _log.warning(f"the sync failed: {problem}")
    if agent.shows_messages:
        hook_state.update(home, lambda state: (replace(state, failure=str(problem)), None))
    return (f"the sync failed, and the next one tries again: {problem}",)


def describe(changes: Iterable[Change], user: Path, agent: Agent = CLAUDE_CODE) -> str | None:
    """The line for the model, with each file once: a sync that had to merge twice can have changed one twice.

    A file outside a project is named by its full path in user, the user's home folder: a model can take ~ for another
    folder, as Copilot CLI's did on Windows with C:\\Users\\Public. Skills aren't named to an agent that reloads
    them itself."""
    kinds: dict[File, Kind] = {}
    for change in changes:
        path = change.file.path
        if agent.reloads_skills and change.file.project is None and path.startswith(SKILL_FILES):
            continue
        was_added = kinds.get(change.file) is Kind.ADDED
        kinds[change.file] = Kind.ADDED if was_added and change.kind is Kind.CHANGED else change.kind
    if not kinds:
        return None
    parts = []
    for kind, word in ((Kind.ADDED, "new"), (Kind.CHANGED, "changed"), (Kind.DELETED, "deleted")):
        names = sorted(_name(file, user) for file, its_kind in kinds.items() if its_kind is kind)
        if names:
            more = f" and {len(names) - MOST_NAMES} more" if len(names) > MOST_NAMES else ""
            parts.append(f"{word}: {', '.join(_most(names))}{more}")
    if not agent.project_notes:
        return (
            "memloft synced the user's instructions and skills, so those loaded in this conversation may be out of "
            f"date. What differs: {'; '.join(parts)}. Read the files that matter to the task."
        )
    return (
        "memloft synced the user's memories, so the MEMORY.md, CLAUDE.md or rules loaded in this conversation may be "
        f"out of date. What differs: {'; '.join(parts)}. A name alone is a note in this project's memory folder. "
        "Read the files that matter to the task."
    )


def _name(file: File, user: Path) -> str:
    if file.project is None:
        return str(user / file.home.removeprefix("~/") / file.path)
    note = file.path.removeprefix("memory/")
    return note if note != file.path else f"{file.path} (in the project's checkout)"


def _most[T](items: Iterable[T]) -> list[T]:
    return list(items)[:MOST_NAMES]
