"""Sync the user's own skills: the SKILL.md in each folder of ~/.claude/skills, compared like a note.

Only a skill that is nothing but its SKILL.md is synced, since the steps in one could need the files next to it. A skill
that isn't synced is left alone as a whole, on both sides: no second version goes into its folder either."""

import os
import posixpath
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import replace
from pathlib import Path

from memloft.allowlist import allowed
from memloft.manifest import Manifest, Pair
from memloft.notes import REPO_HOME, RESTORING, Snapshot, portable
from memloft.sync import Preview, Result, Side, apply, plan, preview, waiting_conflicts, was_started_over

NAME = "SKILL.md"
SKILLS = Pair("skills", f"{REPO_HOME}/skills")

LINK = "it is a link, so something else manages it"
MORE_FILES = f"it has more files than its {NAME}, and memloft can't sync those yet"

# Files nobody put in a skill: what macOS and Windows make by themselves, and what a memloft that was cut off left
NOT_ITS_OWN = re.compile(r"\.ds_store|desktop\.ini|thumbs\.db|\.memloft-.*\.tmp", re.IGNORECASE)

# What is in a skills folder, by path in it: a file's contents, or None for a link, a folder in a skill, and a file that
# isn't on the allowlist, which isn't opened
Listing = Mapping[str, bytes | None]


def is_a_link(path: Path) -> bool:
    # To Python, a junction is a folder like any other
    return path.is_symlink() or path.is_junction()


def sync_skills(claude: Path, repo: Path, manifest: Manifest) -> tuple[Manifest, Result]:
    """Sync the user's skills. claude is ~/.claude, whose skills folder may not be a link, and repo is the working copy
    of the memory repo. As with sync_claude_md, run it before sync_project.

    Returns the manifest to save once the push went through."""
    places = {Side.MACHINE: claude / SKILLS.machine, Side.REPO: repo / SKILLS.repo}
    last = manifest.entries(SKILLS)
    todo = plan(*_both_sides(claude, _listing(places[Side.REPO]), manifest), last)
    entries, done, busy = apply(todo, places, last)
    conflicts = tuple(sorted(waiting_conflicts(entries)))
    return manifest.updated(SKILLS, entries), Result(done, conflicts, _by_skill(todo.left_out), tuple(sorted(busy)))


def preview_skills(claude: Path, stored: Listing, manifest: Manifest) -> Preview:
    """What sync_skills would do. stored is what the memory repo's skills folder holds."""
    here, there = _both_sides(claude, stored, manifest)
    found = preview({SKILLS.machine: here}, {SKILLS.machine: SKILLS}, there, manifest)
    return replace(found, left_out=_by_skill(found.left_out))


def _both_sides(claude: Path, stored: Listing, manifest: Manifest) -> tuple[Snapshot, Snapshot]:
    """The skills on this machine and in the memory repo. One that either side can't sync is left out of both."""
    folder = claude / SKILLS.machine
    here = _listing(folder)
    problems = _problems(stored) | _problems(here)
    left_out = _left_out(problems, [*here, *stored, *manifest.entries(SKILLS)])
    mine, theirs = (
        Snapshot(
            {name: text for name, text in side.items() if text is not None and _synced(name) and name not in left_out},
            left_out,
        )
        for side in (here, stored)
    )
    # Deleting a skill leaves the folder they are all in. Without that one, it wasn't the user who deleted them
    lost = not any(map(_synced, here)) and (not folder.is_dir() or was_started_over(claude, manifest))
    return replace(mine, new=lost, restoring=(folder / RESTORING).exists()), theirs


def _listing(folder: Path) -> dict[str, bytes | None]:
    found: dict[str, bytes | None] = {}
    if not folder.is_dir():
        return found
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
    return allowed(f"{SKILLS.machine}/{name}")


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


def _left_out(problems: Mapping[str, str], names: Iterable[str]) -> dict[str, str]:
    """Every file of the skills that can't be synced, on either side or at the last sync. A folder without any isn't a
    skill, such as the ones Claude Code keeps there for itself. A link is taken for one without looking."""
    names = {name for name in names if _synced(name)} | {
        f"{skill}/{NAME}" for skill, why in problems.items() if why == LINK
    }
    return {name: problems[skill] for name in sorted(names) if (skill := name.partition("/")[0]) in problems}


def _by_skill(left_out: Mapping[str, str]) -> dict[str, str]:
    return {posixpath.dirname(name): why for name, why in left_out.items()}
