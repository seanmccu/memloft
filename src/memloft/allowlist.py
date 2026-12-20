"""Whether a path in an agent's folder, such as ~/.claude, is one of the few memloft reads to sync: those the patterns
in agents.py name. Everything else there stays on the machine, credentials and files later versions of the agent add
included."""

from fnmatch import fnmatchcase

from memloft.agents import CLAUDE, Folder

# Claude Code's index of a project's notes. Each machine rebuilds its own, so it isn't synced. A rule can have
# this name.
INDEX = "MEMORY.md"


def allowed(path: str, folder: Folder = CLAUDE) -> bool:
    """Whether the file at this path in a folder, written with /, may be synced."""
    parts = path.split("/")
    if ".." in parts:
        return False
    if folder == CLAUDE and parts[0] == "projects" and parts[-1].casefold() == INDEX.casefold():
        return False
    return any(_matches(parts, pattern.split("/")) for pattern in folder.patterns)


def _matches(parts: list[str], pattern: list[str]) -> bool:
    if not pattern:
        return not parts
    if pattern[0] == "**":
        return _matches(parts, pattern[1:]) or (bool(parts) and _matches(parts[1:], pattern))
    return bool(parts) and fnmatchcase(parts[0], pattern[0]) and _matches(parts[1:], pattern[1:])
