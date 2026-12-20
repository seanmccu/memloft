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
    failure: str | None = None  # why the last sync failed, if it did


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


def record(home: Home, report: Report, *, said: bool = True) -> tuple[File, ...]:
    """Remember what a sync that worked did. Returns the conflicts the user wasn't told about yet. said is whether the
    caller tells them now. If not, a later one has to."""

    def change(state: State) -> tuple[State, tuple[File, ...]]:
        new = tuple(file for file in report.conflicts if file not in state.conflicts)
        told = frozenset(report.conflicts) - (frozenset() if said else frozenset(new))
        return replace(state, conflicts=told, failure=None), new

    return update(home, change)


def _to_json(state: State) -> dict[str, Any]:
    return {
        "conflicts": [
            {"project": file.project, "file": file.path, "home": file.home} for file in sorted(state.conflicts, key=str)
        ],
        "checked": state.checked,
        "failure": state.failure,
    }


def _from_json(data: Any) -> State:
    return State(
        # 0.1.0 wrote no home, and knew only Claude Code's
        frozenset(File(file["project"], file["file"], file.get("home", CLAUDE.shown)) for file in data["conflicts"]),
        data["checked"],
        data["failure"],
    )
