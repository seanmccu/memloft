"""What the commands print, as text for people or JSON for scripts. Returns it; cli.py prints it."""

import json
from collections.abc import Collection, Iterable, Mapping, Sequence
from difflib import unified_diff
from itertools import groupby
from pathlib import Path

from memloft.agents import AGENTS, CLAUDE_CODE
from memloft.machine_sync import Change, Edit, File, Outlook, Report, Setting, SettingsEdit, State, place
from memloft.projects import Projects, Reason
from memloft.sync import Side

REASONS = {
    Reason.CHECKOUT_GONE: "its checkout was deleted or moved",
    Reason.CHECKOUT_UNKNOWN: "nothing in it says which checkout it belongs to",
    Reason.NO_REMOTE: "its checkout has no git remote that another machine could match",
    Reason.SUBFOLDER: "it is inside a checkout, and uses that checkout's memory",
    Reason.WORKTREE: "it is a worktree, and uses the main checkout's memory",
    Reason.CLOUD_MEMORY: "Claude Code keeps its notes in your Claude account",
}


def sync_text(report: Report, url: str) -> str:
    """What a sync moved."""
    if not report.changes:
        return "Nothing to sync."
    return _blocks(
        _table(title, _rows(report.changes, origin))
        for title, origin in (("To this machine", Side.REPO), (f"To {url}", Side.MACHINE))
        if _rows(report.changes, origin)
    )


def status_text(projects: Projects, machine: str, state: State | None, agents: Collection[str]) -> str:
    """agents names those that are on."""
    blocks = []
    if state is None:
        blocks.append("Memory repo: none. Set this machine up with memloft init or memloft join.")
    else:
        blocks.append(f"Memory repo: {state.url}\nMachine: {machine}\nLast sync: {state.last_sync or 'none'}")
    off = [agent.name for agent in AGENTS if agent.name not in agents]
    if off:
        blocks.append(f"Off, since sync.agents doesn't name it: {', '.join(off)}. memloft leaves its files alone.")
    found = [(key, folder) for key, folders in projects.found.items() for folder in folders]
    blocks.append(_table("Projects on this machine", found))
    if projects.skipped:
        blocks.append(_table("Not synced", [(folder, REASONS[reason]) for folder, reason in projects.skipped.items()]))
    if state is not None:
        for title, origin in (
            ("Waiting to go to the memory repo", Side.MACHINE),
            ("Waiting to come to this machine", Side.REPO),
        ):
            blocks.append(_table(title, _rows(state.waiting, origin)))
        blocks.append(_table("Conflicts waiting for consolidation", [(_owner(f), f.path) for f in state.conflicts]))
        for title, settings in (
            ("Changed on both sides, so this machine keeps its own value", state.own_values),
            ("Kept on this machine, since it could be a secret", state.held_back),
        ):
            if settings:
                blocks.append(_table(title, [(_owner(s.file), s.file.path, s.key) for s in settings]))
        if state.left_out:
            rows = [(_owner(file), file.path, reason) for file, reason in _by_place(state.left_out)]
            blocks.append(_table("Files that aren't synced", rows))
    return _blocks(blocks)


def status_json(projects: Projects, machine: str, state: State | None) -> str:
    """What memloft status --json prints. Its fields are part of the interface (docs/cli.md)."""
    return json.dumps(
        {
            "repo": None if state is None else {"url": state.url, "last_sync": state.last_sync},
            "machine": machine,
            "projects": [{"key": key, "folders": folders} for key, folders in projects.found.items()],
            "skipped": [{"folder": folder, "reason": reason} for folder, reason in projects.skipped.items()],
            "waiting": [
                {**_file(change.file), "change": change.kind, "from": change.origin}
                for change in (state.waiting if state else ())
            ],
            "conflicts": [_file(file) for file in (state.conflicts if state else ())],
            "own_values": [_setting(setting) for setting in (state.own_values if state else ())],
            "held_back": [_setting(setting) for setting in (state.held_back if state else ())],
            "left_out": [
                {**_file(file), "reason": reason} for file, reason in (_by_place(state.left_out) if state else ())
            ],
        },
        indent=2,
    )


