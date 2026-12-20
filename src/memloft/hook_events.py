"""What memloft does on each of Claude Code's hook events: memloft hooks run.

A session is never blocked: whatever goes wrong is said to the user, and the session carries on."""

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from memloft import hook_state
from memloft.agents import CLAUDE_CODE, Folder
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
    for_claude: str | None = None
    for_user: tuple[str, ...] = ()


def read_event(data: bytes, environ: Mapping[str, str]) -> Event:
    """The event Claude Code passes on standard input."""
    try:
        event = json.loads(data)
        # A session can change directory, and CLAUDE_PROJECT_DIR stays the one it started in
        folder = environ.get("CLAUDE_PROJECT_DIR") or event["cwd"]
        return Event(str(event["hook_event_name"]), str(folder))
    except (ValueError, KeyError, TypeError) as e:
        raise ValueError("standard input doesn't hold one of Claude Code's hook events") from e


def to_json(event: str, answer: Answer) -> str:
    """The answer, as Claude Code reads it from a hook's standard output. Empty if there is nothing to say."""
    out: dict[str, object] = {}
    if answer.for_user:
        out["systemMessage"] = "\n".join(f"memloft: {line}" for line in answer.for_user)
    if answer.for_claude:
        out["hookSpecificOutput"] = {"hookEventName": event, "additionalContext": answer.for_claude}
    return json.dumps(out) if out else ""


def handle(event: Event, home: Home, work: Work) -> Answer:
    if not home.repo.exists():
        # Said when a session starts, not after every turn
        said = (
            "this machine isn't set up, so nothing is synced: run memloft init or memloft join, or memloft hooks remove"
        )
        return Answer(for_user=(said,) if event.name == "SessionStart" else ())
    if event.name == "Stop":
        return Answer(for_user=_push(home, work))
    return _pull(event, home, work)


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
        elif (root / top).is_dir():
            paths |= {root / top / name for name, _ in walk(root / top)}
    return paths


def _push(home: Home, work: Work) -> tuple[str, ...]:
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
            said = _worth_saying(home, work.sync())
    except FAILURES as e:
        # The change still waits, so every turn tries again. The same failure is only worth saying once.
        said = _failed(home, e)
        return () if last.failure == str(e) else said
    hook_state.update(home, lambda state: (replace(state, checked=mark), None))
    return said


def _pull(event: Event, home: Home, work: Work) -> Answer:
    """Sync, and tell Claude what that brought in, in the session's project or in ~/.claude itself."""
    try:
        done = work.sync()
        said = _worth_saying(home, done)
        # Not after every turn: it stays true until the user turns it off
        not_local = work.not_local()
    except FAILURES as e:
        return Answer(for_user=_failed(home, e))
    if not_local:
        said = (*said, not_local)
    arrived = [change for change in done.changes if change.origin is Side.REPO]
    if not arrived:
        return Answer(for_user=said)
    project = work.project(event.folder)
    # Another agent's files are nothing to Claude
    homes = {folder.shown for folder in CLAUDE_CODE.folders}
    mine = (c for c in arrived if (c.file.home in homes if c.file.project is None else c.file.project == project))
    return Answer(describe(mine), said)


def _worth_saying(home: Home, done: Report) -> tuple[str, ...]:
    """What to tell the user about a sync: conflicts that are new since the one before, and a memory repo that was
    started over."""
    found = tuple(f"conflict: {file} waits for consolidation" for file in _most(hook_state.record(home, done)))
    return (STARTED_OVER, *found) if done.started_over else found


def _failed(home: Home, problem: Exception) -> tuple[str, ...]:
    hook_state.update(home, lambda state: (replace(state, failure=str(problem)), None))
    return (f"the sync failed, and the next one tries again: {problem}",)


def describe(changes: Iterable[Change]) -> str | None:
    """The line for Claude, with each note once: a sync that had to merge twice can have changed one twice.

    Skills aren't named, since a session takes up changes to those itself."""
    kinds: dict[File, Kind] = {}
    for change in changes:
        path = change.file.path
        if change.file.project is None and path.startswith(SKILL_FILES):
            continue
        was_added = kinds.get(change.file) is Kind.ADDED
        kinds[change.file] = Kind.ADDED if was_added and change.kind is Kind.CHANGED else change.kind
    if not kinds:
        return None
    parts = []
    for kind, word in ((Kind.ADDED, "new"), (Kind.CHANGED, "changed"), (Kind.DELETED, "deleted")):
        names = sorted(_name(file) for file, its_kind in kinds.items() if its_kind is kind)
        if names:
            more = f" and {len(names) - MOST_NAMES} more" if len(names) > MOST_NAMES else ""
            parts.append(f"{word}: {', '.join(_most(names))}{more}")
    return (
        "memloft synced the user's memories, so the MEMORY.md, CLAUDE.md or rules loaded in this conversation may be "
        f"out of date. What differs: {'; '.join(parts)}. A name alone is a note in this project's memory folder. "
        "Read the files that matter to the task."
    )


def _name(file: File) -> str:
    if file.project is None:
        return str(file)
    note = file.path.removeprefix("memory/")
    return note if note != file.path else f"{file.path} (in the project's checkout)"


def _most[T](items: Iterable[T]) -> list[T]:
    return list(items)[:MOST_NAMES]
