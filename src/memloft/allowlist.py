"""The only paths in ~/.claude memloft reads to sync, written relative to it. Everything else there stays on the
machine, credentials and files later versions of Claude Code add included, until a pattern here names it."""

from fnmatch import fnmatchcase

# * stands for one whole file or folder name, or part of it: it never crosses a /. ** stands for any number of folders,
# or none
PATTERNS = (
    "projects/*/memory/*.md",
    "settings.json",
    "CLAUDE.md",
    # A second version of it, from a conflict
    f"CLAUDE.conflict-{'[0-9a-f]' * 12}*.md",
    "skills/*/SKILL.md",
    f"skills/*/SKILL.conflict-{'[0-9a-f]' * 12}*.md",
    # The second version of one is a rule of its own to Claude Code, and to this
    "rules/**/*.md",
)

# Claude Code's index of a project's notes. Each machine rebuilds its own, so it isn't synced. A rule can have
# this name.
INDEX = "MEMORY.md"


def allowed(path: str) -> bool:
    """Whether the file at this path in ~/.claude, written with /, may be synced."""
    parts = path.split("/")
    if ".." in parts or (parts[0] == "projects" and parts[-1].casefold() == INDEX.casefold()):
        return False
    return any(_matches(parts, pattern.split("/")) for pattern in PATTERNS)


def _matches(parts: list[str], pattern: list[str]) -> bool:
    if not pattern:
        return not parts
    if pattern[0] == "**":
        return _matches(parts, pattern[1:]) or (bool(parts) and _matches(parts[1:], pattern))
    return bool(parts) and fnmatchcase(parts[0], pattern[0]) and _matches(parts[1:], pattern[1:])
