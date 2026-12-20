"""memloft's hooks in Claude Code's settings file: adding them, taking them out, and saying whether they are there.

Everything else in the file stays as the user has it."""

import json
import os
import re
import shlex
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from memloft import files
from memloft.agents import CLAUDE_CODE, Agent

# memloft hooks run, with any path, quotes and options around it
_OWN_HOOK = re.compile(r"""\bmemloft(\.exe)?["']?\s(.*\s)?hooks\s+run\b""", re.IGNORECASE)


class HooksError(Exception):
    """The file an agent's hooks are in isn't one memloft can change. It is left as it is."""


def command(config: Path | None, agent: Agent = CLAUDE_CODE, *, windows: bool = os.name == "nt") -> str:
    """What an agent's hooks run. config is the settings file memloft was given, if it isn't the usual one.

    It has to mean the same in every shell the agent can pick: sh, Git Bash, or PowerShell."""
    # Without a name it is Claude Code, as the hooks 0.1.0 installed have it
    run = "memloft hooks run" if agent == CLAUDE_CODE else f"memloft hooks run --agent {agent.name}"
    if config is None:
        return run
    path = os.path.abspath(config)
    if not windows:
        return f"{run} --config {shlex.quote(path)}"
    # Git Bash and PowerShell write a quote inside single quotes differently. No Windows path has a double quote in it.
    quote = '"' if "'" in path else "'"
    return f"{run} --config {quote}{path.replace(os.sep, '/')}{quote}"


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


def is_own(handler: Any) -> bool:
    """Whether a hook runs memloft hooks run."""
    return isinstance(handler, dict) and _OWN_HOOK.search(str(handler.get("command", ""))) is not None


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


def read(path: Path) -> tuple[bytes, dict[str, Any]]:
    """The file as it is, and what it holds. Both are empty if there is none."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return b"", {}
    try:
        return data, _parse(data)
    except ValueError as e:
        raise HooksError(f"{path} isn't valid JSON with an object in it, so memloft left it as it is ({e})") from e


def _parse(data: bytes) -> dict[str, Any]:
    """The file's contents. Raises ValueError if it isn't JSON with an object in it."""

    def refuse(constant: str) -> None:
        raise ValueError(f"{constant} isn't JSON")

    doc = json.loads(data.decode("utf-8-sig"), parse_constant=refuse)
    if not isinstance(doc, dict):
        raise ValueError("not an object")
    json.dumps(doc, ensure_ascii=False).encode("utf-8")  # half a character (\ud800) can't be written back
    return doc


def write(path: Path, doc: dict[str, Any], old: bytes) -> None:
    # A settings file that is a link, as some dotfiles tools make it, stays one: the file it points to is written
    files.replace(path.resolve(), _layout(doc, old))


def _layout(doc: dict[str, Any], old: bytes) -> bytes:
    """The file's text, laid out like the old one."""
    indent = re.search(rb'^([ \t]+)"', old, re.MULTILINE)
    text = json.dumps(doc, indent=indent[1].decode() if indent else 2, ensure_ascii=False) + "\n"
    if b"\r\n" in old:
        text = text.replace("\n", "\r\n")
    return (b"\xef\xbb\xbf" if old.startswith(b"\xef\xbb\xbf") else b"") + text.encode("utf-8")
