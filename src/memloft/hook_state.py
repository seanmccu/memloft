"""What the hooks remember from one event to the next: ~/.memloft/hooks.json.

Each hook is a process of its own, and several sessions can be open at once.

Nothing here is needed to sync. If the file is lost or damaged, the hooks start over: the next turn looks for changes
again, and a conflict or a failure the user was told about may be said once more."""

import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from memloft import files, lock
from memloft.agents import CLAUDE
from memloft.home import Home
from memloft.machine_sync import File, Report


@dataclass(frozen=True)
class State:
    conflicts: frozenset[File] = frozenset()  # those the user was told about, and that still wait
    checked: str | None = None  # the notes' fingerprint when nothing on this machine waited to be pushed
    failure: str | None = None  # why the last sync failed, if it did and the user was told
    started_over: bool = False  # the memory repo was, and the user wasn't told yet


@dataclass(frozen=True)
class News:
    """What the user wasn't told about yet."""

    conflicts: tuple[File, ...]
    started_over: bool  # the memory repo was


def update[T](home: Home, change: Callable[[State], tuple[State, T]]) -> T:
    """Change the state, with no other memloft changing it at the same time. change returns the new state and whatever
    the caller wants to know."""
    with lock.hold(home.hook_lock):
        old = load(home.hook_state)
        new, result = change(old)
        if new != old:
            files.replace(home.hook_state, (json.dumps(_to_json(new), indent=2) + "\n").encode())
    return result


def load(path: Path) -> State:
    try:
        return _from_json(json.loads(path.read_bytes()))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return State()


def record(home: Home, report: Report, *, said: bool = True) -> News:
    """Remember what a sync that worked did. Returns what the user wasn't told about yet. said is whether they see it
    for sure if the caller says it now. If not, it stays news."""

    def change(state: State) -> tuple[State, News]:
        new = tuple(file for file in report.conflicts if file not in state.conflicts)
        told = frozenset(report.conflicts) - (frozenset() if said else frozenset(new))
        over = state.started_over or report.started_over
        return replace(state, conflicts=told, failure=None, started_over=over and not said), News(new, over)

    return update(home, change)


def _to_json(state: State) -> dict[str, Any]:
    return {
        "conflicts": [
            {"project": file.project, "file": file.path, "home": file.home} for file in sorted(state.conflicts, key=str)
        ],
        "checked": state.checked,
        "failure": state.failure,
        "started_over": state.started_over,
    }


def _from_json(data: Any) -> State:
    return State(
        # 0.1.0 wrote no home, and knew only Claude Code's
        frozenset(File(file["project"], file["file"], file.get("home", CLAUDE.shown)) for file in data["conflicts"]),
        data["checked"],
        data["failure"],
        data.get("started_over", False),
    )
