"""Sync the user's own skills: the SKILL.md in each folder of ~/.claude/skills, compared like a note.

Only a skill that is nothing but its SKILL.md is synced, since the steps in one could need the files next to it. A skill
that isn't synced is left alone as a whole, on both sides: no second version goes into its folder either."""

import os
import posixpath
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path

from memloft.allowlist import allowed
from memloft.manifest import Pair
from memloft.notes import REPO_HOME, portable
from memloft.trees import LINK, Listing, Tree, is_a_link

NAME = "SKILL.md"
PAIR = Pair("skills", f"{REPO_HOME}/skills")

MORE_FILES = f"it has more files than its {NAME}, and memloft can't sync those yet"

# Files nobody put in a skill: what macOS and Windows make by themselves, and what a memloft that was cut off left
NOT_ITS_OWN = re.compile(r"\.ds_store|desktop\.ini|thumbs\.db|\.memloft-.*\.tmp", re.IGNORECASE)


def _listing(folder: Path) -> dict[str, bytes | None]:
    found: dict[str, bytes | None] = {}
    for entry in _entries(folder):
        path = Path(entry.path)
        if is_a_link(path):
            found[entry.name] = None
        elif not entry.is_dir():
            found[entry.name] = b""  # its contents don't matter: it isn't a skill
        else:
            for file in _entries(path):
                name = f"{entry.name}/{file.name}"
                readable = _synced(name) and file.is_file(follow_symlinks=False)
                found[name] = Path(file.path).read_bytes() if readable else None
    return found


def _entries(folder: Path) -> list[os.DirEntry[str]]:
    with os.scandir(folder) as found:
        return sorted(found, key=lambda entry: entry.name)


def _synced(name: str) -> bool:
    return allowed(f"{PAIR.machine}/{name}")


def _problems(found: Listing) -> dict[str, str]:
    """The folders that can't be synced, and why. Some of them aren't skills."""
    contents: defaultdict[str, dict[str, bytes | None]] = defaultdict(dict)
    for path, text in found.items():
        skill, _, name = path.partition("/")
        contents[skill][name] = text
    return {skill: why for skill, files in contents.items() if (why := _problem(skill, files))}


def _problem(skill: str, files: Listing) -> str | None:
    if "" in files:
        return LINK if files[""] is None else "a file has the name of its folder"
    if not portable(skill) or skill.endswith((".", " ")):
        return "Windows doesn't allow this name"
    if any(not _synced(f"{skill}/{name}") and not NOT_ITS_OWN.fullmatch(name) for name in files):
        return MORE_FILES
    if any(text is None for name, text in files.items() if _synced(f"{skill}/{name}")):
        return f"its {NAME} isn't a regular file"
    return None


def _left_out(here: Listing, stored: Listing, last: Iterable[str]) -> dict[str, str]:
    """Every file of the skills that can't be synced, on either side or at the last sync. A folder without any isn't a
    skill, such as the ones Claude Code keeps there for itself. A link is taken for one without looking."""
    problems = _problems(stored) | _problems(here)
    names = {name for name in (*here, *stored, *last) if _synced(name)} | {
        f"{skill}/{NAME}" for skill, why in problems.items() if why == LINK
    }
    return {name: problems[skill] for name in sorted(names) if (skill := name.partition("/")[0]) in problems}


def _by_skill(left_out: Mapping[str, str]) -> dict[str, str]:
    return {posixpath.dirname(name): why for name, why in left_out.items()}


SKILLS = Tree(PAIR, _listing, _left_out, _by_skill)
