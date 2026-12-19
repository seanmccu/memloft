"""Checks this repo's own agent skills, the ones for agents that work on memloft's code. pytest runs the check.

The real skill is .agents/skills/<name>/SKILL.md, which most coding agents read. Claude Code reads only .claude/skills,
so .claude/skills/<name>/SKILL.md is a pointer with the same name and description, and a fixed text. To write the
pointers: uv run --locked python tests/check_skills.py --fix
"""

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ".agents/skills"
POINTERS = ".claude/skills"
POINTER_TEXT = """Read `{skill}` from the top of the repo and follow it.
Links in that file are relative to its own folder.
"""
FIX = "run: uv run --locked python tests/check_skills.py --fix"
SHARED = ("name", "description")


def skill_problems(root: Path) -> list[str]:
    """Where a skill and its pointer don't match. A pointer may have settings of its own, which only Claude Code has."""
    skills = _names(root, SKILLS)
    problems = [problem for name in skills for problem in _problems(root, name)]
    return problems + [
        f"{POINTERS}/{name}: there is no skill {SKILLS}/{name} for it. Put the skill there, or delete this"
        for name in _names(root, POINTERS)
        if name not in skills
    ]


def fix_pointers(root: Path) -> list[str]:
    """Writes each skill's pointer, keeping the settings only the pointer has, and returns the ones that changed. Skips
    a skill that is wrong itself, and deletes nothing."""
    written = []
    for name in _names(root, SKILLS):
        real, pointer = _paths(name)
        skill = _read(root / real)
        if skill is None or _own_problems(name, skill[0]):
            continue
        path = root / pointer
        old, _ = _read(path) or ({}, "")
        settings = {key: skill[0][key] for key in SHARED} | {k: v for k, v in old.items() if k not in SHARED}
        content = "\n".join(["---", *settings.values(), "---", "", POINTER_TEXT.format(skill=real)])
        if not path.is_file() or path.read_text(encoding="utf-8") != content:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="\n")
            written.append(pointer)
    return written


def _names(root: Path, folder: str) -> list[str]:
    return sorted(path.name for path in (root / folder).glob("*") if path.is_dir())


def _paths(name: str) -> tuple[str, str]:
    """The skill's file and its pointer's, from the top of the repo."""
    return f"{SKILLS}/{name}/SKILL.md", f"{POINTERS}/{name}/SKILL.md"


def _read(path: Path) -> tuple[dict[str, str], str] | None:
    """A SKILL.md's settings and the text below them. None if it has no settings. Each setting stays as it is written,
    with the lines that continue it, so two files can be compared without reading YAML."""
    if not path.is_file():
        return None
    found = re.match(r"---\n(.*?\n)---\n(.*)", path.read_text(encoding="utf-8"), re.DOTALL)
    if found is None:
        return None
    settings: dict[str, str] = {}
    key = ""
    for line in found[1].splitlines():
        if start := re.match(r"([\w-]+):", line):
            key = start[1]
            settings[key] = line
        elif key:
            settings[key] += "\n" + line
    return settings, found[2].strip("\n") + "\n"


def _own_problems(name: str, settings: dict[str, str]) -> list[str]:
    """What is wrong with a real skill's own settings: without them there is nothing to write its pointer from."""
    real, _ = _paths(name)
    values = {key: settings.get(key, "").partition(":")[2].strip() for key in SHARED}
    problems = [f"{real}: has no {key}" for key, value in values.items() if not value]
    if not problems and values["name"].strip("\"'") != name:
        problems.append(f"{real}: its name has to be its folder's, {name}")
    return problems


def _problems(root: Path, name: str) -> list[str]:
    real, pointer = _paths(name)
    skill = _read(root / real)
    if skill is None:
        return [f"{real}: missing, or doesn't start with its settings between two --- lines"]
    problems = _own_problems(name, skill[0])
    found = _read(root / pointer)
    if found is None:
        return [*problems, f"{pointer}: the pointer to {real} is missing, or has no settings ({FIX})"]
    problems += [
        f"{pointer}: its {key} isn't the one in {real} ({FIX})"
        for key in SHARED
        if found[0].get(key) != skill[0].get(key)
    ]
    if found[1] != POINTER_TEXT.format(skill=real):
        problems.append(f"{pointer}: its text isn't the fixed one ({FIX})")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description="Checks that each agent skill of this repo has a matching pointer.")
    parser.add_argument("--fix", action="store_true", help=f"first write the pointers in {POINTERS}")
    if parser.parse_args().fix:
        for path in fix_pointers(ROOT):
            print(f"wrote {path}")
    problems = skill_problems(ROOT)
    print("\n".join(problems) or "agent skills: all passed")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
