"""What the hooks of every agent share: the command they run, and reading and writing the JSON file they are in."""

import json
import os
import re
import shlex
from pathlib import Path
from typing import Any

from memloft import files
from memloft.agents import Agent

# memloft hooks run, with any path, quotes and options around it
_OWN_HOOK = re.compile(r"""\bmemloft(\.exe)?["']?\s(.*\s)?hooks\s+run\b""", re.IGNORECASE)


class HooksError(Exception):
    """The file an agent's hooks are in isn't one memloft can change. It is left as it is."""


def command(config: Path | None, agent: Agent, *, windows: bool = os.name == "nt") -> str:
    """What an agent's hooks run. config is the settings file memloft was given, if it isn't the usual one.

    It has to mean the same in every shell the agent can pick: sh, Git Bash, or PowerShell."""
    run = f"memloft hooks run --agent {agent.name}" if agent.named_in_hooks else "memloft hooks run"
    if config is None:
        return run
    path = os.path.abspath(config)
    if not windows:
        return f"{run} --config {shlex.quote(path)}"
    # Git Bash and PowerShell write a quote inside single quotes differently. No Windows path has a double quote in it.
    quote = '"' if "'" in path else "'"
    return f"{run} --config {quote}{path.replace(os.sep, '/')}{quote}"


def is_own(handler: Any) -> bool:
    """Whether a hook runs memloft hooks run."""
    return isinstance(handler, dict) and _OWN_HOOK.search(str(handler.get("command", ""))) is not None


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
