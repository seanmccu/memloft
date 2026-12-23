"""memloft's hooks in Claude Code's settings file: adding them, taking them out, and saying whether they are there.

Everything else in the file stays as the user has it."""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from memloft.agents import CLAUDE_CODE
from memloft.hook_files import HooksError, is_own, read, write


def installed(path: Path) -> dict[str, bool]:
    """Each event memloft uses, and whether its hook is in the settings file."""
    hooks = _hooks(path, read(path)[1])
    return {event: any(_own_handlers(group) for group in hooks.get(event, [])) for event in CLAUDE_CODE.hooks}


def install(path: Path, command: str) -> bool:
    """Add memloft's hooks to the settings file. Returns whether that changed it.

    A hook that runs this command already stays as it is, with a timeout the user changed, say. One that runs memloft
    another way, such as with another --config, is replaced."""
    old, doc = read(path)
    hooks = _hooks(path, doc)
    new = dict(hooks)
    for event, timeout in CLAUDE_CODE.hooks.items():
        groups = hooks.get(event, [])
        if [h.get("command") for group in groups for h in _own_handlers(group)] != [command]:
            handler = {"type": "command", "command": command, "timeout": timeout}
            new[event] = [*_without_own(groups), {"hooks": [handler]}]
    if new == hooks:
        return False
    write(path, {**doc, "hooks": new}, old)
    return True


def remove(path: Path) -> bool:
    """Take memloft's hooks out of the settings file, whichever events they are on. Returns whether there were any."""
    old, doc = read(path)
    hooks = _hooks(path, doc)
    left = {event: _without_own(groups) for event, groups in hooks.items()}
    if left == hooks:
        return False
    # What memloft's hooks leave empty goes too. What was empty before isn't memloft's.
    left = {event: groups for event, groups in left.items() if groups or not hooks[event]}
    write(
        path, {name: left if name == "hooks" else value for name, value in doc.items() if name != "hooks" or left}, old
    )
    return True


def _own_handlers(group: Any) -> list[Any]:
    """The hooks in a group that run memloft hooks run."""
    handlers = group.get("hooks") if isinstance(group, dict) else None
    if not isinstance(handlers, list):
        return []
    return [handler for handler in handlers if is_own(handler)]


def _without_own(groups: list[Any]) -> list[Any]:
    """The groups without memloft's hooks. A group can also hold hooks of the user's, which stay."""
    left = []
    for group in groups:
        own = _own_handlers(group)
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
