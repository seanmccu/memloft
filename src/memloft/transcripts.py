"""Claude Code's folders in ~/.claude/projects, and the paths their session transcripts record."""

import json
import re
from collections.abc import Iterator
from pathlib import Path

# Transcripts can be hundreds of megabytes, so lines aren't parsed whole. Quotes inside a message are escaped, so only
# a real field matches.
CWD = re.compile(rb'"cwd"\s*:\s*("(?:[^"\\]|\\.)*")')


def folders(projects: Path) -> dict[str, Iterator[str]]:
    """Each folder's name, and the paths its transcripts record. The transcripts are read only as far as the paths are
    asked for."""
    if not projects.is_dir():
        return {}
    return {folder.name: recorded_paths(folder) for folder in sorted(projects.iterdir()) if folder.is_dir()}


def recorded_paths(folder: Path) -> Iterator[str]:
    """Every different working directory in a folder's transcripts, from the newest transcript back. A session can
    change directory, or be moved to another folder, so a transcript can hold several."""
    seen: set[bytes] = set()
    for transcript in sorted(folder.glob("*.jsonl"), key=lambda file: file.stat().st_mtime, reverse=True):
        with transcript.open("rb") as lines:
            for line in lines:
                for text in CWD.findall(line):
                    if text not in seen:
                        seen.add(text)
                        yield str(json.loads(text.decode("utf-8", "replace"), strict=False))