def diff_text(outlook: Outlook, projects: Projects) -> str:
    """Every change a sync would make, line by line. Of a settings file only the keys, since a value can be private."""
    every: list[Edit | SettingsEdit] = [*outlook.edits, *outlook.settings]
    if not every:
        return "A sync would change nothing."
    blocks = []
    for here, edits in groupby(
        sorted(every, key=lambda edit: edit.folder is not None), key=lambda edit: edit.folder is not None
    ):
        blocks.append("On this machine:" if here else "In the memory repo:")
        for edit in edits:
            # Which checkout's folder, if the project has several here
            which = f"  ({edit.folder})" if here and len(projects.found.get(edit.file.project or "", [])) > 1 else ""
            title = f"{edit.kind}: {_owner(edit.file)}  {edit.file.path}{which}"
            blocks.append("\n".join([title, *(_keys(edit) if isinstance(edit, SettingsEdit) else _text(edit))]))
    return _blocks(blocks)


def hooks_text(agent: str, file: Path, events: Mapping[str, bool], agents: Collection[str]) -> str:
    """agents names those that are on."""
    missing = [event for event, there in events.items() if not there]
    if agent not in agents:
        off = f"Automatic sync is off: sync.agents doesn't name {agent}."
        if len(missing) == len(events):
            return off
        return f"{off} memloft's hooks are still in {file}, and do nothing. memloft hooks remove takes them out."
    if not missing:
        return f"Automatic sync is on: memloft's hooks are in {file}."
    if len(missing) == len(events):
        return f"Automatic sync is off: memloft's hooks aren't in {file}. memloft hooks install adds them."
    return (
        f"Automatic sync is only partly on: {file} has no memloft hook for {' and '.join(missing)}. "
        "memloft hooks install adds what is missing."
    )


def hooks_json(agent: str, file: Path, events: Mapping[str, bool]) -> str:
    """What memloft hooks status --json prints. Its fields are part of the interface (docs/cli.md)."""
    hooks = {
        "agent": agent,
        "file": str(file),
        "installed": all(events.values()),
        "hooks": [{"event": event, "installed": there} for event, there in events.items()],
    }
    return json.dumps({"agents": [hooks]}, indent=2)


def _keys(edit: SettingsEdit) -> list[str]:
    keys = edit.edit
    return [
        f"  {kind}: {key}"
        for kind, its_keys in (("added", keys.added), ("changed", keys.changed), ("deleted", keys.deleted))
        for key in its_keys
    ]


def _text(edit: Edit) -> list[str]:
    """The lines that differ, with a few around them, as diff -u shows them."""
    before, after = edit.before or b"", edit.after or b""
    if before == after:
        return []  # an empty file came or went
    old, new = (
        text.decode("utf-8", "replace").replace("\r\n", "\n").removesuffix("\n").split("\n") if text else []
        for text in (before, after)
    )
    # The first two lines are the files' names
    lines = list(unified_diff(old, new, lineterm=""))[2:]
    return [f"  {line}" for line in lines] or ["  (no text differs, only line endings or bytes that aren't text)"]


def _rows(changes: Iterable[Change], origin: Side) -> list[tuple[str, ...]]:
    return [(change.kind, _owner(change.file), change.file.path) for change in changes if change.origin is origin]


def _owner(file: File) -> str:
    return CLAUDE_CODE.shown if file.project is None else file.project


def _by_place(left_out: Mapping[File, str]) -> list[tuple[File, str]]:
    return sorted(left_out.items(), key=lambda item: place(item[0]))


def _file(file: File) -> dict[str, str | None]:
    """A file in the home folder has its full place: another agent can have a CLAUDE.md or a skill of the same name."""
    return {"project": file.project, "file": str(file) if file.project is None else file.path}


def _setting(setting: Setting) -> dict[str, str | None]:
    return {**_file(setting.file), "key": setting.key}


def _blocks(blocks: Iterable[str]) -> str:
    return "\n\n".join(blocks)


def _table(title: str, rows: Sequence[tuple[str, ...]]) -> str:
    if not rows:
        return f"{title}: none"
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    lines = ["  ".join(f"{text:<{width}}" for text, width in zip(row, widths, strict=True)).rstrip() for row in rows]
    return "\n".join([f"{title}:", *(f"  {line}" for line in lines)])
