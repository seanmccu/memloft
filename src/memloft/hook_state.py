"""What the hooks remember from one event to the next: ~/.memloft/hooks.json.

Each hook is a process of its own, and several sessions can be open at once. A sync that one of them runs brings in
notes the others have to be told about too, so each session has its own place in one list of what arrived.

Nothing here is needed to sync. If the file is lost or damaged, the hooks start over: a session may not be told about a
note it would have been told about, but it finds it in MEMORY.md."""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from memloft import files, lock
from memloft.home import Home
from memloft.machine_sync import File, Kind, Report
from memloft.sync import Side

# A session nobody used for this long is forgotten. If it is resumed after all, it starts over like a new one.
FORGET_SECONDS = 30 * 24 * 60 * 60


@dataclass(frozen=True)
class Arrival:
    """A note a sync changed on this machine."""

    number: int  # where it is in the list. Numbers are never used again
    file: File
    kind: Kind


@dataclass(frozen=True)
class Session:
    told: int  # the first arrival it hasn't been told about
    used: float  # when its last event was


@dataclass(frozen=True)
class State:
    """Times are in seconds since 1970."""

    next: int = 0  # the next arrival's number
    arrivals: tuple[Arrival, ...] = ()  # those some session hasn't been told about
    sessions: Mapping[str, Session] = field(default_factory=dict)
    conflicts: frozenset[File] = frozenset()  # those the user was told about, and that still wait
    pulled: float | None = None  # when the last pull started, whether it worked or not
    checked: str | None = None  # the notes' fingerprint when nothing on this machine waited to be pushed
    failure: str | None = None  # why the last sync failed, if it did

    def pull_is_due(self, now: float, seconds: float) -> bool:
        # A last pull in the future means the clock was set back
        return self.pulled is None or not 0 <= now - self.pulled < seconds

    def seen(self, session: str, now: float) -> "State":
        """With the session known. A new one is told about what arrives from now on."""
        told = self.sessions[session].told if session in self.sessions else self.next
        return self._with_sessions({**self.sessions, session: Session(told, now)}, now)

    def unseen(self, session: str) -> tuple[Arrival, ...]:
        """What arrived that the session hasn't been told about."""
        known = self.sessions.get(session)
        return tuple(a for a in self.arrivals if known and a.number >= known.told)

    def told(self, session: str, up_to: int, now: float) -> "State":
        """With the session told about every arrival before the one numbered up_to."""
        return self._with_sessions({**self.sessions, session: Session(up_to, now)}, now)

    def synced(self, report: Report) -> "State":
        """With what a sync that worked did."""
        new = [change for change in report.changes if change.origin is Side.REPO]
        arrivals = [Arrival(self.next + i, change.file, change.kind) for i, change in enumerate(new)]
        return replace(
            self,
            next=self.next + len(new),
            # Without a session there is nobody to tell
            arrivals=(*self.arrivals, *arrivals) if self.sessions else (),
            conflicts=frozenset(report.conflicts),
            failure=None,
        )

    def _with_sessions(self, sessions: Mapping[str, Session], now: float) -> "State":
        kept = {name: session for name, session in sessions.items() if now - session.used < FORGET_SECONDS}
        first = min((session.told for session in kept.values()), default=self.next)
        return replace(self, sessions=kept, arrivals=tuple(a for a in self.arrivals if a.number >= first))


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


def record(home: Home, report: Report) -> tuple[File, ...]:
    """Remember what a sync did. Returns the conflicts that are new since the sync before."""

    def change(state: State) -> tuple[State, tuple[File, ...]]:
        return state.synced(report), tuple(file for file in report.conflicts if file not in state.conflicts)

    return update(home, change)


def _to_json(state: State) -> dict[str, Any]:
    return {
        "next": state.next,
        "arrivals": [{"number": a.number, **_file(a.file), "change": a.kind} for a in state.arrivals],
        "sessions": {name: {"told": s.told, "used": s.used} for name, s in state.sessions.items()},
        "conflicts": [_file(file) for file in sorted(state.conflicts, key=str)],
        "pulled": state.pulled,
        "checked": state.checked,
        "failure": state.failure,
    }


def _file(file: File) -> dict[str, str | None]:
    return {"project": file.project, "file": file.path}


def _from_json(data: Any) -> State:
    return State(
        int(data["next"]),
        tuple(Arrival(int(a["number"]), File(a["project"], a["file"]), Kind(a["change"])) for a in data["arrivals"]),
        {name: Session(int(s["told"]), float(s["used"])) for name, s in data["sessions"].items()},
        frozenset(File(file["project"], file["file"]) for file in data["conflicts"]),
        None if data["pulled"] is None else float(data["pulled"]),
        data["checked"],
        data["failure"],
    )
