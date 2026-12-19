"""Which projects' notes Claude Code keeps in the user's Claude account instead of local files.

Nothing on the machine says whether the user turned that on. But Claude Code records each memory folder it moves away.
The records aren't documented (docs/design.md says what was seen), so one that memloft can't make sense of counts for
nothing: the folder's notes are then taken to be local."""

import json
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path

RECORDS = ".cloud-memory-backups"

# What the newest record of a folder says while its notes are in the account. Once they are back, it says restored
AWAY = ("moved", "restoring")

# The records have the folder's name in lowercase on Windows
IGNORE_CASE = sys.platform in ("win32", "darwin")

HOW_TO_TURN_OFF = "turn off cloud memory with /memory in a terminal, or in Settings on claude.ai"


def in_cloud(claude: Path, folders: Iterable[str], *, ignore_case: bool = IGNORE_CASE) -> frozenset[str]:
    """Those of these folders in ~/.claude/projects whose notes are in the user's account. claude is ~/.claude."""

    def spelled(name: str) -> str:
        return name.lower() if ignore_case else name

    away = {spelled(place) for place in _places_away(claude / RECORDS)}
    return frozenset(folder for folder in folders if spelled(f"projects/{folder}/memory") in away)


def warning(projects: Iterable[str]) -> str | None:
    """What to tell the user about the projects whose notes are in the account, given their keys."""
    names = ", ".join(sorted(projects))
    if not names:
        return None
    return (
        f"notes not synced: Claude Code keeps those of {names} in your Claude account, and memloft syncs only "
        f"local files. To sync them, {HOW_TO_TURN_OFF}"
    )


def _places_away(records: Path) -> Iterator[str]:
    """The memory folders, inside ~/.claude, that were moved away and aren't back."""
    try:
        histories = list(records.iterdir())
    except OSError:
        return  # nothing was ever moved
    for history in histories:
        newest = max(history.glob("record-*/record.json"), key=_number, default=None)
        try:
            record = json.loads(newest.read_bytes()) if newest else {}
            if record["state"] in AWAY:
                yield str(record["folder"])
        except (OSError, ValueError, KeyError, TypeError):
            continue


def _number(record: Path) -> int:
    number = record.parent.name.removeprefix("record-")
    return int(number) if number.isdecimal() else -1
