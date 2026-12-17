"""What memloft does on each of Claude Code's hook events: memloft hooks run.

A session is never blocked: whatever goes wrong is said to the user, and the session carries on."""

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from memloft import hook_state
from memloft.allowlist import PATTERNS, allowed
from memloft.git import GitError
from memloft.home import Home
from memloft.hook_state import Arrival, State
from memloft.machine_sync import SKILL_FILES, File, Kind, NotReady, Report
from memloft.manifest import ManifestError
from memloft.rules import RULES
from memloft.trees import walk

# Claude Code cuts a hook's answer at 10,000 characters, and MEMORY.md lists every note anyway
MOST_NAMES = 50

FAILURES = (GitError, ManifestError, NotReady, OSError)


@dataclass(frozen=True)
class Event:
    name: str  # SessionStart, UserPromptSubmit or Stop. Any other is ignored
    session: str
    folder: str  # where the session is


@dataclass(frozen=True)
class Work:
    """What the hooks need done, all of it slow but fingerprint."""

    sync: Callable[[], Report]
    has_changes: Callable[[], bool]  # whether a change on this machine waits to be pushed. Uses no network
    fingerprint: Callable[[], str]  # differs once a note on this machine does
    project: Callable[[str], str | None]  # the key of the project a folder is in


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
        return Event(str(event["hook_event_name"]), str(event["session_id"]), str(folder))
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


def handle(event: Event, home: Home, work: Work, *, pull_seconds: float, now: float) -> Answer:
    if event.name not in ("SessionStart", "UserPromptSubmit", "Stop"):
        return Answer()
    if not home.repo.exists():
        # Said once a session, not on every message
        said = (
            "this machine isn't set up, so nothing is synced: run memloft init or memloft join, or memloft hooks remove"
        )
        return Answer(for_user=(said,) if event.name == "SessionStart" else ())
    if event.name == "Stop":
        return Answer(for_user=_push(home, work, now))

    def arrive(state: State) -> tuple[State, bool]:
        due = event.name == "SessionStart" or state.pull_is_due(now, pull_seconds)
        # Noted before the pull, so that other sessions don't pull too, and one that fails isn't tried on every message
        return replace(state.seen(event.session, now), pulled=now if due else state.pulled), due

    due = hook_state.update(home, arrive)
    for_user = _pull(home, work) if due else ()
    return Answer(_news(event, home, work, now), for_user)


def fingerprint(claude: Path) -> str:
    """Changes when a synced file in ~/.claude is added, changed or deleted. It only looks at sizes and times,
    which takes a few milliseconds, so it can run after every turn."""
    found = hashlib.sha256()
    paths = {path for pattern in PATTERNS if "**" not in pattern for path in claude.glob(pattern)}
    rules = claude / RULES.pair.machine
    if rules.is_dir():
        paths |= {rules / name for name, _ in walk(rules)}
    for path in sorted(paths):
        name = path.relative_to(claude).as_posix()
        if allowed(name):
            try:
                about = path.lstat()
            except FileNotFoundError:
                continue  # deleted just now
            found.update(f"{name}\0{about.st_size}\0{about.st_mtime_ns}\0".encode("utf-8", "surrogateescape"))
    return found.hexdigest()


def _push(home: Home, work: Work, now: float) -> tuple[str, ...]:
    """Sync if a note on this machine changed. Returns what to tell the user."""
    # Taken first: a note that changes from here on makes the next turn look again
    mark = work.fingerprint()
    last = hook_state.load(home.hook_state)
    if mark == last.checked:
        return ()
    said: tuple[str, ...] = ()
    try:
        if work.has_changes():
            hook_state.update(home, lambda state: (replace(state, pulled=now), None))
            said = _sync(home, work)
    except FAILURES as e:
        # The change still waits, so every turn tries again. The same failure is only worth saying once.
        said = _failed(home, e)
        return () if last.failure == str(e) else said
    hook_state.update(home, lambda state: (replace(state, checked=mark), None))
    return said


def _pull(home: Home, work: Work) -> tuple[str, ...]:
    """Sync. Returns what to tell the user."""
    try:
        return _sync(home, work)
    except FAILURES as e:
        return _failed(home, e)


def _sync(home: Home, work: Work) -> tuple[str, ...]:
    new = hook_state.record(home, work.sync())
    return tuple(f"conflict: {file} waits for consolidation" for file in _most(new))


def _failed(home: Home, problem: Exception) -> tuple[str, ...]:
    hook_state.update(home, lambda state: (replace(state, failure=str(problem)), None))
    return (f"the sync failed, and the next one tries again: {problem}",)


def _news(event: Event, home: Home, work: Work, now: float) -> str | None:
    """What arrived since the session was last told, in its project or in ~/.claude itself, as a line for Claude."""
    state = hook_state.load(home.hook_state)
    arrivals = state.unseen(event.session)
    if not arrivals:
        return None
    project = work.project(event.folder)
    hook_state.update(home, lambda newer: (newer.told(event.session, state.next, now), None))
    return describe(arrival for arrival in arrivals if arrival.file.project in (project, None))


def describe(arrivals: Iterable[Arrival]) -> str | None:
    """The line for Claude, with each note once, as it is now. Settings files aren't for it to read: they can hold
    secrets, and Claude Code applies them itself. Nor are skills, since a session takes up changes to those itself."""
    kinds: dict[File, Kind] = {}
    for arrival in arrivals:
        path = arrival.file.path
        if not path.endswith(".md") or (arrival.file.project is None and path.startswith(SKILL_FILES)):
            continue
        was_added = kinds.get(arrival.file) is Kind.ADDED
        kinds[arrival.file] = Kind.ADDED if was_added and arrival.kind is Kind.CHANGED else arrival.kind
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
