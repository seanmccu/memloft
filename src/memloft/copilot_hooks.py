"""memloft's hooks for Copilot CLI: adding them, taking them out, and saying whether they are there.

Copilot CLI reads every file in ~/.copilot/hooks, so memloft has one of its own there. Anything else the user put in it
stays."""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from memloft.agents import COPILOT_CLI
from memloft.claude_hooks import HooksError, is_own, read, write


def installed(path: Path) -> dict[str, bool]:
    """Each event memloft uses, and whether its hook is in the file."""
    hooks = _hooks(path, read(path)[1])
    return {event: any(map(is_own, hooks.get(event, []))) for event in COPILOT_CLI.hooks}


def install(path: Path, command: str) -> bool:
    """Add memloft's hooks to the file. Returns whether that changed it. As for Claude Code, a hook that runs this
    command already stays as it is."""
    old, doc = read(path)
    hooks = _hooks(path, doc)
    new = dict(hooks)
    for event, timeout in COPILOT_CLI.hooks.items():
        entries = hooks.get(event, [])
        if [hook["command"] for hook in entries if is_own(hook)] != [command]:
            # command is what it runs in bash and in PowerShell
            hook = {"type": "command", "command": command, "timeoutSec": timeout}
            new[event] = [*(entry for entry in entries if not is_own(entry)), hook]
    if new == hooks:
        return False
    write(path, {"version": 1, **doc, "hooks": new}, old)
    return True


def remove(path: Path) -> bool:
    """Take memloft's hooks out, and the file too if nothing else is in it. Returns whether there were any."""
    old, doc = read(path)
    hooks = _hooks(path, doc)
    left = {event: [entry for entry in entries if not is_own(entry)] for event, entries in hooks.items()}
    if left == hooks:
        return False
    left = {event: entries for event, entries in left.items() if entries or not hooks[event]}
    if left or doc.keys() - {"version", "hooks"}:
        write(path, {**doc, "hooks": left}, old)
    else:
        path.unlink()
    return True


def _hooks(path: Path, doc: Mapping[str, Any]) -> dict[str, list[Any]]:
    hooks = doc.get("hooks", {})
    if not isinstance(hooks, dict) or not all(isinstance(entries, list) for entries in hooks.values()):
        raise HooksError(f"the hooks in {path} aren't laid out the way Copilot CLI reads them: fix them first")
    return hooks
