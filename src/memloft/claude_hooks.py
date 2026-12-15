"""memloft's hooks in Claude Code's settings file: adding them, taking them out, and saying whether they are there.

Everything else in the file stays as the user has it."""

import os
import shlex
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from memloft import files
from memloft.claude_settings import layout, own_handlers, parse

# The events memloft uses, and how many seconds Claude Code gives each hook before it goes on without it. Cutting a sync
# off loses nothing: the next one finishes it. A message isn't sent until its hook is done, so that one gets the least.
TIMEOUTS = {"SessionStart": 60, "UserPromptSubmit": 30, "Stop": 60}


class HooksError(Exception):
    """The settings file isn't one memloft can change. It is left as it is."""


def command(config: Path | None, *, windows: bool = os.name == "nt") -> str:
    """What the hooks run. config is the settings file memloft was given, if it isn't the usual one.

    It has to mean the same in every shell Claude Code can pick: sh, Git Bash, or PowerShell."""
    if config is None:
        return "memloft hooks run"
    path = os.path.abspath(config)
    if not windows:
        return f"memloft hooks run --config {shlex.quote(path)}"
    # Git Bash and PowerShell write a quote inside single quotes differently. No Windows path has a double quote in it.
    quote = '"' if "'" in path else "'"
    return f"memloft hooks run --config {quote}{path.replace(os.sep, '/')}{quote}"


def installed(path: Path) -> dict[str, bool]:
    """Each event memloft uses, and whether its hook is in the settings file."""
    hooks = _hooks(path, _read(path)[1])
    return {event: any(own_handlers(group) for group in hooks.get(event, [])) for event in TIMEOUTS}


def install(path: Path, command: str) -> bool:
    """Add memloft's hooks to the settings file. Returns whether that changed it.

    A hook that runs this command already stays as it is, with a timeout the user changed, say. One that runs memloft
    another way, such as with another --config, is replaced."""
    old, doc = _read(path)
    hooks = _hooks(path, doc)
    new = dict(hooks)
    for event, timeout in TIMEOUTS.items():
        groups = hooks.get(event, [])
        if [h.get("command") for group in groups for h in own_handlers(group)] != [command]:
            handler = {"type": "command", "command": command, "timeout": timeout}
            new[event] = [*_without_own(groups), {"hooks": [handler]}]
    if new == hooks:
        return False
    _write(path, {**doc, "hooks": new}, old)
    return True


def remove(path: Path) -> bool:
    """Take memloft's hooks out of the settings file, whichever events they are on. Returns whether there were any."""
    old, doc = _read(path)
    hooks = _hooks(path, doc)
    left = {event: _without_own(groups) for event, groups in hooks.items()}
    if left == hooks:
        return False
    # What memloft's hooks leave empty goes too. What was empty before isn't memloft's.
    left = {event: groups for event, groups in left.items() if groups or not hooks[event]}
    _write(
        path, {name: left if name == "hooks" else value for name, value in doc.items() if name != "hooks" or left}, old
    )
    return True


def _without_own(groups: list[Any]) -> list[Any]:
    """The groups without memloft's hooks. A group can also hold hooks of the user's, which stay."""
    left = []
    for group in groups:
        own = own_handlers(group)
        others = [handler for handler in group["hooks"] if handler not in own] if own else []
        if not own:
            left.append(group)
        elif others:
            left.append({**group, "hooks": others})
    return left


def _hooks(path: Path, doc: Mapping[str, Any]) -> dict[str, list[Any]]:
    hooks = doc.get("hooks", {})
    if not isinstance(hooks, dict) or not all(isinstance(groups, list) for groups in hooks.values()):
        raise HooksError(f"the hooks in {path} aren't laid out the way Claude Code reads them: fix them first")
    return hooks


def _read(path: Path) -> tuple[bytes, dict[str, Any]]:
    """The file as it is, and what it holds. Both are empty if there is none."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return b"", {}
    try:
        return data, parse(data)
    except ValueError as e:
        raise HooksError(f"{path} isn't valid JSON with an object in it, so memloft left it as it is ({e})") from e


def _write(path: Path, doc: dict[str, Any], old: bytes) -> None:
    # A settings file that is a link, as some dotfiles tools make it, stays one: the file it points to is written
    files.replace(path.resolve(), layout(doc, old))
