"""The notes Claude Code keeps for each project on this machine, and where each goes in the memory repo."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

# Claude Code's index of the notes. Each machine rebuilds its own, so it is never sent
INDEX = "MEMORY.md"


@dataclass(frozen=True)
class Notes:
    files: dict[str, bytes]  # each note's path in the memory repo, and its text exactly as Claude Code wrote it
    conflicts: tuple[str, ...]  # notes left out: two folders of one project hold different versions

    @property
    def projects(self) -> int:
        return len({path.partition("/memory/")[0] for path in self.files})


def repo_path(project: str, note: str) -> str:
    return f"claude-code/repos/{project}/memory/{note}"


def gather(claude_projects: Path, projects: Mapping[str, Iterable[str]]) -> Notes:
    """Every project's notes. projects holds each project's key and its folders in claude_projects.

    Only the notes are read: the rest of a project's folder, such as its transcripts, stays on the machine."""
    versions: dict[str, set[bytes]] = {}
    for project, folders in projects.items():
        for folder in folders:
            for note in sorted((claude_projects / folder / "memory").glob("*.md")):
                if note.name != INDEX and note.is_file():
                    versions.setdefault(repo_path(project, note.name), set()).add(note.read_bytes())
    return Notes(
        files={path: next(iter(texts)) for path, texts in versions.items() if len(texts) == 1},
        conflicts=tuple(path for path, texts in versions.items() if len(texts) > 1),
    )
