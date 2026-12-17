"""The only paths in ~/.claude memloft reads to sync, written relative to it. Everything else there stays on the
machine, credentials and files later versions of Claude Code add included, until a pattern here names it."""

from fnmatch import fnmatchcase

# * stands for one whole file or folder name, or part of it: it never crosses a /
PATTERNS = (
    "projects/*/memory/*.md",
    "settings.json",
    "CLAUDE.md",
    # A second version of it, from a conflict
    f"CLAUDE.conflict-{'[0-9a-f]' * 12}*.md",
    "skills/*/SKILL.md",
    f"skills/*/SKILL.conflict-{'[0-9a-f]' * 12}*.md",
)

# Claude Code's index of a project's notes. Each machine rebuilds its own, so it isn't synced.
INDEX = "MEMORY.md"


def allowed(path: str) -> bool:
    """Whether the file at this path in ~/.claude, written with /, may be synced."""
    parts = path.split("/")
    if parts[-1].casefold() == INDEX.casefold() or ".." in parts:
        return False
    return any(_matches(parts, pattern.split("/")) for pattern in PATTERNS)


def _matches(parts: list[str], pattern: list[str]) -> bool:
    return len(parts) == len(pattern) and all(fnmatchcase(p, q) for p, q in zip(parts, pattern, strict=True))
